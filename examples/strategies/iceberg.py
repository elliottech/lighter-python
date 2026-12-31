"""Iceberg strategy example: exposes only `resting_chunk_size` at a time up to `limit_price`.

Run directly (`python examples/strategies/iceberg.py`) or import `run_iceberg(...)`.
"""

from __future__ import annotations

import os
import sys
from typing import Any, Callable, Dict, Optional, Union

if __package__ in (None, ""):
    sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

import lighter
from examples.strategies.client.runner import run_cli, run_engine
from examples.strategies.engine.iceberg import IcebergDeps, IcebergEngine
from examples.strategies.engine.types import EngineEvent, IcebergConfig, IntegratorConfig, PriceTrigger

MARKET_ID = 0
IS_ASK = False
TOTAL_SIZE = 0.06
RESTING_CHUNK_SIZE = 0.02
LIMIT_PRICE = 2000.0
MAX_RESTING_ORDERS = 2
POST_ONLY = True
REPRICE_INTERVAL_S = 5.0
REDUCE_ONLY = False
# Optional price trigger before starting, e.g. {"market_id": 0, "source": "index", "operator": "below", "threshold": 2000.0}
TRIGGER: Optional[Dict[str, Any]] = None


async def run_iceberg(
    market_id: int = MARKET_ID,
    is_ask: bool = IS_ASK,
    total_size: float = TOTAL_SIZE,
    resting_chunk_size: float = RESTING_CHUNK_SIZE,
    limit_price: float = LIMIT_PRICE,
    max_resting_orders: int = MAX_RESTING_ORDERS,
    post_only: bool = POST_ONLY,
    reprice_interval_s: float = REPRICE_INTERVAL_S,
    reduce_only: bool = REDUCE_ONLY,
    trigger: Optional[Union[PriceTrigger, Dict[str, Any]]] = TRIGGER,
    client: Optional[lighter.SignerClient] = None,
    api_client: Optional[lighter.ApiClient] = None,
    ws_url: Optional[str] = None,
    integrator: Optional[Union[IntegratorConfig, Dict[str, int]]] = None,
    on_event: Optional[Callable[[EngineEvent], None]] = None,
) -> Dict[str, float]:
    def _build(account_index: int, market_data: Any, order_client: Any, clock: Any, listener: Any) -> IcebergEngine:
        config = IcebergConfig(
            account_index=account_index,
            market_id=market_id,
            is_ask=1 if is_ask else 0,
            total_size=total_size,
            reduce_only=reduce_only,
            post_only=post_only,
            resting_chunk_base_amount=resting_chunk_size,
            reprice_interval_ms=int(reprice_interval_s * 1000),
            limit_price=limit_price,
            max_resting_orders=max_resting_orders,
        )
        deps = IcebergDeps(market_data=market_data, order_client=order_client, clock=clock)
        return IcebergEngine(config=config, deps=deps, listener=listener)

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
    run_cli(run_iceberg)
