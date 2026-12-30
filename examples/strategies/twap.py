"""
Advanced TWAP.

Standard accounts must approve Lighter as an integrator once before running this
script (see examples/integrator/approve.py or approve in the Lighter web app).

Splits TOTAL_SIZE into SLICE_COUNT slices over SLICE_COUNT * BASE_INTERVAL_S.
Slice sizes and intervals are randomized so the flow is harder to detect, but
the sizes still add up to TOTAL_SIZE and the intervals to the full duration.

Each slice is priced from:
  - "passive":    best bid (buy) / best ask (sell)
  - "neutral":    mid price
  - "aggressive": best ask (buy) / best bid (sell)
A slice rests as one limit order that grows with each slice, up to a share of
TOTAL_SIZE (SCHEDULE_TOLERANCE). What falls behind the schedule beyond that is
sent as a market order, at most MAX_SLIPPAGE_PCT through the book. At the end
the resting order is canceled and the remainder is sent as a market order.

No order is priced past MIN_PRICE / MAX_PRICE or further than MAX_SLIPPAGE_PCT
past the index price. Size that could not be executed is counted as failed and
is not retried.
"""

import asyncio
import random
import time
from typing import Any, Dict, List, Optional, Tuple

from examples.strategies.common import (
    STRATEGY_TWAP,
    StrategyAbort,
    cancel_order,
    cap_at_bound,
    index_bound,
    is_resting,
    min_slice_size,
    modify_order,
    resting_unfilled,
    round_size,
    sleep,
    start,
    stop,
    submit_order,
)

MARKET_ID = 0
IS_ASK = False  # False = buy, True = sell
TOTAL_SIZE = 0.5
SLICE_COUNT = 5
BASE_INTERVAL_S = 15.0
INTERVAL_JITTER = 0.4  # +/- 40%
SIZE_JITTER = 0.3  # +/- 30%
EXECUTION_STYLE = "aggressive"  # "passive" | "neutral" | "aggressive"
MAX_SLIPPAGE_PCT = 3.0
MAX_INDEX_DISTANCE_PCT: Optional[float] = None  # extra cap on the distance past the index price
MIN_PRICE: Optional[float] = None  # never sell below
MAX_PRICE: Optional[float] = None  # never buy above
REDUCE_ONLY = False
NON_BLOCKING = False  # dispatch slices concurrently without waiting for the previous slice (no final sweep)
# optional price trigger before starting, e.g. {"market_id": 0, "source": "index", "operator": "below", "threshold": 2000.0}
TRIGGER: Optional[Dict[str, Any]] = None

# share of TOTAL_SIZE that may rest unfilled before the rest is sent as market orders
SCHEDULE_TOLERANCE = 0.0 if NON_BLOCKING else {"passive": 0.1, "neutral": 0.05, "aggressive": 0.01}[EXECUTION_STYLE]
STALE_SLICE_WINDOW_S = max(5 * 60, BASE_INTERVAL_S)  # slices later than this are skipped
FINAL_SWEEP_RETRY_S = 10
LIMIT_ORDER_EXPIRY_S = 28 * 24 * 60 * 60 - 1


def balanced_jitter(rng: random.Random, count: int) -> List[float]:
    """Random values in [-1, 1] that sum to exactly 0."""
    draws = [rng.random() * 2 - 1 for _ in range(count)]
    excess = sum(draws)
    if excess == 0:
        return draws
    slack = [z + 1 if excess > 0 else 1 - z for z in draws]
    return [z - excess * room / sum(slack) for z, room in zip(draws, slack)]


def build_schedule(s, start_at: float) -> None:
    """Slice i executes s.slot_sizes[i] at s.slot_ats[i]."""
    rng = random.Random(int(start_at))
    size_jitters = balanced_jitter(rng, SLICE_COUNT)
    interval_jitters = balanced_jitter(rng, SLICE_COUNT)
    s.slot_ats, s.slot_sizes = [], []
    elapsed = size_total = size_placed = 0.0
    for i in range(SLICE_COUNT):
        s.slot_ats.append(start_at + elapsed)
        elapsed += BASE_INTERVAL_S * (1 + interval_jitters[i] * INTERVAL_JITTER)
        size_total += TOTAL_SIZE / SLICE_COUNT * (1 + size_jitters[i] * SIZE_JITTER)
        s.slot_sizes.append(round_size(s, round_size(s, size_total) - size_placed))
        size_placed = round_size(s, size_total)


def consume_due_slots(s, now: float) -> Tuple[float, float]:
    """Takes every slice that is due. Returns (size to execute, size that is too late)."""
    planned = stale = 0.0
    while s.consumed < SLICE_COUNT and s.slot_ats[s.consumed] <= now:
        if s.slot_ats[s.consumed] < now - STALE_SLICE_WINDOW_S:
            stale = round_size(s, stale + s.slot_sizes[s.consumed])
        else:
            planned = round_size(s, planned + s.slot_sizes[s.consumed])
        s.consumed += 1
    return planned, stale


def remaining(s) -> float:
    return round_size(s, TOTAL_SIZE - s.filled_base - s.failed_base)


def mark_failed(s, size: float) -> None:
    if size > 0:
        s.failed_base = round_size(s, s.failed_base + size)
        print(f"failed to execute {size}, {s.failed_base} failed in total")


def apply_protections(s, price: float) -> Optional[float]:
    if not s.index:
        return None
    price = max(price, MIN_PRICE or 0.0) if IS_ASK else min(price, MAX_PRICE or float("inf"))
    price = cap_at_bound(s, price, index_bound(s, MAX_SLIPPAGE_PCT))
    if MAX_INDEX_DISTANCE_PCT is not None:
        price = cap_at_bound(s, price, index_bound(s, MAX_INDEX_DISTANCE_PCT))
    return price


def slice_price(s) -> Optional[float]:
    if EXECUTION_STYLE == "neutral":
        reference = (s.bid + s.ask) / 2 if s.bid and s.ask else None
    elif (EXECUTION_STYLE == "passive") == IS_ASK:
        reference = s.ask
    else:
        reference = s.bid
    return apply_protections(s, reference) if reference else None


def limit_price(s, price: float) -> float:
    """Aggressive limit orders rest one tick inside the price they would cross at."""
    if EXECUTION_STYLE != "aggressive":
        return price
    tick = 10 ** -s.price_decimals
    return round(price + tick if IS_ASK else price - tick, s.price_decimals)


async def submit_market_order(s, size: float, reference: float) -> None:
    bound = apply_protections(s, reference * (1 - MAX_SLIPPAGE_PCT / 100 if IS_ASK else 1 + MAX_SLIPPAGE_PCT / 100))
    if bound is None:
        mark_failed(s, size)
        return
    order = await submit_order(s, size, bound, market=True)
    mark_failed(s, round_size(s, size - order["filled_base"]) if order else size)


async def submit_limit_slice(s, size: float, price: float) -> None:
    if size < min_slice_size(s, price):
        await submit_market_order(s, size, price)
    elif await submit_order(s, size, limit_price(s, price), expiry_s=LIMIT_ORDER_EXPIRY_S) is None:
        mark_failed(s, size)


async def post_fresh_slice(s, size: float, price: float, max_resting: float) -> None:
    if size <= 0:
        return
    limit_part = min(size, max_resting)
    market_part = round_size(s, size - limit_part)
    if limit_part < min_slice_size(s, price):
        await submit_market_order(s, size, price)
        return
    await submit_limit_slice(s, limit_part, price)
    if market_part > 0:
        await submit_market_order(s, market_part, price)


async def retire_working_order(s) -> None:
    order = next(iter(s.working.values()), None)
    if order is not None:
        await cancel_order(s, order)


async def modify_working_order(s, resting_delta: float, price: float) -> Tuple[str, float]:
    """Resizes and reprices the resting order. Returns (resting | terminal | failed, size it grew by)."""
    order = next(iter(s.working.values()), None)
    if order is None:
        return "terminal", 0.0

    target = round_size(s, order["size"] + resting_delta)
    if target < min_slice_size(s, price):
        await retire_working_order(s)
        return ("failed" if s.working else "terminal"), 0.0

    latest = await modify_order(s, order, target, limit_price(s, price))
    if latest is None:
        return "failed", 0.0
    growth = max(0.0, round_size(s, latest["size"] - order["size"]))
    return ("resting" if is_resting(latest) else "terminal"), growth


async def execute_slice(s, size: float, price: float, max_resting: float) -> None:
    if not s.working:
        await post_fresh_slice(s, size, price, max_resting)
        return

    unfilled = resting_unfilled(s)
    if round_size(s, unfilled + size) <= remaining(s):
        # grow the resting order up to max_resting, send what does not fit as a market order
        resting_delta = min(size, max_resting - unfilled)
        market_part = size - resting_delta
    else:
        resting_delta = remaining(s) - size - unfilled
        market_part = size
    resting_delta, market_part = round_size(s, resting_delta), round_size(s, market_part)

    outcome, growth = await modify_working_order(s, resting_delta, price)
    if outcome == "terminal":
        fresh = round_size(s, min(max(0.0, resting_delta - growth) + market_part, remaining(s)))
        await post_fresh_slice(s, fresh, price, max_resting)
    elif outcome == "resting" and market_part > 0:
        # never let the resting order plus the market order exceed what is left
        safe_part = round_size(s, min(market_part, remaining(s) - resting_unfilled(s)))
        if safe_part > 0:
            await submit_market_order(s, safe_part, price)


async def regular_boundary(s, planned: float) -> None:
    price = slice_price(s)
    if price is None:
        mark_failed(s, planned)
        return
    # a slice too small to place takes the next ones with it (blocking mode only)
    while not NON_BLOCKING and not s.working and planned < min_slice_size(s, price) and s.consumed < SLICE_COUNT:
        planned = round_size(s, planned + s.slot_sizes[s.consumed])
        s.consumed += 1
    max_resting = 0.0 if NON_BLOCKING else round_size(s, SCHEDULE_TOLERANCE * TOTAL_SIZE)
    await execute_slice(s, planned, price, max_resting)


async def final_boundary(s, is_stale: bool) -> None:
    price = slice_price(s)
    if price is None or is_stale:
        await retire_working_order(s)
        if not s.working:
            mark_failed(s, remaining(s))
        return
    await execute_slice(s, remaining(s), price, 0.0)


async def main():
    s = await start(MARKET_ID, IS_ASK, STRATEGY_TWAP, REDUCE_ONLY, trigger=TRIGGER)
    s.failed_base = 0.0
    s.consumed = 0
    await asyncio.sleep(2)  # let the first prices arrive
    start_at = time.time()
    end_at = start_at + SLICE_COUNT * BASE_INTERVAL_S
    build_schedule(s, start_at)
    final_boundary_ran = False
    in_flight: List[asyncio.Task[Any]] = []
    try:
        while True:
            now = time.time()
            planned, stale = consume_due_slots(s, now)
            mark_failed(s, stale)
            if now >= end_at and not NON_BLOCKING:
                final_boundary_ran = True
                await final_boundary(s, end_at < now - STALE_SLICE_WINDOW_S)
            elif planned > 0:
                if NON_BLOCKING:
                    in_flight.append(asyncio.create_task(regular_boundary(s, planned)))
                else:
                    await regular_boundary(s, planned)

            schedule_done = s.consumed >= SLICE_COUNT if NON_BLOCKING else final_boundary_ran
            if not s.working and (remaining(s) == 0 or schedule_done):
                if in_flight:
                    await asyncio.gather(*in_flight)
                if NON_BLOCKING:
                    mark_failed(s, remaining(s))
                break
            if final_boundary_ran:
                next_at = time.time() + FINAL_SWEEP_RETRY_S
            else:
                next_at = s.slot_ats[s.consumed] if s.consumed < SLICE_COUNT else end_at
            await sleep(s, next_at - time.time())
    except StrategyAbort as e:
        print(f"stopped: {e}")
    finally:
        for task in in_flight:
            task.cancel()
        await stop(s)
        print(f"filled {s.filled_base}/{TOTAL_SIZE} for {s.filled_quote:.2f} quote, failed {s.failed_base}")


if __name__ == "__main__":
    asyncio.run(main())
