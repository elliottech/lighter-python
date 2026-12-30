"""
Chase limit order.

Standard accounts must approve Lighter as an integrator once before running this
script (see examples/integrator/approve.py or approve in the Lighter web app).

Keeps one post-only limit order at the best bid (buy) or best ask (sell) and
moves it with modify_order every REPRICE_INTERVAL_S as the book moves, until
TOTAL_SIZE is filled. Only RESTING_CHUNK_SIZE rests at a time. A remainder too
small to rest is taken out with a market order. The resting order is canceled
when the script stops.
"""

import asyncio
from typing import Any, Dict, Optional

from examples.strategies.common import (
    PER_SLICE_SLIPPAGE_PCT,
    STRATEGY_CHASE,
    StrategyAbort,
    cap_at_bound,
    index_bound,
    is_resting,
    min_slice_size,
    modify_order,
    round_price,
    round_size,
    sleep,
    start,
    stop,
    submit_order,
    worst_price,
)

MARKET_ID = 0
IS_ASK = False  # False = buy, True = sell
TOTAL_SIZE = 0.2
RESTING_CHUNK_SIZE = 0.1
MAX_DISTANCE_PCT = 0.0  # rest this far behind the best bid/ask, 0 = at the top of the book
MAX_INDEX_DISTANCE_PCT: Optional[float] = None  # extra cap on the distance past the index price
REPRICE_INTERVAL_S = 5.0
REDUCE_ONLY = False
# optional price trigger before starting, e.g. {"market_id": 0, "source": "index", "operator": "below", "threshold": 2000.0}
TRIGGER: Optional[Dict[str, Any]] = None


def bounded_price(s, reference: Optional[float], percent: float, is_short: bool) -> Optional[float]:
    """The reference price moved by percent, never further past the index than allowed."""
    if reference is None or not s.index:
        return None
    price = cap_at_bound(s, worst_price(percent, is_short, reference), index_bound(s, PER_SLICE_SLIPPAGE_PCT))
    if MAX_INDEX_DISTANCE_PCT is not None:
        price = cap_at_bound(s, price, index_bound(s, MAX_INDEX_DISTANCE_PCT))
    return round_price(s, price)


def chase_price(s) -> Optional[float]:
    return bounded_price(s, s.ask if IS_ASK else s.bid, MAX_DISTANCE_PCT, not IS_ASK)


async def submit_remaining(s) -> bool:
    """Places the next resting chunk. Returns True when the strategy is done."""
    price = chase_price(s)
    if price is None:
        return False

    remaining = round_size(s, TOTAL_SIZE - s.filled_base)
    if remaining < min_slice_size(s, price):
        # too small to rest: take it with a market order
        bound = bounded_price(s, s.bid if IS_ASK else s.ask, PER_SLICE_SLIPPAGE_PCT, IS_ASK)
        if bound is not None:
            await submit_order(s, remaining, bound, market=True)
        return True

    size = min(max(round_size(s, RESTING_CHUNK_SIZE), min_slice_size(s, price)), remaining)
    await submit_order(s, size, price, post_only=True)
    return False


async def main():
    s = await start(MARKET_ID, IS_ASK, STRATEGY_CHASE, REDUCE_ONLY, trigger=TRIGGER)
    try:
        while s.filled_base < TOTAL_SIZE:
            order = next(iter(s.working.values()), None)
            if order is None:
                if await submit_remaining(s):
                    break
            else:
                price = chase_price(s)
                if price is not None and price != order["price"]:
                    latest = await modify_order(s, order, order["size"], price)
                    if latest and not is_resting(latest) and s.filled_base < TOTAL_SIZE:
                        if await submit_remaining(s):
                            break
            await sleep(s, REPRICE_INTERVAL_S)
    except StrategyAbort as e:
        print(f"stopped: {e}")
    finally:
        await stop(s)
        print(f"filled {s.filled_base}/{TOTAL_SIZE} for {s.filled_quote:.2f} quote")


if __name__ == "__main__":
    asyncio.run(main())
