"""Shared helpers for the strategy examples: market data, integrator fees, triggers, and WS tx lifecycle."""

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
import websockets
from examples.utils import default_example_setup, ws_ping, ws_subscribe

LIGHTER_INTEGRATOR_FEE_TICKS = 100  # 1 bp (0.01%)
TIER_REFRESH_S = 5 * 60
POOL_ACCOUNT_TYPES = {2, 3}  # PublicPool, InsuranceFund

PER_SLICE_SLIPPAGE_PCT = 3.0
ORDER_PRICE_GUARD_PCT = 10.0
MIN_QUOTE_BUFFER = 1.05

ORDER_CONFIRMATION_TIMEOUT_S = 10
SIGNED_TX_LIFETIME_S = 11 * 60  # signed tx stays valid for 10 min (+1 min skew)
CANCEL_RESEND_DELAYS_S = [5, 10, 20, 30, 60, 60, 60]
WS_TX_TIMEOUT_S = 10

RESTING_STATUSES = {"in-progress", "pending", "open"}
NON_RETRYABLE_ERROR_CODES = {21732, 21738, 21739}  # reduce-only exhausted / invalid direction / insufficient margin
RATE_LIMIT_ERROR_CODE = 23000
VOLUME_QUOTA_ABORT_THRESHOLD = 5

STRATEGY_TWAP = 1
STRATEGY_CHASE = 2
STRATEGY_ICEBERG = 3

_last_coi_ms = 0


class StrategyAbort(Exception):
    pass


class OrderRejected(Exception):
    def __init__(self, message: str, code: Optional[int] = None):
        super().__init__(message)
        if code is None:
            match = re.search(r"code\W{1,3}(\d+)", message)
            code = int(match.group(1)) if match else None
        self.code = code


def next_client_order_index(kind: int) -> int:
    global _last_coi_ms
    _last_coi_ms = max(int(time.time() * 1000), _last_coi_ms + 1)
    ts = _last_coi_ms & ((1 << 36) - 1)
    header = ((kind & 0x7) << 1) | 1
    checksum = zlib.crc32(struct.pack("<BQ", header, ts)) & 0xFF
    return (header << 44) | (checksum << 36) | ts


def auth_token(s: SimpleNamespace, deadline_s: int = 10 * 60) -> str:
    auth, err = s.client.create_auth_token_with_expiry(deadline_s)
    if err is not None:
        raise RuntimeError(f"Auth token error: {err}")
    return auth


async def integrator_fees(s: SimpleNamespace) -> Dict[str, int]:
    """Custom partner integrator if provided; otherwise Lighter (1 bp Standard, 0 Plus/Premium & pools, refreshed every 5 min)."""
    if s.custom_integrator or s.is_pool:
        return s.fees
    if s.fees is not None and time.time() - s.fees_at < TIER_REFRESH_S:
        return s.fees
    try:
        cfg = await lighter.InfoApi(s.api_client).system_config()
        limits = await lighter.AccountApi(s.api_client).account_limits(
            account_index=s.client.account_index, authorization=auth_token(s),
        )
    except Exception:
        if s.fees is None:
            raise
        return s.fees

    s.cfg = cfg
    s.fees_at = time.time()
    s.fees = {"integrator_account_index": 0, "integrator_taker_fee": 0, "integrator_maker_fee": 0}
    if cfg.fee_collector_account_index > 0 and (limits.user_tier or "standard").lower() == "standard":
        max_taker = cfg.max_integrator_spot_taker_fee if s.is_spot else cfg.max_integrator_perps_taker_fee
        max_maker = cfg.max_integrator_spot_maker_fee if s.is_spot else cfg.max_integrator_perps_maker_fee
        s.fees = {
            "integrator_account_index": cfg.fee_collector_account_index,
            "integrator_taker_fee": min(LIGHTER_INTEGRATOR_FEE_TICKS, max_taker),
            "integrator_maker_fee": min(LIGHTER_INTEGRATOR_FEE_TICKS, max_maker),
        }
    return s.fees


async def ensure_integrator_approved(s: SimpleNamespace, acc: Any) -> None:
    collector = s.fees["integrator_account_index"]
    now_ms = int(time.time() * 1000)
    for a in (acc.approved_integrators if acc else None) or []:
        max_t = a.max_spot_taker_fee if s.is_spot else a.max_perps_taker_fee
        max_m = a.max_spot_maker_fee if s.is_spot else a.max_perps_maker_fee
        if (
            a.account_index == collector
            and a.approval_expiry > now_ms + 24 * 3600 * 1000
            and max_t >= s.fees["integrator_taker_fee"]
            and max_m >= s.fees["integrator_maker_fee"]
        ):
            return
    raise RuntimeError(
        f"Integrator ({collector}) is not approved for this account. "
        "Run examples/integrator/approve.py (https://github.com/elliottech/lighter-python/blob/main/examples/integrator/approve.py) "
        "or approve in the Lighter web app once first."
    )


async def wait_for_trigger(s: SimpleNamespace, trigger: Dict[str, Any]) -> None:
    """Armed state: waits until trigger['source'] on trigger['market_id'] crosses trigger['threshold']."""
    mid_id = int(trigger["market_id"])
    source, op, threshold = trigger["source"], trigger["operator"], float(trigger["threshold"])
    field = {"index": "index", "mark": "mark", "mid": "mid", "best-bid": "bid", "best-ask": "ask"}[source]
    print(f"armed: waiting for market {mid_id} {source} {op} {threshold}")
    while True:
        price = s.prices.get(mid_id, {}).get(field)
        if price is not None and ((op == "above" and price > threshold) or (op == "below" and price < threshold)):
            print(f"triggered: market {mid_id} {source}={price} {op} {threshold}")
            return
        await asyncio.sleep(0.1)


async def start(
    market_id: int,
    is_ask: bool,
    kind: int,
    reduce_only: bool = False,
    trigger: Optional[Dict[str, Any]] = None,
    client: Optional[lighter.SignerClient] = None,
    api_client: Optional[lighter.ApiClient] = None,
    ws_url: Optional[str] = None,
    integrator: Optional[Dict[str, int]] = None,
) -> SimpleNamespace:
    owns_clients = client is None
    if client is None:
        result = default_example_setup(nonce_management_type=lighter.nonce_manager.NonceManagerType.NONE)
        if result is None:
            raise RuntimeError("Missing API key config, run examples/system_setup.py first")
        client, api_client, ws_connect = result
    else:
        api_client = api_client or client.api_client
        url = ws_url or client.url.replace("https", "wss").replace("http", "ws").rstrip("/") + "/stream"
        ws_connect = websockets.connect(url)

    s = SimpleNamespace(
        client=client, api_client=api_client, owns_clients=owns_clients,
        market_id=market_id, is_ask=is_ask, kind=kind,
        reduce_only=reduce_only, api_key_index=next(iter(client.api_key_dict)), last_nonce=0,
        bid=None, ask=None, index=None, mark=None, prices={}, ws=None, ws_ready=asyncio.Event(),
        pending_txs={}, tx_seq=0, working={}, sent=set(), in_flight=set(), ws_orders={},
        filled_base=0.0, filled_quote=0.0, abort_reason=None, wake=asyncio.Event(),
        quota_rejections=0, fees=None, fees_at=0.0, cfg=None, is_pool=False,
        custom_integrator=integrator is not None, perps_ids=[], spot_ids=[],
    )

    details = await lighter.OrderApi(api_client).order_book_details()
    by_id: Dict[int, Any] = {int(m.market_id): (m, False) for m in details.order_book_details or []}
    for sp in details.spot_order_book_details or []:
        by_id[int(sp.market_id)] = (sp, True)
    if market_id not in by_id:
        raise ValueError(f"Market {market_id} not found")
    m, s.is_spot = by_id[market_id]
    s.size_decimals, s.price_decimals = int(m.size_decimals), int(m.price_decimals)
    s.min_base, s.min_quote = float(m.min_base_amount), float(m.min_quote_amount)

    sub_ids = {market_id} | ({int(trigger["market_id"])} if trigger else set())
    for mid in sub_ids:
        if mid not in by_id:
            raise ValueError(f"Market {mid} not found")
        (s.spot_ids if by_id[mid][1] else s.perps_ids).append(mid)

    resp = await lighter.AccountApi(api_client).account(by="index", value=str(client.account_index))
    acc = resp.accounts[0] if resp.accounts else None
    if integrator is not None:
        s.fees = {
            "integrator_account_index": int(integrator.get("integrator_account_index", 0)),
            "integrator_taker_fee": int(integrator.get("integrator_taker_fee", 0)),
            "integrator_maker_fee": int(integrator.get("integrator_maker_fee", 0)),
        }
        if s.fees["integrator_account_index"] > 0:
            await ensure_integrator_approved(s, acc)
    elif acc and acc.account_type in POOL_ACCOUNT_TYPES:
        s.is_pool = True
        s.fees = {"integrator_account_index": 0, "integrator_taker_fee": 0, "integrator_maker_fee": 0}
    else:
        await integrator_fees(s)
        if s.fees["integrator_account_index"] > 0:
            await ensure_integrator_approved(s, acc)

    s.reader = asyncio.create_task(stream(s, ws_connect))
    if trigger:
        await wait_for_trigger(s, trigger)
    return s


async def stop(s: SimpleNamespace) -> None:
    try:
        await asyncio.gather(*[cancel_order(s, o) for o in list(s.working.values())])
    finally:
        s.reader.cancel()
        if s.owns_clients:
            await s.client.close()
            await s.api_client.close()


def round_size(s: SimpleNamespace, size: float) -> float:
    return round(size, s.size_decimals)


def round_price(s: SimpleNamespace, price: float) -> float:
    scale = 10 ** s.price_decimals
    return (math.ceil(price * scale - 1e-9) if s.is_ask else math.floor(price * scale + 1e-9)) / scale


def price_units(s: SimpleNamespace, price: float) -> int:
    return max(1, math.floor((price + 0.1 * (10 ** -s.price_decimals)) * (10 ** s.price_decimals)))


def size_units(s: SimpleNamespace, size: float) -> int:
    return math.floor((size + 0.1 * (10 ** -s.size_decimals)) * (10 ** s.size_decimals))


def index_bound(s: SimpleNamespace, percent: float) -> float:
    return s.index * (1 - percent / 100) if s.is_ask else s.index * (1 + percent / 100)


def cap_at_bound(s: SimpleNamespace, price: float, bound: float) -> float:
    return max(price, bound) if s.is_ask else min(price, bound)


def worst_price(percent: float, is_short: bool, best_price: float) -> float:
    return best_price * (1 + percent / 100 * (-1 if is_short else 1))


def min_slice_size(s: SimpleNamespace, price: Optional[float] = None) -> float:
    size = max(s.min_base, s.min_quote * MIN_QUOTE_BUFFER / price) if price else s.min_base
    scale = 10 ** s.size_decimals
    return max(1, math.ceil(size * scale - 1e-9)) / scale


def is_resting(order: Dict[str, Any]) -> bool:
    return order["status"] in RESTING_STATUSES


def resting_unfilled(s: SimpleNamespace) -> float:
    return round_size(s, sum(o["size"] - o["filled_base"] for o in s.working.values()))


def snapshot(raw: Any) -> Dict[str, Any]:
    raw = raw if isinstance(raw, dict) else raw.to_dict()
    return {
        "coi": int(raw["client_order_index"]), "order_index": int(raw["order_index"]),
        "status": raw["status"], "price": float(raw["price"]),
        "size": float(raw["initial_base_amount"]),
        "filled_base": float(raw["filled_base_amount"]), "filled_quote": float(raw["filled_quote_amount"]),
    }


def credit(s: SimpleNamespace, order: Dict[str, Any]) -> None:
    coi = order["coi"]
    prev = s.working.get(coi)
    s.filled_base = round_size(s, s.filled_base + order["filled_base"] - (prev["filled_base"] if prev else 0))
    s.filled_quote += order["filled_quote"] - (prev["filled_quote"] if prev else 0)
    if is_resting(order):
        s.working[coi] = order
        prev_ws = s.ws_orders.get(coi)
        if prev_ws is None or (is_resting(prev_ws) and order["filled_base"] >= prev_ws["filled_base"]):
            s.ws_orders[coi] = order
    else:
        s.working.pop(coi, None)
        s.ws_orders.pop(coi, None)
    if s.reduce_only and order["status"] == "canceled-reduce-only":
        s.abort_reason = "No position left to reduce, reduce-only order canceled"
        s.wake.set()


def on_ws_order(s: SimpleNamespace, order: Dict[str, Any]) -> None:
    coi = order["coi"]
    if coi not in s.working and coi not in s.sent:
        return
    s.ws_orders[coi] = order
    if coi in s.working and coi not in s.in_flight:
        credit(s, order)
        if not is_resting(order):
            s.wake.set()


def _apply_stats(s: SimpleNamespace, st: Dict[str, Any]) -> None:
    if not st or "market_id" not in st:
        return
    mid = int(st["market_id"])
    p = s.prices.setdefault(mid, {"bid": None, "ask": None, "mid": None, "index": None, "mark": None})
    for src, dst in (("best_bid_price", "bid"), ("best_ask_price", "ask"), ("mid_price", "mid"), ("index_price", "index"), ("mark_price", "mark")):
        if st.get(src):
            p[dst] = float(st[src])
    if p["mid"] is None and p["bid"] is not None and p["ask"] is not None:
        p["mid"] = (p["bid"] + p["ask"]) / 2
    if mid == s.market_id:
        s.bid, s.ask, s.index, s.mark = p["bid"], p["ask"], p["index"], p["mark"]


async def stream(s: SimpleNamespace, ws_connect: Any) -> None:
    """Streams market_stats (bid/ask/index/mark), account_all_orders, and jsonapi/sendtx responses."""
    async for ws in ws_connect:
        s.ws = ws
        s.ws_ready.set()
        try:
            if s.perps_ids:
                await ws.send(json.dumps({"type": "subscribe", "channel": "market_stats", "market_ids": s.perps_ids, "partial": True}))
            if s.spot_ids:
                await ws.send(json.dumps({"type": "subscribe", "channel": "spot_market_stats", "market_ids": s.spot_ids, "partial": True}))
            await ws_subscribe(ws, f"account_all_orders/{s.client.account_index}", auth=auth_token(s, 8 * 3600))
            async for raw in ws:
                msg = json.loads(raw)
                t = msg.get("type", "")
                if t == "ping":
                    await ws_ping(ws)
                elif msg.get("id") in s.pending_txs:
                    fut = s.pending_txs.pop(msg["id"])
                    if not fut.done():
                        fut.set_result(msg)
                elif "market_stats" in t:
                    payload = msg.get("market_stats") or msg.get("spot_market_stats") or {}
                    entries = [payload] if "market_id" in payload else payload.values()
                    for st in entries:
                        _apply_stats(s, st)
                elif t in ("subscribed/account_all_orders", "update/account_all_orders"):
                    for orders in (msg.get("orders") or {}).values():
                        for o in orders:
                            on_ws_order(s, snapshot(o))
                    if t.startswith("subscribed"):
                        for coi in [c for c in s.working if c not in s.in_flight and c not in s.ws_orders]:
                            latest = await fetch_order(s, coi)
                            if latest is not None:
                                on_ws_order(s, latest)
        except Exception as e:
            print(f"websocket disconnected: {e!r}")
        finally:
            s.ws = None
            s.ws_ready.clear()
            for fut in list(s.pending_txs.values()):
                if not fut.done():
                    fut.set_exception(ConnectionError("websocket disconnected"))
            s.pending_txs.clear()
            s.bid = s.ask = s.index = s.mark = None
            s.prices.clear()
            s.ws_orders.clear()
            await ws.close()
        await asyncio.sleep(1)


async def sleep(s: SimpleNamespace, seconds: float, wake_on_fill: bool = True) -> None:
    s.wake.clear()
    try:
        await (asyncio.wait_for(s.wake.wait(), max(0.0, seconds)) if wake_on_fill else asyncio.sleep(max(0.0, seconds)))
    except asyncio.TimeoutError:
        pass
    if s.abort_reason:
        raise StrategyAbort(s.abort_reason)


def check_guard(s: SimpleNamespace, price: float) -> None:
    if s.abort_reason:
        raise StrategyAbort(s.abort_reason)
    ref = s.index or s.mark
    if not ref:
        raise StrategyAbort("No index price to check the order price against")
    bound = ref * (1 - ORDER_PRICE_GUARD_PCT / 100) if s.is_ask else ref * (1 + ORDER_PRICE_GUARD_PCT / 100)
    if cap_at_bound(s, price, bound) != price:
        raise StrategyAbort(f"Order price {price} is more than {ORDER_PRICE_GUARD_PCT}% past the index price")


def handle_rejection(s: SimpleNamespace, err: OrderRejected) -> None:
    print(f"order rejected: {err}")
    if err.code in NON_RETRYABLE_ERROR_CODES:
        raise StrategyAbort(str(err))
    is_quota = err.code == RATE_LIMIT_ERROR_CODE and "volume quota" in str(err).lower()
    s.quota_rejections = s.quota_rejections + 1 if is_quota else 0
    if s.quota_rejections >= VOLUME_QUOTA_ABORT_THRESHOLD:
        raise StrategyAbort(f"Stopped after {VOLUME_QUOTA_ABORT_THRESHOLD} consecutive volume quota rejections")


async def send_ws_tx(s: SimpleNamespace, sign_fn: Callable[..., Any], **kwargs: Any) -> bool:
    """Signs locally with skip_nonce=1 and sends via WS jsonapi/sendtx.

    Returns True if accepted, False if outcome is unknown (disconnect/timeout).
    Raises OrderRejected if the exchange definitively refused the tx.
    """
    s.last_nonce = max(int(time.time() * 1000), s.last_nonce + 1)
    tx_type, tx_info, _, err = sign_fn(skip_nonce=1, nonce=s.last_nonce, api_key_index=s.api_key_index, **kwargs)
    if err is not None:
        raise OrderRejected(str(err))
    try:
        await asyncio.wait_for(s.ws_ready.wait(), WS_TX_TIMEOUT_S)
    except asyncio.TimeoutError:
        return False
    ws = s.ws
    if ws is None:
        return False

    s.tx_seq += 1
    req_id = f"tx-{s.tx_seq}"
    fut: asyncio.Future[Dict[str, Any]] = asyncio.get_running_loop().create_future()
    s.pending_txs[req_id] = fut
    try:
        # embed tx_info verbatim so int64 order IDs are not rounded
        payload = f'{{"type":"jsonapi/sendtx","data":{{"id":{json.dumps(req_id)},"tx_type":{int(tx_type)},"tx_info":{tx_info}}}}}'
        await ws.send(payload)
        resp = await asyncio.wait_for(fut, WS_TX_TIMEOUT_S)
    except Exception as e:
        s.pending_txs.pop(req_id, None)
        print(f"ws sendtx failed, order may still execute: {e!r}")
        return False

    error = resp.get("error")
    if error:
        raise OrderRejected(error.get("message", str(error)), error.get("code"))
    code = resp.get("code")
    if code is not None and code != 200:
        raise OrderRejected(resp.get("message", f"code {code}"), int(code))
    return True


async def fetch_order(s: SimpleNamespace, coi: int) -> Optional[Dict[str, Any]]:
    resp = await lighter.OrderApi(s.api_client).account_orders(
        authorization=auth_token(s), client_order_indexes=str(coi), account_index=s.client.account_index,
    )
    return snapshot(resp.orders[0]) if resp.orders else None


async def watch_order(
    s: SimpleNamespace, coi: int, predicate: Callable[[Dict[str, Any]], bool], timeout_s: float = ORDER_CONFIRMATION_TIMEOUT_S,
) -> Optional[Dict[str, Any]]:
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
            ws = s.ws_orders.get(coi)
            if ws and predicate(ws) and (not is_resting(ws) or order is None or ws["filled_base"] > order["filled_base"]):
                return ws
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
    s: SimpleNamespace, size: float, price: float, market: bool = False, post_only: bool = False, expiry_s: int = 3600,
) -> Optional[Dict[str, Any]]:
    check_guard(s, price)
    order_type = s.client.ORDER_TYPE_MARKET if market else s.client.ORDER_TYPE_LIMIT
    tif = (
        s.client.ORDER_TIME_IN_FORCE_IMMEDIATE_OR_CANCEL if market
        else s.client.ORDER_TIME_IN_FORCE_POST_ONLY if post_only
        else s.client.ORDER_TIME_IN_FORCE_GOOD_TILL_TIME
    )
    coi = next_client_order_index(s.kind)
    s.sent.add(coi)
    try:
        try:
            executed = await send_ws_tx(
                s, s.client.sign_create_order,
                market_index=s.market_id, client_order_index=coi,
                base_amount=size_units(s, size), price=price_units(s, price), is_ask=s.is_ask,
                order_type=order_type, time_in_force=tif, reduce_only=s.reduce_only,
                order_expiry=0 if market else int(time.time() * 1000) + expiry_s * 1000, **(await integrator_fees(s)),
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
        print(f"{'market' if market else 'limit'} size={size} price={price} -> {order['status']}, filled {order['filled_base']}")
        return order
    finally:
        s.sent.discard(coi)


async def modify_order(s: SimpleNamespace, order: Dict[str, Any], size: float, price: float) -> Optional[Dict[str, Any]]:
    check_guard(s, price)
    coi = order["coi"]
    s.in_flight.add(coi)
    credited = False
    try:
        try:
            await send_ws_tx(
                s, s.client.sign_modify_order,
                market_index=s.market_id, order_index=order["order_index"],
                base_amount=size_units(s, size), price=price_units(s, price), **(await integrator_fees(s)),
            )
        except OrderRejected as e:
            handle_rejection(s, e)
            return None
        applied = lambda o: not is_resting(o) or (price_units(s, o["price"]) == price_units(s, price) and size_units(s, o["size"]) == size_units(s, size))
        try:
            latest = await watch_order(s, coi, applied, ORDER_CONFIRMATION_TIMEOUT_S)
        except Exception as e:
            print(f"modify {coi} failed: {e!r}")
            return None
        if latest is not None:
            s.quota_rejections = 0
            credit(s, latest)
            credited = True
        return latest
    finally:
        s.in_flight.discard(coi)
        if not credited and coi in s.working and coi in s.ws_orders:
            credit(s, s.ws_orders[coi])


async def cancel_order(s: SimpleNamespace, order: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    coi = order["coi"]

    async def send_cancel() -> None:
        try:
            await send_ws_tx(s, s.client.sign_cancel_order, market_index=s.market_id, order_index=order["order_index"])
        except OrderRejected:
            pass

    async def resend() -> None:
        for delay in CANCEL_RESEND_DELAYS_S:
            await asyncio.sleep(delay)
            await send_cancel()

    s.in_flight.add(coi)
    credited = False
    resender = None
    try:
        await send_cancel()
        resender = asyncio.create_task(resend())
        latest = await watch_order(s, coi, lambda o: not is_resting(o), sum(CANCEL_RESEND_DELAYS_S) + ORDER_CONFIRMATION_TIMEOUT_S)
        if latest is not None:
            credit(s, latest)
            credited = True
        return latest
    except Exception as e:
        print(f"cancel {coi} failed: {e!r}")
        return None
    finally:
        if resender is not None:
            resender.cancel()
        s.in_flight.discard(coi)
        if not credited and coi in s.working and coi in s.ws_orders:
            credit(s, s.ws_orders[coi])
