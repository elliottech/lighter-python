"""Advanced TWAP strategy example: jittered slices with passive/neutral/aggressive styles and optional non-blocking mode.

Run directly (`python examples/strategies/twap.py`) or import `run_twap(...)`.
"""

from __future__ import annotations

import os
import sys
from typing import Any, Callable, Dict, Optional, Union

if __package__ in (None, ""):
    sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

import lighter
from examples.strategies.client.runner import run_cli, run_engine
from examples.strategies.engine.advanced_twap import AdvancedTwapEngine, TwapDeps
from examples.strategies.engine.types import (
    AdvancedTwapConfig,
    EngineEvent,
    IntegratorConfig,
    PriceTrigger,
    TwapExecutionStyle,
)

MARKET_ID = 0
IS_ASK = False
TOTAL_SIZE = 0.05
SLICE_COUNT = 5
BASE_INTERVAL_S = 15.0
INTERVAL_JITTER = 0.4
SIZE_JITTER = 0.3
EXECUTION_STYLE: TwapExecutionStyle = "aggressive"
MAX_SLIPPAGE_PCT = 3.0
MAX_INDEX_DISTANCE_PCT: Optional[float] = None
MIN_PRICE: Optional[float] = None
MAX_PRICE: Optional[float] = None
REDUCE_ONLY = False
NON_BLOCKING = False
SCHEDULE_TOLERANCE: Optional[float] = None
STALE_SLICE_WINDOW_S: Optional[float] = None
# Optional price trigger before starting, e.g. {"market_id": 0, "source": "index", "operator": "below", "threshold": 2000.0}
TRIGGER: Optional[Dict[str, Any]] = None


async def run_twap(
    market_id: int = MARKET_ID,
    is_ask: bool = IS_ASK,
    total_size: float = TOTAL_SIZE,
    slice_count: int = SLICE_COUNT,
    base_interval_s: float = BASE_INTERVAL_S,
    interval_jitter: float = INTERVAL_JITTER,
    size_jitter: float = SIZE_JITTER,
    execution_style: TwapExecutionStyle = EXECUTION_STYLE,
    max_slippage_pct: float = MAX_SLIPPAGE_PCT,
    max_index_distance_pct: Optional[float] = MAX_INDEX_DISTANCE_PCT,
    min_price: Optional[float] = MIN_PRICE,
    max_price: Optional[float] = MAX_PRICE,
    reduce_only: bool = REDUCE_ONLY,
    non_blocking: bool = NON_BLOCKING,
    schedule_tolerance: Optional[float] = SCHEDULE_TOLERANCE,
    stale_slice_window_s: Optional[float] = STALE_SLICE_WINDOW_S,
    trigger: Optional[Union[PriceTrigger, Dict[str, Any]]] = TRIGGER,
    client: Optional[lighter.SignerClient] = None,
    api_client: Optional[lighter.ApiClient] = None,
    ws_url: Optional[str] = None,
    integrator: Optional[Union[IntegratorConfig, Dict[str, int]]] = None,
    on_event: Optional[Callable[[EngineEvent], None]] = None,
) -> Dict[str, float]:
    def _build(account_index: int, market_data: Any, order_client: Any, clock: Any, listener: Any) -> AdvancedTwapEngine:
        tol = 0.0 if (non_blocking and schedule_tolerance is None) else schedule_tolerance
        stale_ms = int(stale_slice_window_s * 1000) if stale_slice_window_s is not None else None
        if non_blocking and stale_ms is None:
            min_interval_ms = max(1, int(base_interval_s * 1000 * (1.0 - interval_jitter)))
            stale_ms = max(1, min_interval_ms - 1)
        config = AdvancedTwapConfig(
            account_index=account_index,
            market_id=market_id,
            is_ask=1 if is_ask else 0,
            total_size=total_size,
            slice_count=slice_count,
            base_interval_ms=int(base_interval_s * 1000),
            interval_jitter=interval_jitter,
            size_jitter=size_jitter,
            reduce_only=reduce_only,
            max_slippage_pct=max_slippage_pct,
            execution_style=execution_style,
            min_price=min_price,
            max_price=max_price,
            max_index_price_distance_percent=max_index_distance_pct,
            schedule_tolerance=tol,
            stale_slice_window_ms=stale_ms,
            non_blocking=non_blocking,
        )
        deps = TwapDeps(
            market_data=market_data,
            order_client=order_client,
            clock=clock,
            created_at=clock.now(),
        )
        return AdvancedTwapEngine(config=config, deps=deps, listener=listener)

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
    run_cli(run_twap)
