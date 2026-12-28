"""
Shared helpers for the strategy examples: market data over the websocket,
Lighter integrator fees, and sending orders and waiting for their result.
"""

import asyncio
import json
import math
import re
import struct
import time
import zlib
from types import SimpleNamespace
from typing import Any, Callable, Dict, Optional

import lighter
from examples.utils import default_example_setup, ws_ping, ws_subscribe

LIGHTER_INTEGRATOR_FEE_TICKS = 100  # 1 bp (0.01%)
TIER_REFRESH_S = 5 * 60

PER_SLICE_SLIPPAGE_PCT = 3.0  # no order is priced further than this past the index price
ORDER_PRICE_GUARD_PCT = 10.0  # an order priced further than this past the index price stops the strategy
MIN_QUOTE_BUFFER = 1.05

RESTING_STATUSES = {"in-progress", "pending", "open"}
REDUCE_ONLY_CANCELED = "canceled-reduce-only"

ORDER_CONFIRMATION_TIMEOUT_S = 10
SIGNED_TX_LIFETIME_S = 11 * 60  # a signed tx can still execute for 10 minutes
CANCEL_RESEND_DELAYS_S = [5, 10, 20, 30, 60, 60, 60]
WS_AUTH_S = 8 * 60 * 60

# rejections that no retry can clear
NON_RETRYABLE_ERROR_CODES = {
    21732,  # reduce only increases position
    21738,  # invalid reduce only direction
    21739,  # not enough margin to create the order
}
RATE_LIMIT_ERROR_CODE = 23000
VOLUME_QUOTA_ABORT_THRESHOLD = 5

STRATEGY_TWAP = 1
STRATEGY_CHASE = 2
STRATEGY_ICEBERG = 3

_last_coi_ms = 0


class StrategyAbort(Exception):
    """The strategy cannot continue."""


class OrderRejected(Exception):
    """The exchange refused the transaction, so it did not execute."""

    def __init__(self, message: str):
        super().__init__(message)
        match = re.search(r"code\W{1,3}(\d+)", message)
        self.code = int(match.group(1)) if match else None


def next_client_order_index(kind: int) -> int:
    global _last_coi_ms
    _last_coi_ms = max(int(time.time() * 1000), _last_coi_ms + 1)
    ts = _last_coi_ms & ((1 << 36) - 1)
    header = ((kind & 0x7) << 1) | 1
    checksum = zlib.crc32(struct.pack("<BQ", header, ts)) & 0xFF
    return (header << 44) | (checksum << 36) | ts


# ---- setup -----------------------------------------------------------------


async def start(market_id: int, is_ask: bool, kind: int, reduce_only: bool = False) -> SimpleNamespace:
    """Connects, loads the market and the fees, and starts reading the websocket."""
    result = default_example_setup()
    if result is None:
        raise RuntimeError("Missing API key config, run examples/system_setup.py first")
    client, api_client, ws_connect = result

    s = SimpleNamespace(
        client=client,
        api_client=api_client,
        market_id=market_id,
        is_ask=is_ask,
        kind=kind,
        reduce_only=reduce_only,
        bid=None,
        ask=None,
        index=None,
        mark=None,
        working={},  # client_order_index -> latest snapshot of each resting order
        sent=set(),  # orders sent and not confirmed yet
        in_flight=set(),  # orders with a modify or cancel waiting for its result
        ws_orders={},
        filled_base=0.0,
        filled_quote=0.0,
        abort_reason=None,
        wake=asyncio.Event(),
        quota_rejections=0,
        fees=None,
        fees_at=0.0,
    )

    details = await lighter.OrderApi(api_client).order_book_details()
    perps = [(m, False) for m in details.order_book_details or []]
    spot = [(m, True) for m in details.spot_order_book_details or []]
    for market, is_spot in perps + spot:
        if int(market.market_id) == market_id:
            s.size_decimals = int(market.size_decimals)
            s.price_decimals = int(market.price_decimals)
            s.min_base = float(market.min_base_amount)
            s.min_quote = float(market.min_quote_amount)
            s.is_spot = is_spot
            break
    else:
        raise ValueError(f"Market {market_id} not found")

    await integrator_fees(s)
    s.reader = asyncio.create_task(stream(s, ws_connect))
    return s


async def stop(s: SimpleNamespace) -> None:
    """Cancels what is still resting and closes the connections."""
    try:
        await asyncio.gather(*[cancel_order(s, order) for order in list(s.working.values())])
    finally:
        s.reader.cancel()
        await s.client.close()
        await s.api_client.close()


def auth_token(s: SimpleNamespace, deadline_s: int = 10 * 60) -> str:
    auth, err = s.client.create_auth_token_with_expiry(deadline_s)
    if err is not None:
        raise RuntimeError(f"Auth token error: {err}")
    return auth


async def integrator_fees(s: SimpleNamespace) -> Dict[str, int]:
    """Lighter as integrator: 1 bp for Standard accounts, nothing for Plus/Premium and pools.

    Standard accounts must approve the fee collector once, see examples/integrator/approve.py.
    The account tier is reloaded every few minutes; a failed reload keeps the last one.
    """
    if s.fees is not None and time.time() - s.fees_at < TIER_REFRESH_S:
        return s.fees
    try:
        cfg = await lighter.InfoApi(s.api_client).system_config()
        limits = await lighter.AccountApi(s.api_client).account_limits(
            account_index=s.client.account_index,
            authorization=auth_token(s),
        )
    except Exception:
        if s.fees is None:
            raise
        return s.fees

    s.fees_at = time.time()
    s.fees = {"integrator_account_index": 0, "integrator_taker_fee": 0, "integrator_maker_fee": 0}
    if cfg.fee_collector_account_index > 0 and limits.user_tier == "standard":
        max_taker = cfg.max_integrator_spot_taker_fee if s.is_spot else cfg.max_integrator_perps_taker_fee
        max_maker = cfg.max_integrator_spot_maker_fee if s.is_spot else cfg.max_integrator_perps_maker_fee
        s.fees = {
            "integrator_account_index": cfg.fee_collector_account_index,
            "integrator_taker_fee": min(LIGHTER_INTEGRATOR_FEE_TICKS, max_taker),
            "integrator_maker_fee": min(LIGHTER_INTEGRATOR_FEE_TICKS, max_maker),
        }
    return s.fees


# ---- prices and sizes --------------------------------------------------------


def round_size(s: SimpleNamespace, size: float) -> float:
    return round(size, s.size_decimals)


def round_price(s: SimpleNamespace, price: float) -> float:
    """Rounds away from the market: up for sells, down for buys."""
    scale = 10 ** s.price_decimals
    units = math.ceil(price * scale - 1e-9) if s.is_ask else math.floor(price * scale + 1e-9)
    return units / scale


def price_units(s: SimpleNamespace, price: float) -> int:
    return max(1, round(price * 10 ** s.price_decimals))


def size_units(s: SimpleNamespace, size: float) -> int:
    return round(size * 10 ** s.size_decimals)


def index_bound(s: SimpleNamespace, percent: float) -> float:
    """The worst price an order may take: percent above the index for buys, below it for sells."""
    return s.index * (1 - percent / 100) if s.is_ask else s.index * (1 + percent / 100)


def cap_at_bound(s: SimpleNamespace, price: float, bound: float) -> float:
    return max(price, bound) if s.is_ask else min(price, bound)


def worst_price(percent: float, is_short: bool, best_price: float) -> float:
    return best_price * (1 + percent / 100 * (-1 if is_short else 1))


def min_slice_size(s: SimpleNamespace, price: Optional[float] = None) -> float:
    """Smallest order the exchange accepts, with a small buffer on the minimum notional."""
    size = s.min_base
    if price:
        size = max(size, s.min_quote * MIN_QUOTE_BUFFER / price)
    scale = 10 ** s.size_decimals
    return max(1, math.ceil(size * scale - 1e-9)) / scale


def is_resting(order: Dict[str, Any]) -> bool:
    return order["status"] in RESTING_STATUSES


def resting_unfilled(s: SimpleNamespace) -> float:
    return round_size(s, sum(o["size"] - o["filled_base"] for o in s.working.values()))


# ---- websocket ---------------------------------------------------------------


def snapshot(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raw = raw.to_dict()
    return {
        "coi": int(raw["client_order_index"]),
        "order_index": int(raw["order_index"]),
        "status": raw["status"],
        "price": float(raw["price"]),
        "size": float(raw["initial_base_amount"]),
        "filled_base": float(raw["filled_base_amount"]),
        "filled_quote": float(raw["filled_quote_amount"]),
    }


def on_ws_order(s: SimpleNamespace, order: Dict[str, Any]) -> None:
    coi = order["coi"]
    if coi not in s.working and coi not in s.sent:
        return
    s.ws_orders[coi] = order
    # an order with a modify or cancel in flight is credited from that result
    if coi in s.working and coi not in s.in_flight:
        credit(s, order)
        if not is_resting(order):
            s.wake.set()


async def stream(s: SimpleNamespace, ws_connect: Any) -> None:
    """Keeps the best bid/ask, the index price and our orders up to date, reconnecting when needed."""
    stats_channel = "spot_market_stats" if s.is_spot else "market_stats"
    async for ws in ws_connect:
        connected_at = time.time()
        book: Dict[str, Dict[float, float]] = {"bids": {}, "asks": {}}
        try:
            await ws.send(
                json.dumps(
                    {"type": "subscribe", "channel": stats_channel, "market_ids": [s.market_id], "partial": True}
                )
            )
            await ws_subscribe(ws, f"order_book/{s.market_id}")
            await ws_subscribe(ws, f"account_all_orders/{s.client.account_index}", auth=auth_token(s, WS_AUTH_S))

            async for raw in ws:
                msg = json.loads(raw)
                msg_type = msg.get("type", "")
                if msg_type == "ping":
                    await ws_ping(ws)
                elif msg_type in ("subscribed/order_book", "update/order_book"):
                    for side in ("bids", "asks"):
                        if msg_type == "subscribed/order_book":
                            book[side].clear()
                        for level in msg["order_book"].get(side) or []:
                            price, size = float(level["price"]), float(level["size"])
                            if size > 0:
                                book[side][price] = size
                            else:
                                book[side].pop(price, None)
                    s.bid = max(book["bids"]) if book["bids"] else None
                    s.ask = min(book["asks"]) if book["asks"] else None
                elif "market_stats" in msg_type:
                    stats = msg.get("market_stats") or {}
                    stats = stats if "market_id" in stats else stats.get(str(s.market_id), {})
                    if stats.get("index_price"):
                        s.index = float(stats["index_price"])
                    if stats.get("mark_price"):
                        s.mark = float(stats["mark_price"])
                elif msg_type in ("subscribed/account_all_orders", "update/account_all_orders"):
                    for orders in (msg.get("orders") or {}).values():
                        for order in orders:
                            on_ws_order(s, snapshot(order))
                    if msg_type.startswith("subscribed"):
                        # an order that left the book while disconnected gets its final state over REST
                        for coi in [c for c in s.working if c not in s.in_flight and c not in s.ws_orders]:
                            latest = await fetch_order(s, coi)
                            if latest is not None:
                                on_ws_order(s, latest)

                if time.time() - connected_at > WS_AUTH_S - 10 * 60:
                    break  # reconnect before the auth token expires
        except Exception as e:
            print(f"websocket disconnected: {e!r}")
        finally:
            # never trade on prices from a dead connection
            s.bid = s.ask = s.index = s.mark = None
            s.ws_orders.clear()
            await ws.close()
        await asyncio.sleep(1)


# ---- orders ------------------------------------------------------------------


def credit(s: SimpleNamespace, order: Dict[str, Any]) -> None:
    """Adds the fills of this order snapshot that were not counted yet."""
    coi = order["coi"]
    counted = s.working.get(coi)
    s.filled_base = round_size(s, s.filled_base + order["filled_base"] - (counted["filled_base"] if counted else 0))
    s.filled_quote += order["filled_quote"] - (counted["filled_quote"] if counted else 0)

    if is_resting(order):
        s.working[coi] = order
    else:
        s.working.pop(coi, None)
        s.ws_orders.pop(coi, None)

    if s.reduce_only and order["status"] == REDUCE_ONLY_CANCELED:
        s.abort_reason = "No position left to reduce, the reduce-only order was canceled by the exchange"
        s.wake.set()


def check(s: SimpleNamespace) -> None:
    if s.abort_reason:
        raise StrategyAbort(s.abort_reason)


async def sleep(s: SimpleNamespace, seconds: float, wake_on_fill: bool = True) -> None:
    """Sleeps, returning early when a resting order is done."""
    s.wake.clear()
    try:
        if wake_on_fill:
            await asyncio.wait_for(s.wake.wait(), max(0.0, seconds))
        else:
            await asyncio.sleep(max(0.0, seconds))
    except asyncio.TimeoutError:
        pass
    check(s)


def check_price_near_index(s: SimpleNamespace, price: float) -> None:
    """Backstop: an order priced far past the index (mark when there is no index) is never sent."""
    reference = s.index or s.mark
    if not reference:
        raise StrategyAbort("No index price to check the order price against")
    distance = ORDER_PRICE_GUARD_PCT / 100
    bound = reference * (1 - distance) if s.is_ask else reference * (1 + distance)
    if cap_at_bound(s, price, bound) != price:
        raise StrategyAbort(f"Order price {price} is more than {ORDER_PRICE_GUARD_PCT}% past the index price")


async def send(s: SimpleNamespace, call: Callable[..., Any], **kwargs: Any) -> bool:
    """True when the exchange accepted the tx, False when the outcome is unknown.

    Raises OrderRejected when the exchange refused it.
    """
    try:
        _, _, err = await call(market_index=s.market_id, **kwargs)
    except lighter.exceptions.ApiException as e:
        rejection = OrderRejected(str(e).strip().split("\n")[-1])
        if rejection.code is None:
            return False
        raise rejection
    except Exception as e:
        print(f"send failed, the order may still execute: {e!r}")
        return False
    if err is not None:
        raise OrderRejected(str(err))
    return True


def handle_rejection(s: SimpleNamespace, error: OrderRejected) -> None:
    """Stops the strategy for rejections that no retry can clear."""
    print(f"order rejected: {error}")
    if error.code in NON_RETRYABLE_ERROR_CODES:
        raise StrategyAbort(str(error))
    is_volume_quota = error.code == RATE_LIMIT_ERROR_CODE and "volume quota" in str(error).lower()
    s.quota_rejections = s.quota_rejections + 1 if is_volume_quota else 0
    if s.quota_rejections >= VOLUME_QUOTA_ABORT_THRESHOLD:
        raise StrategyAbort(
            f"Stopped after {VOLUME_QUOTA_ABORT_THRESHOLD} orders in a row were rejected for not enough volume quota"
        )


async def fetch_order(s: SimpleNamespace, coi: int) -> Optional[Dict[str, Any]]:
    """Latest state of one of our orders over REST, None when the exchange does not know it."""
    response = await lighter.OrderApi(s.api_client).account_orders(
        authorization=auth_token(s),
        client_order_indexes=str(coi),
        account_index=s.client.account_index,
    )
    return snapshot(response.orders[0]) if response.orders else None


async def watch_order(
    s: SimpleNamespace,
    coi: int,
    predicate: Callable[[Dict[str, Any]], bool],
    timeout_s: float,
) -> Optional[Dict[str, Any]]:
    """Waits for the order to match the predicate on the websocket, checking REST every 10 seconds.

    Returns None when the exchange says it has no such order; raises when it could not be looked up
    or never matched.
    """
    deadline = time.time() + timeout_s
    next_lookup = time.time() + ORDER_CONFIRMATION_TIMEOUT_S
    while True:
        order = s.ws_orders.get(coi)
        if order and predicate(order):
            return order
        if time.time() >= next_lookup:
            error = None
            try:
                order = await fetch_order(s, coi)
            except Exception as e:
                order, error = None, e
            if order and predicate(order):
                return order
            if time.time() >= deadline:
                if error is not None:
                    raise error
                if order is not None:
                    raise TimeoutError(f"Order {coi} not confirmed within {timeout_s}s")
                return None
            next_lookup = time.time() + ORDER_CONFIRMATION_TIMEOUT_S
        await asyncio.sleep(0.05)


async def submit_order(
    s: SimpleNamespace,
    size: float,
    price: float,
    market: bool = False,
    post_only: bool = False,
    expiry_s: int = 60 * 60,
) -> Optional[Dict[str, Any]]:
    """Sends an order and waits until the exchange confirms it (a market order: until it is done).

    Returns the confirmed order with its fills already counted, or None when it was not placed and
    can be retried. Raises StrategyAbort when it cannot be retried or its outcome stays unknown.
    """
    check(s)
    check_price_near_index(s, price)
    if market:
        order_type, time_in_force, expiry = s.client.ORDER_TYPE_MARKET, s.client.ORDER_TIME_IN_FORCE_IMMEDIATE_OR_CANCEL, 0
    else:
        order_type = s.client.ORDER_TYPE_LIMIT
        time_in_force = s.client.ORDER_TIME_IN_FORCE_POST_ONLY if post_only else s.client.ORDER_TIME_IN_FORCE_GOOD_TILL_TIME
        expiry = int(time.time() * 1000) + expiry_s * 1000

    coi = next_client_order_index(s.kind)
    s.sent.add(coi)
    try:
        try:
            executed = await send(
                s,
                s.client.create_order,
                client_order_index=coi,
                base_amount=size_units(s, size),
                price=price_units(s, price),
                is_ask=s.is_ask,
                order_type=order_type,
                time_in_force=time_in_force,
                reduce_only=s.reduce_only,
                order_expiry=expiry,
                **(await integrator_fees(s)),
            )
        except OrderRejected as e:
            handle_rejection(s, e)
            return None

        try:
            order = await watch_order(s, coi, lambda o: not market or not is_resting(o), SIGNED_TX_LIFETIME_S)
        except Exception as e:
            raise StrategyAbort(f"Order {coi} could not be confirmed: {e!r}")
        if order is None:
            if executed:
                raise StrategyAbort(f"Order {coi} was placed but never confirmed")
            return None

        s.quota_rejections = 0
        credit(s, order)
        print(
            f"{'market' if market else 'limit'} order size={size} price={price} -> {order['status']}, "
            f"filled {order['filled_base']}"
        )
        return order
    finally:
        s.sent.discard(coi)


async def modify_order(
    s: SimpleNamespace,
    order: Dict[str, Any],
    size: float,
    price: float,
) -> Optional[Dict[str, Any]]:
    """Modifies a resting order and waits until the change applied or the order is done.

    Returns the latest order with its fills counted, or None when the modify failed.
    """
    check(s)
    check_price_near_index(s, price)
    coi = order["coi"]

    def applied(o: Dict[str, Any]) -> bool:
        same = price_units(s, o["price"]) == price_units(s, price) and size_units(s, o["size"]) == size_units(s, size)
        return same or not is_resting(o)

    s.in_flight.add(coi)
    try:
        error: Optional[Exception] = None
        try:
            await send(
                s,
                s.client.modify_order,
                order_index=order["order_index"],
                base_amount=size_units(s, size),
                price=price_units(s, price),
                **(await integrator_fees(s)),
            )
        except OrderRejected as e:
            handle_rejection(s, e)
            error = e
        try:
            latest = await watch_order(s, coi, applied, ORDER_CONFIRMATION_TIMEOUT_S)
        except Exception as e:
            latest, error = None, error or e
        if latest is None:
            print(f"modify failed: {error!r}")
            return None
        s.quota_rejections = 0
        credit(s, latest)
        return latest
    finally:
        s.in_flight.discard(coi)


async def cancel_order(s: SimpleNamespace, order: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Cancels a resting order, resending the cancel until the order is done. Counts its final fills."""
    coi = order["coi"]

    async def send_cancel() -> None:
        try:
            await send(s, s.client.cancel_order, order_index=order["order_index"])
        except OrderRejected:
            pass

    async def resend() -> None:
        # a rate-limited or dropped cancel leaves the order filling on the book
        for delay in CANCEL_RESEND_DELAYS_S:
            await asyncio.sleep(delay)
            await send_cancel()

    s.in_flight.add(coi)
    resender = None
    try:
        await send_cancel()
        resender = asyncio.create_task(resend())
        timeout_s = sum(CANCEL_RESEND_DELAYS_S) + ORDER_CONFIRMATION_TIMEOUT_S
        latest = await watch_order(s, coi, lambda o: not is_resting(o), timeout_s)
        if latest is None:
            s.working.pop(coi, None)  # the exchange does not know the order
        else:
            credit(s, latest)
        return latest
    except Exception as e:
        print(f"cancel of order {coi} failed: {e!r}")
        return None
    finally:
        if resender is not None:
            resender.cancel()
        s.in_flight.discard(coi)
