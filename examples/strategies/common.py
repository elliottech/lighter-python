import json
import math
import struct
import time
import zlib
from typing import Any, Dict, Tuple

import lighter
from examples.utils import default_example_setup, ws_ping, ws_subscribe

LIGHTER_INTEGRATOR_FEE_TICKS = 100  # 1 bp (0.01%)
ORDER_EXPIRY_MS = 60 * 60 * 1000
RESTING_STATUSES = {"in-progress", "pending", "open"}

STRATEGY_TWAP = 1
STRATEGY_CHASE = 2
STRATEGY_ICEBERG = 3

_last_coi_ms = 0


def next_client_order_index(kind: int) -> int:
    global _last_coi_ms
    _last_coi_ms = max(int(time.time() * 1000), _last_coi_ms + 1)
    ts = _last_coi_ms & ((1 << 36) - 1)
    header = ((kind & 0x7) << 1) | 1
    checksum = zlib.crc32(struct.pack("<BQ", header, ts)) & 0xFF
    return (header << 44) | (checksum << 36) | ts


def setup() -> Tuple[lighter.SignerClient, lighter.ApiClient, Any]:
    result = default_example_setup()
    if result is None:
        raise RuntimeError("Missing API key config, run examples/system_setup.py first")
    return result


def new_state() -> Dict[str, Any]:
    return {"best_bid": None, "best_ask": None, "index_price": None, "orders": {}}


def to_units(value: float, decimals: int) -> int:
    return math.floor((value + 0.1 * (10 ** -decimals)) * (10 ** decimals))


def round_price(price: float, decimals: int, is_ask: bool) -> float:
    scale = 10 ** decimals
    return (math.ceil(price * scale) if is_ask else math.floor(price * scale)) / scale


def cap_at_index(price: float, index_price: float, max_distance_pct: float, is_ask: bool) -> float:
    # never sell below / buy above index price by more than max_distance_pct
    distance = max_distance_pct / 100.0
    if is_ask:
        return max(price, index_price * (1.0 - distance))
    return min(price, index_price * (1.0 + distance))


async def load_market(api_client: lighter.ApiClient, market_id: int) -> Tuple[int, int, float, bool]:
    """Returns (size_decimals, price_decimals, min_base_amount, is_spot)."""
    details = await lighter.OrderApi(api_client).order_book_details()
    for m in details.order_book_details or []:
        if int(m.market_id) == market_id:
            return int(m.size_decimals), int(m.price_decimals), float(m.min_base_amount), False
    for s in details.spot_order_book_details or []:
        if int(s.market_id) == market_id:
            return int(s.size_decimals), int(s.price_decimals), float(s.min_base_amount), True
    raise ValueError(f"Market {market_id} not found")


async def get_lighter_integrator_fees(
    client: lighter.SignerClient,
    api_client: lighter.ApiClient,
    is_spot: bool,
) -> Dict[str, int]:
    """Lighter as integrator: 1 bp for Standard accounts, nothing for Plus/Premium.

    Standard accounts must approve the fee collector once, see examples/integrator/approve.py.
    The result is passed to create_order / modify_order as **fees.
    """
    no_fees = {"integrator_account_index": 0, "integrator_taker_fee": 0, "integrator_maker_fee": 0}
    cfg = await lighter.InfoApi(api_client).system_config()
    if cfg.fee_collector_account_index <= 0:
        return no_fees

    auth, err = client.create_auth_token_with_expiry()
    if err is not None:
        raise RuntimeError(f"Auth token error: {err}")
    limits = await lighter.AccountApi(api_client).account_limits(
        account_index=client.account_index,
        authorization=auth,
    )
    if (limits.user_tier or "standard").lower() != "standard":
        return no_fees

    max_taker = cfg.max_integrator_spot_taker_fee if is_spot else cfg.max_integrator_perps_taker_fee
    max_maker = cfg.max_integrator_spot_maker_fee if is_spot else cfg.max_integrator_perps_maker_fee
    return {
        "integrator_account_index": cfg.fee_collector_account_index,
        "integrator_taker_fee": min(LIGHTER_INTEGRATOR_FEE_TICKS, max_taker),
        "integrator_maker_fee": min(LIGHTER_INTEGRATOR_FEE_TICKS, max_maker),
    }


async def stream(ws: Any, client: lighter.SignerClient, market_id: int, is_spot: bool, state: Dict[str, Any]) -> None:
    """Keeps state up to date: best_bid, best_ask, index_price and orders (by client_order_index)."""
    auth, err = client.create_auth_token_with_expiry()
    if err is not None:
        raise RuntimeError(f"Auth token error: {err}")

    stats_channel = "spot_market_stats" if is_spot else "market_stats"
    await ws.send(json.dumps({"type": "subscribe", "channel": stats_channel, "market_ids": [market_id], "partial": True}))
    await ws_subscribe(ws, f"order_book/{market_id}")
    await ws_subscribe(ws, f"account_all_orders/{client.account_index}", auth=auth)

    book: Dict[str, Dict[float, float]] = {"bids": {}, "asks": {}}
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
            state["best_bid"] = max(book["bids"]) if book["bids"] else None
            state["best_ask"] = min(book["asks"]) if book["asks"] else None
        elif "market_stats" in msg_type:
            stats = msg.get("market_stats") or {}
            stats = stats if "market_id" in stats else stats.get(str(market_id), {})
            index_price = stats.get("index_price") or stats.get("mark_price")
            if index_price:
                state["index_price"] = float(index_price)
        elif msg_type in ("subscribed/account_all_orders", "update/account_all_orders"):
            for orders in (msg.get("orders") or {}).values():
                for order in orders:
                    state["orders"][int(order["client_order_index"])] = order
