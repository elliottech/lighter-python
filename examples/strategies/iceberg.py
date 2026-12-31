"""
Iceberg order.

Standard accounts must approve Lighter as an integrator once before running this
script (see examples/integrator/approve.py or approve in the Lighter web app).

Works total_size as small resting limit orders so only resting_chunk_size is
visible at a time, spread over at most max_resting_orders orders. Every
reprice_interval_s the resting orders whose price went stale are moved with
modify_order, then the resting total is topped back up to one chunk.

With post_only the chunks follow the best bid (buy) / best ask (sell), never
past limit_price. Without it they rest at limit_price, or fill as taker when
limit_price crosses the book. No chunk is priced further than 3% past the
index price. A remainder too small to rest is taken out with a market order.
Resting chunks are canceled when the script stops.
"""

import asyncio
from typing import Any, Dict, Optional

import lighter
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


async def run_iceberg(
    market_id: int,
    is_ask: bool,
    total_size: float,
    resting_chunk_size: float,
    limit_price: float,
    max_resting_orders: int = 2,
    post_only: bool = True,
    reprice_interval_s: float = 5.0,
    reduce_only: bool = False,
    trigger: Optional[Dict[str, Any]] = None,
    client: Optional[lighter.SignerClient] = None,
    api_client: Optional[lighter.ApiClient] = None,
    ws_url: Optional[str] = None,
    integrator: Optional[Dict[str, int]] = None,
) -> Dict[str, float]:
    s = await start(
        market_id, is_ask, STRATEGY_ICEBERG, reduce_only,
        trigger=trigger, client=client, api_client=api_client, ws_url=ws_url, integrator=integrator,
    )

    def target_price() -> Optional[float]:
        best = s.ask if is_ask else s.bid
        price = best if post_only else limit_price
        if price is None or not s.index:
            return None
        price = max(limit_price, price) if is_ask else min(limit_price, price)
        return round_price(s, cap_at_bound(s, price, index_bound(s, PER_SLICE_SLIPPAGE_PCT)))

    def target_resting_size(price: float) -> float:
        resting = resting_unfilled(s)
        remaining = round_size(s, total_size - s.filled_base - resting)
        top_up = round_size(s, resting_chunk_size - resting)
        if remaining <= 0 or top_up <= 0:
            return 0.0
        size = min(top_up, remaining)
        left_after = round_size(s, remaining - size)
        if 0 < left_after < round_size(s, min_slice_size(s, price) * 1.2):
            return remaining
        return size

    async def reprice_outdated_orders() -> None:
        for order in list(s.working.values()):
            price = target_price()
            if price is None:
                return
            past_target = order["price"] > price if is_ask else order["price"] < price
            past_index = cap_at_bound(s, order["price"], index_bound(s, PER_SLICE_SLIPPAGE_PCT)) != order["price"]
            if past_target or past_index:
                if await modify_order(s, order, order["size"], price) is None:
                    return

    async def submit_final_market_order(size: float) -> None:
        reference = s.bid if is_ask else s.ask
        if not reference or not s.index or cap_at_bound(s, reference, limit_price) != reference:
            return
        bound = cap_at_bound(s, worst_price(PER_SLICE_SLIPPAGE_PCT, is_ask, reference), index_bound(s, PER_SLICE_SLIPPAGE_PCT))
        await submit_order(s, size, round_price(s, cap_at_bound(s, bound, limit_price)), market=True)

    async def place_next_chunk(price: float) -> None:
        size = target_resting_size(price)
        min_slice = min_slice_size(s, price)
        if 0 < size < min_slice and not s.working:
            await submit_final_market_order(size)
            return
        remaining = round_size(s, total_size - s.filled_base - resting_unfilled(s))
        min_chunk = max(round_size(s, resting_chunk_size / max_resting_orders), min_slice)
        if len(s.working) >= max_resting_orders or size <= 0:
            return
        if size < min_chunk and (size != remaining or size < min_slice):
            return
        await submit_order(s, size, price, post_only=post_only)

    try:
        while True:
            await reprice_outdated_orders()
            if s.filled_base >= total_size:
                break
            price = target_price()
            if price is not None:
                await place_next_chunk(price)
            await sleep(s, reprice_interval_s, wake_on_fill=False)
    except StrategyAbort as e:
        print(f"stopped: {e}")
    finally:
        await stop(s)
        print(f"filled {s.filled_base}/{total_size} for {s.filled_quote:.2f} quote")
    return {"filled_base": s.filled_base, "filled_quote": s.filled_quote}


if __name__ == "__main__":
    asyncio.run(
        run_iceberg(
            market_id=MARKET_ID,
            is_ask=IS_ASK,
            total_size=TOTAL_SIZE,
            resting_chunk_size=RESTING_CHUNK_SIZE,
            limit_price=LIMIT_PRICE,
            max_resting_orders=MAX_RESTING_ORDERS,
            post_only=POST_ONLY,
            reprice_interval_s=REPRICE_INTERVAL_S,
            reduce_only=REDUCE_ONLY,
            trigger=TRIGGER,
        )
    )
