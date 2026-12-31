"""Shared planning helpers: deterministic PRNG, min slice size, and index-price bounds.

1:1 Python port of `engine/planner.ts` and pricing constants from `presets.ts`.
"""

from __future__ import annotations

import math
from typing import Callable, Optional

from .errors import OrderPriceGuardError
from .types import IsAsk, MarketDataSource, MarketMeta

PER_SLICE_SLIPPAGE_PCT = 3.0
ORDER_PRICE_GUARD_PCT = 10.0
MIN_QUOTE_BUFFER = 1.05


def _imul(a: int, b: int) -> int:
    res = (a & 0xFFFFFFFF) * (b & 0xFFFFFFFF) & 0xFFFFFFFF
    return res - 0x100000000 if res & 0x80000000 else res


def create_rng(seed: int) -> Callable[[], float]:
    """Deterministic, seedable PRNG (mulberry32), bit-identical to TS."""
    state = seed & 0xFFFFFFFF

    def _next() -> float:
        nonlocal state
        state = (state + 0x6D2B79F5) & 0xFFFFFFFF
        t = _imul(state ^ (state >> 15), 1 | state)
        t = (t + _imul(t ^ ((t & 0xFFFFFFFF) >> 7), 61 | (t & 0xFFFFFFFF))) ^ t
        return (((t ^ ((t & 0xFFFFFFFF) >> 14)) & 0xFFFFFFFF) / 4294967296.0)

    return _next


def get_min_slice_size(
    market: MarketMeta,
    reference_price: Optional[float] = None,
) -> float:
    min_size = float(market.min_base_amount)
    if reference_price and math.isfinite(reference_price) and reference_price > 0:
        min_size = max(
            min_size,
            (float(market.min_quote_amount) * MIN_QUOTE_BUFFER) / reference_price,
        )
    return max(10.0 ** -market.size_decimals, min_size)


def get_index_bound_price(index_price: float, percent: float, is_ask: IsAsk) -> float:
    distance = percent / 100.0
    return index_price * (1.0 - distance) if is_ask == 1 else index_price * (1.0 + distance)


def cap_at_bound(price: float, bound: float, is_ask: IsAsk) -> float:
    return max(price, bound) if is_ask == 1 else min(price, bound)


def assert_order_price_near_index(
    market_data: MarketDataSource,
    market_id: int,
    price_units: int,
    is_ask: IsAsk,
) -> None:
    market = market_data.get_market(market_id)
    index_price = market_data.get_index_price(market_id)
    reference_price = index_price or market_data.get_mark_price(market_id)

    if market is None or not reference_price or not math.isfinite(reference_price) or reference_price <= 0:
        raise OrderPriceGuardError("No index price to check the order price against")

    order_price = price_units / (10 ** market.price_decimals)
    if not math.isfinite(order_price) or order_price <= 0:
        raise OrderPriceGuardError(f"Invalid order price {order_price}")

    bound = get_index_bound_price(reference_price, ORDER_PRICE_GUARD_PCT, is_ask)
    if cap_at_bound(order_price, bound, is_ask) != order_price:
        direction = "below" if is_ask == 1 else "above"
        ref_label = "index" if index_price else "mark"
        raise OrderPriceGuardError(
            f"Order price {order_price} is more than {ORDER_PRICE_GUARD_PCT}% "
            f"{direction} the {ref_label} price {reference_price}"
        )
