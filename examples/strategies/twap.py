"""
Advanced TWAP.

Standard accounts must approve Lighter as an integrator once before running this
script (see examples/integrator/approve.py or approve in the Lighter web app).

Splits total_size into slice_count slices over slice_count * base_interval_s.
Slice sizes and intervals are randomized so the flow is harder to detect, but
the sizes still add up to total_size and the intervals to the full duration.

Each slice is priced from:
  - "passive":    best bid (buy) / best ask (sell)
  - "neutral":    mid price
  - "aggressive": best ask (buy) / best bid (sell)
A slice rests as one limit order that grows with each slice, up to a share of
total_size (schedule_tolerance). What falls behind the schedule beyond that is
sent as a market order, at most max_slippage_pct through the book. At the end
the resting order is canceled and the remainder is sent as a market order.
"""

import asyncio
import random
import time
from typing import Any, Dict, List, Optional, Tuple

import lighter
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

DEFAULT_SCHEDULE_TOLERANCE = {"passive": 0.1, "neutral": 0.05, "aggressive": 0.01}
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


async def run_twap(
    market_id: int,
    is_ask: bool,
    total_size: float,
    slice_count: int,
    base_interval_s: float = 15.0,
    interval_jitter: float = 0.4,
    size_jitter: float = 0.3,
    execution_style: str = "aggressive",
    max_slippage_pct: float = 3.0,
    max_index_distance_pct: Optional[float] = None,
    min_price: Optional[float] = None,
    max_price: Optional[float] = None,
    reduce_only: bool = False,
    non_blocking: bool = False,
    trigger: Optional[Dict[str, Any]] = None,
    client: Optional[lighter.SignerClient] = None,
    api_client: Optional[lighter.ApiClient] = None,
    ws_url: Optional[str] = None,
    integrator: Optional[Dict[str, int]] = None,
) -> Dict[str, float]:
    s = await start(
        market_id, is_ask, STRATEGY_TWAP, reduce_only,
        trigger=trigger, client=client, api_client=api_client, ws_url=ws_url, integrator=integrator,
    )
    schedule_tolerance = 0.0 if non_blocking else DEFAULT_SCHEDULE_TOLERANCE[execution_style]
    stale_slice_window_s = max(5 * 60, base_interval_s)
    s.failed_base = 0.0
    s.consumed = 0

    def build_schedule(start_at: float) -> None:
        rng = random.Random(int(start_at))
        size_jitters = balanced_jitter(rng, slice_count)
        interval_jitters = balanced_jitter(rng, slice_count)
        s.slot_ats, s.slot_sizes = [], []
        elapsed = size_total = size_placed = 0.0
        for i in range(slice_count):
            s.slot_ats.append(start_at + elapsed)
            elapsed += base_interval_s * (1 + interval_jitters[i] * interval_jitter)
            size_total += total_size / slice_count * (1 + size_jitters[i] * size_jitter)
            s.slot_sizes.append(round_size(s, round_size(s, size_total) - size_placed))
            size_placed = round_size(s, size_total)

    def consume_due_slots(now: float) -> Tuple[float, float]:
        planned = stale = 0.0
        while s.consumed < slice_count and s.slot_ats[s.consumed] <= now:
            if s.slot_ats[s.consumed] < now - stale_slice_window_s:
                stale = round_size(s, stale + s.slot_sizes[s.consumed])
            else:
                planned = round_size(s, planned + s.slot_sizes[s.consumed])
            s.consumed += 1
        return planned, stale

    def remaining() -> float:
        return round_size(s, total_size - s.filled_base - s.failed_base)

    def mark_failed(size: float) -> None:
        if size > 0:
            s.failed_base = round_size(s, s.failed_base + size)
            print(f"failed to execute {size}, {s.failed_base} failed in total")

    def apply_protections(price: float) -> Optional[float]:
        if not s.index:
            return None
        price = max(price, min_price or 0.0) if is_ask else min(price, max_price or float("inf"))
        price = cap_at_bound(s, price, index_bound(s, max_slippage_pct))
        if max_index_distance_pct is not None:
            price = cap_at_bound(s, price, index_bound(s, max_index_distance_pct))
        return price

    def slice_price() -> Optional[float]:
        if execution_style == "neutral":
            reference = (s.bid + s.ask) / 2 if s.bid and s.ask else None
        elif (execution_style == "passive") == is_ask:
            reference = s.ask
        else:
            reference = s.bid
        return apply_protections(reference) if reference else None

    def limit_price(price: float) -> float:
        if execution_style != "aggressive":
            return price
        tick = 10 ** -s.price_decimals
        return round(price + tick if is_ask else price - tick, s.price_decimals)

    async def submit_market_order(size: float, reference: float) -> None:
        bound = apply_protections(reference * (1 - max_slippage_pct / 100 if is_ask else 1 + max_slippage_pct / 100))
        if bound is None:
            mark_failed(size)
            return
        order = await submit_order(s, size, bound, market=True)
        mark_failed(round_size(s, size - order["filled_base"]) if order else size)

    async def submit_limit_slice(size: float, price: float) -> None:
        if size < min_slice_size(s, price):
            await submit_market_order(size, price)
        elif await submit_order(s, size, limit_price(price), expiry_s=LIMIT_ORDER_EXPIRY_S) is None:
            mark_failed(size)

    async def post_fresh_slice(size: float, price: float, max_resting: float) -> None:
        if size <= 0:
            return
        limit_part = min(size, max_resting)
        market_part = round_size(s, size - limit_part)
        if limit_part < min_slice_size(s, price):
            await submit_market_order(size, price)
            return
        await submit_limit_slice(limit_part, price)
        if market_part > 0:
            await submit_market_order(market_part, price)

    async def retire_working_order() -> None:
        order = next(iter(s.working.values()), None)
        if order is not None:
            await cancel_order(s, order)

    async def modify_working_order(resting_delta: float, price: float) -> Tuple[str, float]:
        order = next(iter(s.working.values()), None)
        if order is None:
            return "terminal", 0.0
        target = round_size(s, order["size"] + resting_delta)
        if target < min_slice_size(s, price):
            await retire_working_order()
            return ("failed" if s.working else "terminal"), 0.0
        latest = await modify_order(s, order, target, limit_price(price))
        if latest is None:
            return "failed", 0.0
        growth = max(0.0, round_size(s, latest["size"] - order["size"]))
        return ("resting" if is_resting(latest) else "terminal"), growth

    async def execute_slice(size: float, price: float, max_resting: float) -> None:
        if not s.working:
            await post_fresh_slice(size, price, max_resting)
            return
        unfilled = resting_unfilled(s)
        if round_size(s, unfilled + size) <= remaining():
            resting_delta = min(size, max_resting - unfilled)
            market_part = size - resting_delta
        else:
            resting_delta = remaining() - size - unfilled
            market_part = size
        resting_delta, market_part = round_size(s, resting_delta), round_size(s, market_part)
        outcome, growth = await modify_working_order(resting_delta, price)
        if outcome == "terminal":
            fresh = round_size(s, min(max(0.0, resting_delta - growth) + market_part, remaining()))
            await post_fresh_slice(fresh, price, max_resting)
        elif outcome == "resting" and market_part > 0:
            safe_part = round_size(s, min(market_part, remaining() - resting_unfilled(s)))
            if safe_part > 0:
                await submit_market_order(safe_part, price)

    async def regular_boundary(planned: float) -> None:
        price = slice_price()
        if price is None:
            mark_failed(planned)
            return
        while not non_blocking and not s.working and planned < min_slice_size(s, price) and s.consumed < slice_count:
            planned = round_size(s, planned + s.slot_sizes[s.consumed])
            s.consumed += 1
        max_resting = 0.0 if non_blocking else round_size(s, schedule_tolerance * total_size)
        await execute_slice(planned, price, max_resting)

    async def final_boundary(is_stale: bool) -> None:
        price = slice_price()
        if price is None or is_stale:
            await retire_working_order()
            if not s.working:
                mark_failed(remaining())
            return
        await execute_slice(remaining(), price, 0.0)

    await asyncio.sleep(2)  # let the first prices arrive
    start_at = time.time()
    end_at = start_at + slice_count * base_interval_s
    build_schedule(start_at)
    final_boundary_ran = False
    in_flight: List[asyncio.Task[Any]] = []
    try:
        while True:
            now = time.time()
            planned, stale = consume_due_slots(now)
            mark_failed(stale)
            if now >= end_at and not non_blocking:
                final_boundary_ran = True
                await final_boundary(end_at < now - stale_slice_window_s)
            elif planned > 0:
                if non_blocking:
                    in_flight.append(asyncio.create_task(regular_boundary(planned)))
                else:
                    await regular_boundary(planned)

            schedule_done = s.consumed >= slice_count if non_blocking else final_boundary_ran
            if not s.working and (remaining() == 0 or schedule_done):
                if in_flight:
                    await asyncio.gather(*in_flight)
                if non_blocking:
                    mark_failed(remaining())
                break
            if final_boundary_ran:
                next_at = time.time() + FINAL_SWEEP_RETRY_S
            else:
                next_at = s.slot_ats[s.consumed] if s.consumed < slice_count else end_at
            await sleep(s, next_at - time.time())
    except StrategyAbort as e:
        print(f"stopped: {e}")
    finally:
        for task in in_flight:
            task.cancel()
        await stop(s)
        print(f"filled {s.filled_base}/{total_size} for {s.filled_quote:.2f} quote, failed {s.failed_base}")
    return {"filled_base": s.filled_base, "filled_quote": s.filled_quote, "failed_base": s.failed_base}


if __name__ == "__main__":
    asyncio.run(
        run_twap(
            market_id=MARKET_ID,
            is_ask=IS_ASK,
            total_size=TOTAL_SIZE,
            slice_count=SLICE_COUNT,
            base_interval_s=BASE_INTERVAL_S,
            interval_jitter=INTERVAL_JITTER,
            size_jitter=SIZE_JITTER,
            execution_style=EXECUTION_STYLE,
            max_slippage_pct=MAX_SLIPPAGE_PCT,
            max_index_distance_pct=MAX_INDEX_DISTANCE_PCT,
            min_price=MIN_PRICE,
            max_price=MAX_PRICE,
            reduce_only=REDUCE_ONLY,
            non_blocking=NON_BLOCKING,
            trigger=TRIGGER,
        )
    )
