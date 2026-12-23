import asyncio
from decimal import Decimal, ROUND_DOWN, ROUND_UP
import logging
import time
from typing import Set

import lighter

from account_state import AccountState, ServerOrder
from api_key_pool import ApiKeyPool
from config import BotConfig, MarketMeta
from order_book import OrderBook
from tx_ws import TxResult

log = logging.getLogger(__name__)


def round_price_to_int(price: Decimal, meta: MarketMeta, *, is_ask: bool) -> int:
    rounding = ROUND_UP if is_ask else ROUND_DOWN
    scaled = (price * meta.price_scale).to_integral_value(rounding=rounding)
    return int(scaled)


def floor_size_to_int(size: Decimal, meta: MarketMeta) -> int:
    return int((size * meta.size_scale).to_integral_value(rounding=ROUND_DOWN))


def ceil_size_to_int(size: Decimal, meta: MarketMeta) -> int:
    return int((size * meta.size_scale).to_integral_value(rounding=ROUND_UP))


def clamp_order_size_int(wanted_size: Decimal, price: Decimal, meta: MarketMeta) -> int:
    size_int = floor_size_to_int(wanted_size, meta)
    min_base_int = ceil_size_to_int(meta.min_base_amount, meta)
    if size_int < min_base_int:
        size_int = min_base_int
    if price > 0 and meta.min_quote_amount > 0:
        min_for_quote = ceil_size_to_int(meta.min_quote_amount / price, meta)
        if size_int < min_for_quote:
            size_int = min_for_quote
    return size_int


def compute_modify_initial_size_int(
    server_initial: Decimal,
    server_remaining: Decimal,
    wanted_remaining: Decimal,
    target_price: Decimal,
    meta: MarketMeta,
) -> int:
    """Lighter modify expects initial_base_amount, not desired remaining size."""
    new_initial = server_initial + (wanted_remaining - server_remaining)
    return clamp_order_size_int(new_initial, target_price, meta)


class Quoter:
    """Minimal two-sided quoter: one bid at best_bid - spread, one ask at best_ask + spread."""

    def __init__(
        self,
        config: BotConfig,
        meta: MarketMeta,
        book: OrderBook,
        state: AccountState,
        pool: ApiKeyPool,
    ):
        self.config = config
        self.meta = meta
        self.book = book
        self.state = state
        self.pool = pool
        self._last_order_version = 0
        self._next_coi = int(time.time() * 1000) % 1_000_000_000
        self._watcher_tasks: Set[asyncio.Task] = set()

    def next_order_version(self) -> int:
        now_us = int(time.time() * 1_000_000)
        self._last_order_version = max(now_us, self._last_order_version + 1)
        return self._last_order_version

    def next_client_order_index(self) -> int:
        self._next_coi += 1
        return self._next_coi

    async def step(self) -> None:
        self.state.expire_timed_out()
        if not self.book.ready or not self.state.ready:
            return
        if self.state.has_in_flight():
            return

        own_bid = self.state.own_order(is_ask=False)
        own_ask = self.state.own_order(is_ask=True)
        best_bid = self.book.best_bid(
            own_price=own_bid.server.price if (own_bid and own_bid.server) else None,
            own_size=own_bid.server.remaining_size if (own_bid and own_bid.server) else Decimal("0"),
        )
        best_ask = self.book.best_ask(
            own_price=own_ask.server.price if (own_ask and own_ask.server) else None,
            own_size=own_ask.server.remaining_size if (own_ask and own_ask.server) else Decimal("0"),
        )
        if best_bid is None or best_ask is None:
            return

        target_bid = best_bid - self.config.spread_usd
        target_ask = best_ask + self.config.spread_usd
        if target_bid <= 0 or target_bid >= target_ask:
            return

        await self._quote_side(is_ask=False, target_price=target_bid)
        await self._quote_side(is_ask=True, target_price=target_ask)

    async def _quote_side(self, *, is_ask: bool, target_price: Decimal) -> None:
        side = "ask" if is_ask else "bid"
        price_int = round_price_to_int(target_price, self.meta, is_ask=is_ask)
        if price_int <= 0:
            return

        order = self.state.own_order(is_ask)
        if order is None:
            size_int = clamp_order_size_int(self.config.order_size, target_price, self.meta)
            coi = self.next_client_order_index()
            self.state.mark_creating(coi, is_ask)
            try:
                _, fut = await self.pool.send(
                    self.pool.signer.sign_create_order,
                    market_index=self.meta.market_index,
                    client_order_index=coi,
                    base_amount=size_int,
                    price=price_int,
                    is_ask=is_ask,
                    order_type=lighter.SignerClient.ORDER_TYPE_LIMIT,
                    time_in_force=lighter.SignerClient.ORDER_TIME_IN_FORCE_POST_ONLY,
                    self_trade_behavior_mode=lighter.SignerClient.SELF_TRADE_BEHAVIOR_REDUCE,
                )
            except Exception as exc:
                log.warning("Create %s failed locally: %s", side, exc)
                self.state.on_tx_failed(coi)
                return
            log.info("CREATE %s coi=%s price=%s size=%s", side, coi, target_price, size_int)
            self._watch_reply(coi, side, "create", fut)
            return

        if order.in_flight or order.server is None:
            return

        srv = order.server
        srv_price_int = round_price_to_int(srv.price, self.meta, is_ask=is_ask)
        new_initial_int = compute_modify_initial_size_int(
            srv.initial_size,
            srv.remaining_size,
            self.config.order_size,
            target_price,
            self.meta,
        )
        srv_initial_int = floor_size_to_int(srv.initial_size, self.meta)
        if price_int == srv_price_int and new_initial_int == srv_initial_int:
            return

        version = self.next_order_version()
        self.state.mark_modifying(order.client_order_index, version)
        try:
            _, fut = await self.pool.send(
                self.pool.signer.sign_modify_order,
                market_index=self.meta.market_index,
                order_index=srv.order_index,
                base_amount=new_initial_int,
                price=price_int,
                self_trade_behavior_mode=lighter.SignerClient.SELF_TRADE_BEHAVIOR_REDUCE,
                order_version=version,
            )
        except Exception as exc:
            log.warning("Modify %s coi=%s failed locally: %s", side, order.client_order_index, exc)
            self.state.on_tx_failed(order.client_order_index)
            return
        log.info("MODIFY %s coi=%s price=%s->%s", side, order.client_order_index, srv.price, target_price)
        self._watch_reply(order.client_order_index, side, "modify", fut)

    async def cancel_extra_order(self, srv: ServerOrder) -> None:
        log.warning("Canceling untracked extra order order_index=%s coi=%s", srv.order_index, srv.client_order_index)
        try:
            _, fut = await self.pool.send(
                self.pool.signer.sign_cancel_order,
                market_index=self.meta.market_index,
                order_index=srv.order_index,
            )
            res = await asyncio.wait_for(fut, timeout=10.0)
            if not res.ok:
                log.warning("Cancel extra order %s rejected: %s %s", srv.order_index, res.error_code, res.error_message)
        except Exception as exc:
            log.warning("Cancel extra order %s failed: %s", srv.order_index, exc)

    async def cancel_all_immediate(self) -> None:
        log.info("Sending immediate cancel-all for market %s", self.meta.market_index)
        _, fut = await self.pool.send(
            self.pool.signer.sign_cancel_all_orders,
            time_in_force=lighter.SignerClient.CANCEL_ALL_TIF_IMMEDIATE,
            timestamp_ms=0,
            cancel_all_market_index=self.meta.market_index,
        )
        res = await asyncio.wait_for(fut, timeout=10.0)
        if not res.ok:
            log.warning("Cancel-all rejected: %s %s", res.error_code, res.error_message)

    def _watch_reply(self, coi: int, side: str, kind: str, fut: asyncio.Future[TxResult]) -> None:
        async def _wait() -> None:
            try:
                res = await asyncio.wait_for(fut, timeout=10.0)
                if not res.ok:
                    log.warning(
                        "%s %s coi=%s rejected: code=%s msg=%s",
                        kind.upper(),
                        side,
                        coi,
                        res.error_code,
                        res.error_message,
                    )
                    self.state.on_tx_failed(coi)
            except asyncio.TimeoutError:
                log.warning("%s %s coi=%s timed out waiting for API reply", kind.upper(), side, coi)
                self.state.on_tx_failed(coi)
            except Exception as exc:
                log.warning("%s %s coi=%s reply error: %s", kind.upper(), side, coi, exc)
                self.state.on_tx_failed(coi)

        task = asyncio.create_task(_wait())
        self._watcher_tasks.add(task)
        task.add_done_callback(self._watcher_tasks.discard)
