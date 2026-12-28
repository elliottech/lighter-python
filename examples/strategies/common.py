"""Shared helpers for the strategy examples: market data, integrator fees, and order lifecycle."""

import asyncio
import json
import math
import os
import re
import struct
import time
import zlib
from types import SimpleNamespace
from typing import Any, Callable, Dict, Optional

import lighter
from examples.utils import default_example_setup, ws_ping, ws_subscribe

LIGHTER_INTEGRATOR_FEE_TICKS = 100  # 1 bp (0.01%)
PER_SLICE_SLIPPAGE_PCT = 3.0
MIN_QUOTE_BUFFER = 1.05
ORDER_CONFIRMATION_TIMEOUT_S = 10

RESTING_STATUSES = {"in-progress", "pending", "open"}
NON_RETRYABLE_ERROR_CODES = {21732, 21738, 21739}  # reduce-only exhausted / invalid direction / insufficient margin

STRATEGY_TWAP = 1
STRATEGY_CHASE = 2
STRATEGY_ICEBERG = 3

_last_coi_ms = 0


class StrategyAbort(Exception):
    pass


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


async def ensure_integrator_approved(s: SimpleNamespace, cfg: Any, eth_private_key: str = "") -> None:
    account_api = lighter.AccountApi(s.api_client)
    now_ms = int(time.time() * 1000)

    async def is_approved() -> bool:
        resp = await account_api.account(by="index", value=str(s.client.account_index))
        acc = resp.accounts[0] if resp.accounts else None
        for a in (acc.approved_integrators if acc else None) or []:
            max_t = a.max_spot_taker_fee if s.is_spot else a.max_perps_taker_fee
            max_m = a.max_spot_maker_fee if s.is_spot else a.max_perps_maker_fee
            if (
                a.account_index == cfg.fee_collector_account_index
                and a.approval_expiry > now_ms + 24 * 3600 * 1000
                and max_t >= s.fees["integrator_taker_fee"]
                and max_m >= s.fees["integrator_maker_fee"]
            ):
                return True
        return False

    if await is_approved():
        return
    key = eth_private_key or os.environ.get("ETH_PRIVATE_KEY", "")
    if not key:
        raise RuntimeError(
            "Lighter integrator is not approved for this account. "
            "Set ETH_PRIVATE_KEY (in the script or env) or run examples/integrator/approve.py once."
        )
    _, _, err = await s.client.approve_integrator(
        eth_private_key=key,
        integrator_account_index=cfg.fee_collector_account_index,
        max_perps_taker_fee=cfg.max_integrator_perps_taker_fee,
        max_perps_maker_fee=cfg.max_integrator_perps_maker_fee,
        max_spot_taker_fee=cfg.max_integrator_spot_taker_fee,
        max_spot_maker_fee=cfg.max_integrator_spot_maker_fee,
        approval_expiry=now_ms + 365 * 24 * 3600 * 1000,
    )
    if err is not None:
        raise RuntimeError(f"approve_integrator failed: {err}")
    for _ in range(20):
        await asyncio.sleep(0.5)
        if await is_approved():
            print(f"approved Lighter integrator ({cfg.fee_collector_account_index})")
            return
    raise RuntimeError("approve_integrator sent but not confirmed within 10s")


async def start(
    market_id: int, is_ask: bool, kind: int, reduce_only: bool = False, eth_private_key: str = ""
) -> SimpleNamespace:
    result = default_example_setup()
    if result is None:
        raise RuntimeError("Missing API key config, run examples/system_setup.py first")
    client, api_client, ws_connect = result

    s = SimpleNamespace(
        client=client, api_client=api_client, market_id=market_id, is_ask=is_ask, kind=kind,
        reduce_only=reduce_only, bid=None, ask=None, index=None, mark=None,
        working={}, sent=set(), in_flight=set(), ws_orders={},
        filled_base=0.0, filled_quote=0.0, abort_reason=None, wake=asyncio.Event(),
    )

    details = await lighter.OrderApi(api_client).order_book_details()
    markets = [(m, False) for m in details.order_book_details or []] + [(m, True) for m in details.spot_order_book_details or []]
    for m, is_spot in markets:
        if int(m.market_id) == market_id:
            s.size_decimals, s.price_decimals = int(m.size_decimals), int(m.price_decimals)
            s.min_base, s.min_quote, s.is_spot = float(m.min_base_amount), float(m.min_quote_amount), is_spot
            break
    else:
        raise ValueError(f"Market {market_id} not found")

    # Lighter as integrator: 1 bp for Standard accounts, 0 for Plus/Premium (approve once via examples/integrator/approve.py)
    cfg = await lighter.InfoApi(api_client).system_config()
    limits = await lighter.AccountApi(api_client).account_limits(account_index=client.account_index, authorization=auth_token(s))
    s.fees = {"integrator_account_index": 0, "integrator_taker_fee": 0, "integrator_maker_fee": 0}
    if cfg.fee_collector_account_index > 0 and limits.user_tier == "standard":
        max_taker = cfg.max_integrator_spot_taker_fee if s.is_spot else cfg.max_integrator_perps_taker_fee
        max_maker = cfg.max_integrator_spot_maker_fee if s.is_spot else cfg.max_integrator_perps_maker_fee
        s.fees = {
            "integrator_account_index": cfg.fee_collector_account_index,
            "integrator_taker_fee": min(LIGHTER_INTEGRATOR_FEE_TICKS, max_taker),
            "integrator_maker_fee": min(LIGHTER_INTEGRATOR_FEE_TICKS, max_maker),
        }
        await ensure_integrator_approved(s, cfg, eth_private_key)

    s.reader = asyncio.create_task(stream(s, ws_connect))
    return s


async def stop(s: SimpleNamespace) -> None:
    try:
        await asyncio.gather(*[cancel_order(s, o) for o in list(s.working.values())])
    finally:
        s.reader.cancel()
        await s.client.close()
        await s.api_client.close()


def round_size(s: SimpleNamespace, size: float) -> float:
    return round(size, s.size_decimals)


def round_price(s: SimpleNamespace, price: float) -> float:
    scale = 10 ** s.price_decimals
    return (math.ceil(price * scale - 1e-9) if s.is_ask else math.floor(price * scale + 1e-9)) / scale


def price_units(s: SimpleNamespace, price: float) -> int:
    return max(1, round(price * 10 ** s.price_decimals))


def size_units(s: SimpleNamespace, size: float) -> int:
    return round(size * 10 ** s.size_decimals)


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


async def stream(s: SimpleNamespace, ws_connect: Any) -> None:
    stats_channel = "spot_market_stats" if s.is_spot else "market_stats"
    async for ws in ws_connect:
        book: Dict[str, Dict[float, float]] = {"bids": {}, "asks": {}}
        try:
            await ws.send(json.dumps({"type": "subscribe", "channel": stats_channel, "market_ids": [s.market_id], "partial": True}))
            await ws_subscribe(ws, f"order_book/{s.market_id}")
            await ws_subscribe(ws, f"account_all_orders/{s.client.account_index}", auth=auth_token(s, 8 * 3600))
            async for raw in ws:
                msg = json.loads(raw)
                t = msg.get("type", "")
                if t == "ping":
                    await ws_ping(ws)
                elif t in ("subscribed/order_book", "update/order_book"):
                    for side in ("bids", "asks"):
                        if t == "subscribed/order_book":
                            book[side].clear()
                        for lvl in msg["order_book"].get(side) or []:
                            p, sz = float(lvl["price"]), float(lvl["size"])
                            if sz > 0:
                                book[side][p] = sz
                            else:
                                book[side].pop(p, None)
                    s.bid = max(book["bids"]) if book["bids"] else None
                    s.ask = min(book["asks"]) if book["asks"] else None
                elif "market_stats" in t:
                    st = msg.get("market_stats") or msg.get("spot_market_stats") or {}
                    st = st if "market_id" in st else st.get(str(s.market_id), {})
                    if st.get("index_price"):
                        s.index = float(st["index_price"])
                    if st.get("mark_price"):
                        s.mark = float(st["mark_price"])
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
            s.bid = s.ask = s.index = s.mark = None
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


def check_rejection(err: str) -> None:
    print(f"order rejected: {err}")
    match = re.search(r"code\W{1,3}(\d+)", err)
    if match and int(match.group(1)) in NON_RETRYABLE_ERROR_CODES:
        raise StrategyAbort(err)


async def fetch_order(s: SimpleNamespace, coi: int) -> Optional[Dict[str, Any]]:
    resp = await lighter.OrderApi(s.api_client).account_orders(
        authorization=auth_token(s), client_order_indexes=str(coi), account_index=s.client.account_index,
    )
    return snapshot(resp.orders[0]) if resp.orders else None


async def watch_order(s: SimpleNamespace, coi: int, predicate: Callable[[Dict[str, Any]], bool]) -> Optional[Dict[str, Any]]:
    deadline = time.time() + ORDER_CONFIRMATION_TIMEOUT_S
    while time.time() < deadline:
        order = s.ws_orders.get(coi)
        if order and predicate(order):
            return order
        await asyncio.sleep(0.05)
    order = await fetch_order(s, coi)
    return order if order and predicate(order) else None


async def submit_order(
    s: SimpleNamespace, size: float, price: float, market: bool = False, post_only: bool = False, expiry_s: int = 3600,
) -> Optional[Dict[str, Any]]:
    if s.abort_reason:
        raise StrategyAbort(s.abort_reason)
    order_type = s.client.ORDER_TYPE_MARKET if market else s.client.ORDER_TYPE_LIMIT
    tif = (
        s.client.ORDER_TIME_IN_FORCE_IMMEDIATE_OR_CANCEL if market
        else s.client.ORDER_TIME_IN_FORCE_POST_ONLY if post_only
        else s.client.ORDER_TIME_IN_FORCE_GOOD_TILL_TIME
    )
    coi = next_client_order_index(s.kind)
    s.sent.add(coi)
    try:
        _, _, err = await s.client.create_order(
            market_index=s.market_id, client_order_index=coi,
            base_amount=size_units(s, size), price=price_units(s, price), is_ask=s.is_ask,
            order_type=order_type, time_in_force=tif, reduce_only=s.reduce_only,
            order_expiry=0 if market else int(time.time() * 1000) + expiry_s * 1000, **s.fees,
        )
        if err is not None:
            check_rejection(str(err))
            return None
        order = await watch_order(s, coi, lambda o: not market or not is_resting(o))
        if order is None:
            raise StrategyAbort(f"Order {coi} was not confirmed within {ORDER_CONFIRMATION_TIMEOUT_S}s")
        credit(s, order)
        print(f"{'market' if market else 'limit'} size={size} price={price} -> {order['status']}, filled {order['filled_base']}")
        return order
    except lighter.exceptions.ApiException as e:
        check_rejection(str(e).strip().split("\n")[-1])
        return None
    finally:
        s.sent.discard(coi)


async def modify_order(s: SimpleNamespace, order: Dict[str, Any], size: float, price: float) -> Optional[Dict[str, Any]]:
    if s.abort_reason:
        raise StrategyAbort(s.abort_reason)
    coi = order["coi"]
    s.in_flight.add(coi)
    try:
        _, _, err = await s.client.modify_order(
            market_index=s.market_id, order_index=order["order_index"],
            base_amount=size_units(s, size), price=price_units(s, price), **s.fees,
        )
        if err is not None:
            check_rejection(str(err))
            return None
        applied = lambda o: not is_resting(o) or (price_units(s, o["price"]) == price_units(s, price) and size_units(s, o["size"]) == size_units(s, size))
        latest = await watch_order(s, coi, applied)
        if latest is not None:
            credit(s, latest)
        return latest
    except lighter.exceptions.ApiException as e:
        check_rejection(str(e).strip().split("\n")[-1])
        return None
    finally:
        s.in_flight.discard(coi)


async def cancel_order(s: SimpleNamespace, order: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    coi = order["coi"]
    s.in_flight.add(coi)
    try:
        for _ in range(3):
            await s.client.cancel_order(market_index=s.market_id, order_index=order["order_index"])
            latest = await watch_order(s, coi, lambda o: not is_resting(o))
            if latest is not None:
                credit(s, latest)
                return latest
        s.working.pop(coi, None)
        return None
    except Exception as e:
        print(f"cancel {coi} failed: {e!r}")
        return None
    finally:
        s.in_flight.discard(coi)
