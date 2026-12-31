"""
Chase limit order.

Standard accounts must approve Lighter as an integrator once before running this
script (see examples/integrator/approve.py or approve in the Lighter web app).

Keeps one post-only limit order at the best bid (buy) or best ask (sell) and
moves it with modify_order every reprice_interval_s as the book moves, until
total_size is filled. Only resting_chunk_size rests at a time. A remainder too
small to rest is taken out with a market order. The resting order is canceled
when the script stops.
"""

import asyncio
from typing import Any, Dict, Optional

import lighter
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


async def run_chase_limit(
    market_id: int,
    is_ask: bool,
    total_size: float,
    resting_chunk_size: float,
    max_distance_pct: float = 0.0,
    max_index_distance_pct: Optional[float] = None,
    reprice_interval_s: float = 5.0,
    reduce_only: bool = False,
    trigger: Optional[Dict[str, Any]] = None,
    client: Optional[lighter.SignerClient] = None,
    api_client: Optional[lighter.ApiClient] = None,
    ws_url: Optional[str] = None,
    integrator: Optional[Dict[str, int]] = None,
) -> Dict[str, float]:
    s = await start(
        market_id, is_ask, STRATEGY_CHASE, reduce_only,
        trigger=trigger, client=client, api_client=api_client, ws_url=ws_url, integrator=integrator,
    )

    def bounded_price(reference: Optional[float], percent: float, is_short: bool) -> Optional[float]:
        if reference is None or not s.index:
            return None
        price = cap_at_bound(s, worst_price(percent, is_short, reference), index_bound(s, PER_SLICE_SLIPPAGE_PCT))
        if max_index_distance_pct is not None:
            price = cap_at_bound(s, price, index_bound(s, max_index_distance_pct))
        return round_price(s, price)

    def chase_price() -> Optional[float]:
        return bounded_price(s.ask if is_ask else s.bid, max_distance_pct, not is_ask)

    async def submit_remaining() -> bool:
        price = chase_price()
        if price is None:
            return False
        remaining = round_size(s, total_size - s.filled_base)
        if remaining < min_slice_size(s, price):
            bound = bounded_price(s.bid if is_ask else s.ask, PER_SLICE_SLIPPAGE_PCT, is_ask)
            if bound is not None:
                await submit_order(s, remaining, bound, market=True)
            return True
        size = min(max(round_size(s, resting_chunk_size), min_slice_size(s, price)), remaining)
        await submit_order(s, size, price, post_only=True)
        return False

    try:
        while s.filled_base < total_size:
            order = next(iter(s.working.values()), None)
            if order is None:
                if await submit_remaining():
                    break
            else:
                price = chase_price()
                if price is not None and price != order["price"]:
                    latest = await modify_order(s, order, order["size"], price)
                    if latest and not is_resting(latest) and s.filled_base < total_size:
                        if await submit_remaining():
                            break
            await sleep(s, reprice_interval_s)
    except StrategyAbort as e:
        print(f"stopped: {e}")
    finally:
        await stop(s)
        print(f"filled {s.filled_base}/{total_size} for {s.filled_quote:.2f} quote")
    return {"filled_base": s.filled_base, "filled_quote": s.filled_quote}


if __name__ == "__main__":
    asyncio.run(
        run_chase_limit(
            market_id=MARKET_ID,
            is_ask=IS_ASK,
            total_size=TOTAL_SIZE,
            resting_chunk_size=RESTING_CHUNK_SIZE,
            max_distance_pct=MAX_DISTANCE_PCT,
            max_index_distance_pct=MAX_INDEX_DISTANCE_PCT,
            reprice_interval_s=REPRICE_INTERVAL_S,
            reduce_only=REDUCE_ONLY,
            trigger=TRIGGER,
        )
    )
