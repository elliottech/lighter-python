import asyncio
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN, ROUND_UP
from enum import Enum
import json
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

import lighter

from account_state import AccountState, ServerOrder
from api_key_pool import ApiKeyPool
from config import BotConfig, MarketMeta

log = logging.getLogger(__name__)

IN_FLIGHT_TIMEOUT_S = 10.0
TX_STATUS_FAILED = 0


class OrderStatus(Enum):
    OPEN = "open"
    CREATING = "creating"
    MODIFYING = "modifying"
    CANCELING = "canceling"


@dataclass
class PendingOrder:
    status: OrderStatus
    sent_at: float
    tx_hash: Optional[str] = None
    wanted_order_version: Optional[int] = None


def round_price_to_int(price: Decimal, meta: MarketMeta, *, is_ask: bool) -> int:
    rounding = ROUND_UP if is_ask else ROUND_DOWN
    return int((price * meta.price_scale).to_integral_value(rounding=rounding))


def size_to_int(size: Decimal, meta: MarketMeta, rounding: str = ROUND_DOWN) -> int:
    return int((size * meta.size_scale).to_integral_value(rounding=rounding))


def clamp_order_size_int(wanted_size: Decimal, price: Decimal, meta: MarketMeta) -> int:
    size_int = size_to_int(wanted_size, meta, ROUND_DOWN)
    size_int = max(size_int, size_to_int(meta.min_base_amount, meta, ROUND_UP))
    if price > 0 and meta.min_quote_amount > 0:
        size_int = max(size_int, size_to_int(meta.min_quote_amount / price, meta, ROUND_UP))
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
    """Minimal two-sided quoter: one bid at mark_price - spread, one ask at mark_price + spread."""

    def __init__(
        self,
        config: BotConfig,
        meta: MarketMeta,
        state: AccountState,
        pool: ApiKeyPool,
    ):
        self.config = config
        self.meta = meta
        self.state = state
        self.pool = pool
        self.mark_price: Optional[Decimal] = None
        self._pending: Dict[Tuple[str, int], PendingOrder] = {}
        self._step_lock = asyncio.Lock()
        self._last_order_version = 0
        self._next_coi = int(time.time() * 1000) % 1_000_000_000

    def reset(self) -> None:
        self.mark_price = None
        self._pending.clear()

    def order_status(self, order_index: int) -> OrderStatus:
        pending = self._pending.get(("oi", order_index))
        return pending.status if pending is not None else OrderStatus.OPEN

    def next_order_version(self) -> int:
        now_ms = int(time.time() * 1000)
        self._last_order_version = max(now_ms, self._last_order_version + 1)
        return self._last_order_version

    def next_client_order_index(self) -> int:
        self._next_coi += 1
        return self._next_coi

    def on_tx_update(self, message: Dict[str, Any]) -> None:
        """Roll back pending orders immediately when account_tx reports a failed tx."""
        for tx in message.get("txs") or []:
            tx_hash = tx.get("hash")
            if not tx_hash:
                continue
            for key, pending in list(self._pending.items()):
                if pending.tx_hash != tx_hash:
                    continue
                failed = int(tx.get("status", -1)) == TX_STATUS_FAILED
                cancel_noop = pending.status == OrderStatus.CANCELING and self._has_cancel_app_error(tx)
                if failed or cancel_noop:
                    log.warning("Tx %s failed for %s=%s (%s); rolling back", tx_hash, key[0], key[1], pending.status.value)
                    self._pending.pop(key, None)

    @staticmethod
    def _has_cancel_app_error(tx: Dict[str, Any]) -> bool:
        raw_info = tx.get("event_info") or ""
        try:
            return bool(json.loads(raw_info).get("ae"))
        except (ValueError, TypeError, AttributeError):
            return False

    def _reconcile_pending(self) -> None:
        """Clear pending entries confirmed by account_market or past the timeout."""
        now = time.monotonic()
        for key, pending in list(self._pending.items()):
            kind, ident = key
            if pending.status == OrderStatus.CREATING:
                if any(s.client_order_index == ident for s in self.state.orders.values()):
                    self._pending.pop(key, None)
                    continue
            else:
                srv = self.state.orders.get(ident)
                if pending.status == OrderStatus.MODIFYING and (
                    srv is None or srv.order_version == pending.wanted_order_version
                ):
                    self._pending.pop(key, None)
                    continue
                if pending.status == OrderStatus.CANCELING and srv is None:
                    self._pending.pop(key, None)
                    continue
            if (now - pending.sent_at) >= IN_FLIGHT_TIMEOUT_S:
                log.warning(
                    "Order %s=%s (%s) timed out waiting for account_market; rolling back",
                    kind,
                    ident,
                    pending.status.value,
                )
                self._pending.pop(key, None)

    def _own_order(self, is_ask: bool) -> Optional[ServerOrder]:
        for srv in self.state.orders.values():
            if srv.is_ask == is_ask:
                return srv
        return None

    def _extra_orders(self) -> List[ServerOrder]:
        """Any open orders beyond 1 bid and 1 ask that are not already being canceled."""
        seen_bid = False
        seen_ask = False
        extras: List[ServerOrder] = []
        for srv in self.state.orders.values():
            if srv.is_ask:
                if not seen_ask:
                    seen_ask = True
                    continue
            else:
                if not seen_bid:
                    seen_bid = True
                    continue
            if self.order_status(srv.order_index) != OrderStatus.CANCELING:
                extras.append(srv)
        return extras

    async def drain(self) -> None:
        """Wait for any in-progress step() submission to finish before shutdown cancel-all."""
        async with self._step_lock:
            pass

    async def step(self) -> None:
        async with self._step_lock:
            await self._step_unlocked()

    async def _step_unlocked(self) -> None:
        if not self.state.ready:
            return
        self._reconcile_pending()

        extras = self._extra_orders()
        if extras:
            await asyncio.gather(*(self._cancel_extra_order(o) for o in extras))
            return

        if self.mark_price is None or self._pending:
            return

        target_bid = self.mark_price - self.config.spread_usd
        target_ask = self.mark_price + self.config.spread_usd
        if target_bid <= 0 or target_bid >= target_ask:
            return

        await asyncio.gather(
            self._quote_side(is_ask=False, target_price=target_bid),
            self._quote_side(is_ask=True, target_price=target_ask),
        )

    async def _quote_side(self, *, is_ask: bool, target_price: Decimal) -> None:
        side = "ask" if is_ask else "bid"
        price_int = round_price_to_int(target_price, self.meta, is_ask=is_ask)
        if price_int <= 0:
            return

        srv = self._own_order(is_ask)
        if srv is None:
            await self._create_order(is_ask=is_ask, side=side, target_price=target_price, price_int=price_int)
            return

        if self.order_status(srv.order_index) != OrderStatus.OPEN:
            return

        await self._modify_order(srv=srv, side=side, target_price=target_price, price_int=price_int)

    async def _create_order(
        self,
        *,
        is_ask: bool,
        side: str,
        target_price: Decimal,
        price_int: int,
    ) -> None:
        size_int = clamp_order_size_int(self.config.order_size, target_price, self.meta)
        coi = self.next_client_order_index()
        key = ("coi", coi)
        self._pending[key] = PendingOrder(
            status=OrderStatus.CREATING,
            sent_at=time.monotonic(),
        )
        try:
            resp = await self.pool.send(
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
            if resp.code != 200:
                log.warning("CREATE %s coi=%s rejected: code=%s msg=%s", side, coi, resp.code, resp.message)
                self._pending.pop(key, None)
                return
            if key in self._pending:
                self._pending[key].tx_hash = resp.tx_hash
        except Exception as exc:
            log.warning("CREATE %s coi=%s failed: %s", side, coi, exc)
            self._pending.pop(key, None)
            return
        log.info("CREATE %s coi=%s price=%s size=%s", side, coi, target_price, size_int)

    async def _modify_order(
        self,
        *,
        srv: ServerOrder,
        side: str,
        target_price: Decimal,
        price_int: int,
    ) -> None:
        srv_price_int = round_price_to_int(srv.price, self.meta, is_ask=srv.is_ask)
        new_initial_int = compute_modify_initial_size_int(
            srv.initial_size,
            srv.remaining_size,
            self.config.order_size,
            target_price,
            self.meta,
        )
        srv_initial_int = size_to_int(srv.initial_size, self.meta, ROUND_DOWN)
        if price_int == srv_price_int and new_initial_int == srv_initial_int:
            return

        key = ("oi", srv.order_index)
        version = self.next_order_version()
        self._pending[key] = PendingOrder(
            status=OrderStatus.MODIFYING,
            sent_at=time.monotonic(),
            wanted_order_version=version,
        )
        try:
            resp = await self.pool.send(
                self.pool.signer.sign_modify_order,
                market_index=self.meta.market_index,
                order_index=srv.order_index,
                base_amount=new_initial_int,
                price=price_int,
                self_trade_behavior_mode=lighter.SignerClient.SELF_TRADE_BEHAVIOR_REDUCE,
                order_version=version,
            )
            if resp.code != 200:
                log.warning("MODIFY %s order_index=%s rejected: code=%s msg=%s", side, srv.order_index, resp.code, resp.message)
                self._pending.pop(key, None)
                return
            if key in self._pending:
                self._pending[key].tx_hash = resp.tx_hash
        except Exception as exc:
            log.warning("MODIFY %s order_index=%s failed: %s", side, srv.order_index, exc)
            self._pending.pop(key, None)
            return
        log.info("MODIFY %s order_index=%s price=%s->%s", side, srv.order_index, srv.price, target_price)

    async def _cancel_extra_order(self, srv: ServerOrder) -> None:
        key = ("oi", srv.order_index)
        log.warning("Canceling untracked extra order order_index=%s coi=%s", srv.order_index, srv.client_order_index)
        self._pending[key] = PendingOrder(
            status=OrderStatus.CANCELING,
            sent_at=time.monotonic(),
        )
        try:
            resp = await self.pool.send(
                self.pool.signer.sign_cancel_order,
                market_index=self.meta.market_index,
                order_index=srv.order_index,
            )
            if resp.code != 200:
                log.warning("Cancel extra order %s rejected: %s %s", srv.order_index, resp.code, resp.message)
                self._pending.pop(key, None)
                return
            if key in self._pending:
                self._pending[key].tx_hash = resp.tx_hash
        except Exception as exc:
            log.warning("Cancel extra order %s failed: %s", srv.order_index, exc)
            self._pending.pop(key, None)

    async def cancel_all_immediate(self) -> None:
        log.info("Sending immediate cancel-all for market %s", self.meta.market_index)
        resp = await self.pool.send(
            self.pool.signer.sign_cancel_all_orders,
            time_in_force=lighter.SignerClient.CANCEL_ALL_TIF_IMMEDIATE,
            timestamp_ms=0,
            cancel_all_market_index=self.meta.market_index,
        )
        if resp.code != 200:
            log.warning("Cancel-all rejected: %s %s", resp.code, resp.message)
