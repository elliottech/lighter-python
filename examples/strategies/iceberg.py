"""
Iceberg order.

Standard accounts must approve Lighter as an integrator once before running this
script (see examples/integrator/approve.py or approve in the Lighter web app).

Works TOTAL_SIZE as small resting limit orders so only RESTING_CHUNK_SIZE is
visible at a time, spread over at most MAX_RESTING_ORDERS orders. Every
REPRICE_INTERVAL_S the resting orders whose price went stale are moved with
modify_order, then the resting total is topped back up to one chunk.

With POST_ONLY the chunks follow the best bid (buy) / best ask (sell), never
past LIMIT_PRICE. Without it they rest at LIMIT_PRICE, or fill as taker when
LIMIT_PRICE crosses the book. No chunk is priced further than 3% past the
index price. A remainder too small to rest is taken out with a market order.
Resting chunks are canceled when the script stops.
"""

import asyncio
from typing import Any, Dict, Optional

from examples.strategies.common import (
    PER_SLICE_SLIPPAGE_PCT,
    STRATEGY_ICEBERG,
    StrategyAbort,
    cap_at_bound,
    index_bound,
    min_slice_size,
    modify_order,
    resting_unfilled,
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
TOTAL_SIZE = 1.0
RESTING_CHUNK_SIZE = 0.2
LIMIT_PRICE = 2000.0
MAX_RESTING_ORDERS = 2
POST_ONLY = True
REPRICE_INTERVAL_S = 5.0
REDUCE_ONLY = False
# optional price trigger before starting, e.g. {"market_id": 0, "source": "index", "operator": "below", "threshold": 2000.0}
TRIGGER: Optional[Dict[str, Any]] = None


def target_price(s) -> Optional[float]:
    best = s.ask if IS_ASK else s.bid
    price = best if POST_ONLY else LIMIT_PRICE
    if price is None or not s.index:
        return None
    price = max(LIMIT_PRICE, price) if IS_ASK else min(LIMIT_PRICE, price)
    return round_price(s, cap_at_bound(s, price, index_bound(s, PER_SLICE_SLIPPAGE_PCT)))


def target_resting_size(s, price: float) -> float:
    """Size that tops the resting total back up to one chunk, capped by what is left to place."""
    resting = resting_unfilled(s)
    remaining = round_size(s, TOTAL_SIZE - s.filled_base - resting)
    top_up = round_size(s, RESTING_CHUNK_SIZE - resting)
    if remaining <= 0 or top_up <= 0:
        return 0.0

    size = min(top_up, remaining)
    left_after = round_size(s, remaining - size)
    # do not leave a remainder too small to place later
    if 0 < left_after < round_size(s, min_slice_size(s, price) * 1.2):
        return remaining
    return size


async def reprice_outdated_orders(s) -> None:
    for order in list(s.working.values()):
        price = target_price(s)
        if price is None:
            return
        past_target = order["price"] > price if IS_ASK else order["price"] < price
        past_index = cap_at_bound(s, order["price"], index_bound(s, PER_SLICE_SLIPPAGE_PCT)) != order["price"]
        if past_target or past_index:
            if await modify_order(s, order, order["size"], price) is None:
                return


async def submit_final_market_order(s, size: float) -> None:
    reference = s.bid if IS_ASK else s.ask
    # skipped while the book is past LIMIT_PRICE
    if not reference or not s.index or cap_at_bound(s, reference, LIMIT_PRICE) != reference:
        return
    bound = cap_at_bound(
        s,
        worst_price(PER_SLICE_SLIPPAGE_PCT, IS_ASK, reference),
        index_bound(s, PER_SLICE_SLIPPAGE_PCT),
    )
    await submit_order(s, size, round_price(s, cap_at_bound(s, bound, LIMIT_PRICE)), market=True)


async def place_next_chunk(s, price: float) -> None:
    size = target_resting_size(s, price)
    min_slice = min_slice_size(s, price)
    if 0 < size < min_slice and not s.working:
        await submit_final_market_order(s, size)
        return

    remaining = round_size(s, TOTAL_SIZE - s.filled_base - resting_unfilled(s))
    min_chunk = max(round_size(s, RESTING_CHUNK_SIZE / MAX_RESTING_ORDERS), min_slice)
    if len(s.working) >= MAX_RESTING_ORDERS or size <= 0:
        return
    # skip chunks below the minimum, but allow the last one if it can rest
    if size < min_chunk and (size != remaining or size < min_slice):
        return
    await submit_order(s, size, price, post_only=POST_ONLY)


async def main():
    s = await start(MARKET_ID, IS_ASK, STRATEGY_ICEBERG, REDUCE_ONLY, trigger=TRIGGER)
    try:
        while True:
            await reprice_outdated_orders(s)
            if s.filled_base >= TOTAL_SIZE:
                break
            price = target_price(s)
            if price is not None:
                await place_next_chunk(s, price)
            await sleep(s, REPRICE_INTERVAL_S, wake_on_fill=False)
    except StrategyAbort as e:
        print(f"stopped: {e}")
    finally:
        await stop(s)
        print(f"filled {s.filled_base}/{TOTAL_SIZE} for {s.filled_quote:.2f} quote")


if __name__ == "__main__":
    asyncio.run(main())
