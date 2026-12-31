"""Chase Limit strategy example: rests one post-only chunk at BBO and reprices until filled.

Run directly (`python examples/strategies/chase_limit.py`) or import `run_chase_limit(...)`.
"""

from __future__ import annotations

import os
import sys
from typing import Any, Callable, Dict, Optional, Union

if __package__ in (None, ""):
    sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

import lighter
from examples.strategies.client.runner import run_cli, run_engine
from examples.strategies.engine.limit_chase import LimitChaseDeps, LimitChaseEngine
from examples.strategies.engine.types import EngineEvent, IntegratorConfig, LimitChaseConfig, PriceTrigger

MARKET_ID = 0
IS_ASK = False
TOTAL_SIZE = 0.05
RESTING_CHUNK_SIZE = 0.02
MAX_DISTANCE_PCT = 0.0
MAX_INDEX_DISTANCE_PCT: Optional[float] = None
REPRICE_INTERVAL_S = 5.0
REDUCE_ONLY = False
# Optional price trigger before starting, e.g. {"market_id": 0, "source": "index", "operator": "below", "threshold": 2000.0}
TRIGGER: Optional[Dict[str, Any]] = None


async def run_chase_limit(
    market_id: int = MARKET_ID,
    is_ask: bool = IS_ASK,
    total_size: float = TOTAL_SIZE,
    resting_chunk_size: float = RESTING_CHUNK_SIZE,
    max_distance_pct: float = MAX_DISTANCE_PCT,
    max_index_distance_pct: Optional[float] = MAX_INDEX_DISTANCE_PCT,
    reprice_interval_s: float = REPRICE_INTERVAL_S,
    reduce_only: bool = REDUCE_ONLY,
    trigger: Optional[Union[PriceTrigger, Dict[str, Any]]] = TRIGGER,
    client: Optional[lighter.SignerClient] = None,
    api_client: Optional[lighter.ApiClient] = None,
    ws_url: Optional[str] = None,
    integrator: Optional[Union[IntegratorConfig, Dict[str, int]]] = None,
    on_event: Optional[Callable[[EngineEvent], None]] = None,
) -> Dict[str, float]:
    def _build(account_index: int, market_data: Any, order_client: Any, clock: Any, listener: Any) -> LimitChaseEngine:
        config = LimitChaseConfig(
            account_index=account_index,
            market_id=market_id,
            is_ask=1 if is_ask else 0,
            total_size=total_size,
            reduce_only=reduce_only,
            max_distance_percent=max_distance_pct,
            max_index_price_distance_percent=max_index_distance_pct,
            resting_chunk_base_amount=resting_chunk_size,
            reprice_interval_ms=int(reprice_interval_s * 1000),
        )
        deps = LimitChaseDeps(market_data=market_data, order_client=order_client, clock=clock)
        return LimitChaseEngine(config=config, deps=deps, listener=listener)

    return await run_engine(
        market_id=market_id,
        build_engine=_build,
        trigger=trigger,
        client=client,
        api_client=api_client,
        ws_url=ws_url,
        integrator=integrator,
        on_event=on_event,
    )


if __name__ == "__main__":
    run_cli(run_chase_limit)
