"""High-level strategy runner wiring WorkerMarketData, StrategyWebsocket, AccountFeeManager, and StrategyOrderClient."""

from __future__ import annotations

import asyncio
import contextlib
import signal
from typing import Any, Callable, Dict, Optional, Set, Tuple, Union

import lighter

from ..engine.errors import StrategyAbortError
from ..engine.types import (
    AsyncioClock,
    EngineEvent,
    FillUpdate,
    IntegratorConfig,
    OrderSnapshot,
    PriceTrigger,
    StrategyEngine,
    StrategyProgress,
)
from .account_fees import AccountFeeManager
from .market_data import WorkerMarketData
from .order_client import StrategyOrderClient
from .websocket import StrategyWebsocket


def _parse_integrator(
    integrator: Optional[Union[IntegratorConfig, Dict[str, int]]],
) -> Optional[IntegratorConfig]:
    if integrator is None:
        return None
    if isinstance(integrator, IntegratorConfig):
        return integrator
    return IntegratorConfig(
        integrator_account_index=int(integrator.get("integrator_account_index", 0)),
        integrator_taker_fee=int(integrator.get("integrator_taker_fee", 0)),
        integrator_maker_fee=int(integrator.get("integrator_maker_fee", 0)),
    )


def _parse_trigger(
    trigger: Optional[Union[PriceTrigger, Dict[str, Any]]],
) -> Optional[PriceTrigger]:
    if trigger is None:
        return None
    if isinstance(trigger, PriceTrigger):
        return trigger
    return PriceTrigger(
        market_id=int(trigger["market_id"]),
        source=trigger["source"],
        operator=trigger["operator"],
        threshold=float(trigger["threshold"]),
    )


def _resolve_ws_url(
    client: lighter.SignerClient,
    api_client: lighter.ApiClient,
    ws_url: Optional[str],
) -> str:
    if ws_url:
        return ws_url
    host = str(getattr(api_client.configuration, "host", None) or getattr(client, "url", "") or "")
    if host.startswith("https://"):
        return "wss://" + host[len("https://") :].rstrip("/") + "/stream"
    if host.startswith("http://"):
        return "ws://" + host[len("http://") :].rstrip("/") + "/stream"
    raise ValueError(f"Could not infer ws_url from host {host!r}; pass ws_url explicitly")


def _resolve_api_key_index(client: lighter.SignerClient) -> int:
    for attr in ("api_key_index", "default_api_key_index"):
        val = getattr(client, attr, None)
        if val is not None:
            return int(val)
    keys = getattr(client, "api_key_dict", None)
    if isinstance(keys, dict) and keys:
        return int(next(iter(keys.keys())))
    return 0


def _make_auth_token(client: lighter.SignerClient, deadline_s: int = 10 * 60) -> str:
    auth, err = client.create_auth_token_with_expiry(deadline_s)
    if err is not None:
        raise RuntimeError(f"Auth token error: {err}")
    return str(auth)


async def run_engine(
    market_id: int,
    build_engine: Callable[
        [int, WorkerMarketData, StrategyOrderClient, AsyncioClock, Callable[[EngineEvent], None]],
        StrategyEngine,
    ],
    trigger: Optional[Union[PriceTrigger, Dict[str, Any]]] = None,
    client: Optional[lighter.SignerClient] = None,
    api_client: Optional[lighter.ApiClient] = None,
    ws_url: Optional[str] = None,
    integrator: Optional[Union[IntegratorConfig, Dict[str, int]]] = None,
    on_event: Optional[Callable[[EngineEvent], None]] = None,
    wait_for_initial_price: bool = True,
) -> Dict[str, float]:
    """Bootstrap transport/fees/market data, run one strategy engine to completion, and clean up."""
    parsed_integrator = _parse_integrator(integrator)
    parsed_trigger = _parse_trigger(trigger)

    owns_client = client is None
    owns_api_client = api_client is None
    resolved_ws_url = ws_url

    if client is None:
        from examples.utils import default_example_setup

        setup = default_example_setup()
        if setup is None:
            raise RuntimeError("default_example_setup() failed to initialize client")
        setup_signer, setup_api, _setup_ws = setup
        client = setup_signer
        if api_client is None:
            api_client = setup_api
        else:
            await setup_api.close()
    elif api_client is None:
        api_client = client.api_client
        owns_api_client = False

    assert client is not None and api_client is not None
    final_ws_url = _resolve_ws_url(client, api_client, resolved_ws_url)
    api_key_index = _resolve_api_key_index(client)
    account_index = int(client.account_index)

    clock = AsyncioClock()
    ws: Optional[StrategyWebsocket] = None
    fee_manager: Optional[AccountFeeManager] = None
    order_client: Optional[StrategyOrderClient] = None
    engine_ref: Dict[str, StrategyEngine] = {}

    loop = asyncio.get_running_loop()
    done_fut: asyncio.Future[Tuple[str, Optional[str]]] = loop.create_future()

    def _on_engine_event(event: EngineEvent) -> None:
        if on_event is not None:
            on_event(event)
        if event.type == "status" and event.status in ("completed", "aborted"):
            if not done_fut.done():
                done_fut.set_result((event.status, event.reason))

    def _on_ws_order(order: OrderSnapshot) -> None:
        eng = engine_ref.get("main")
        if eng is not None:
            eng.on_fill_update(FillUpdate(resting_order=order))

    try:
        market_data = WorkerMarketData(
            is_price_feed_live=lambda: ws.is_live() if ws is not None else False
        )
        await market_data.initialize_market_metas(api_client)
        market = market_data.get_market(market_id)
        if market is None:
            raise ValueError(f"Market {market_id} not found")

        watch_markets: Set[int] = {market_id}
        if parsed_trigger is not None:
            if not market_data.has_market(parsed_trigger.market_id):
                raise ValueError(f"Trigger market {parsed_trigger.market_id} not found")
            watch_markets.add(parsed_trigger.market_id)

        get_auth = lambda: _make_auth_token(client)  # noqa: E731
        fee_manager = AccountFeeManager(
            api_client=api_client,
            account_index=account_index,
            is_spot=market.is_spot,
            get_auth_token=get_auth,
            custom_integrator=parsed_integrator,
        )
        await fee_manager.initialize()

        ws = StrategyWebsocket(
            ws_url=final_ws_url,
            api_client=api_client,
            account_index=account_index,
            market_data=market_data,
            watch_market_ids=watch_markets,
            get_auth_token=get_auth,
            get_engines=lambda: engine_ref,
            on_order=_on_ws_order,
        )
        ws.start()

        order_client = StrategyOrderClient(
            signer_client=client,
            api_client=api_client,
            ws=ws,
            market_data=market_data,
            fee_manager=fee_manager,
            get_auth_token=get_auth,
            get_engine=lambda: engine_ref.get("main"),
            api_key_index=api_key_index,
        )

        if parsed_trigger is not None:
            await market_data.wait_for_trigger(parsed_trigger)

        if wait_for_initial_price:
            await market_data.wait_for_price(market_id, timeout_s=15.0)

        engine = build_engine(account_index, market_data, order_client, clock, _on_engine_event)
        engine_ref["main"] = engine
        if engine.get_progress().status == "aborted":
            raise StrategyAbortError(engine.get_progress().reason or "Strategy aborted during init")

        engine.start()
        try:
            final_status, final_reason = await done_fut
        except asyncio.CancelledError:
            # Graceful abort on Ctrl+C / task.cancel() / SIGTERM: drain in-flight ops,
            # cancel resting orders, and settle any unconfirmed creates before re-raising.
            engine.stop("Stopped by user")
            with contextlib.suppress(Exception):
                await asyncio.wait_for(asyncio.shield(done_fut), timeout=30.0)
            if hasattr(engine, "wait_tasks"):
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(engine.wait_tasks(), timeout=15.0)
            await order_client.cancel_unconfirmed_orders(timeout_s=15.0)
            raise

        if hasattr(engine, "wait_tasks"):
            await engine.wait_tasks()

        progress: StrategyProgress = engine.get_progress()
        if final_status == "aborted":
            raise StrategyAbortError(final_reason or progress.reason or "Strategy aborted")

        result: Dict[str, float] = {
            "filled_base": progress.filled_base_amount,
            "filled_quote": progress.filled_quote_amount,
            "maker_base": progress.maker_base_amount,
        }
        if progress.failed_base_amount is not None:
            result["failed_base"] = progress.failed_base_amount
        return result
    finally:
        clock.clear_all()
        if order_client is not None and order_client._unconfirmed:
            with contextlib.suppress(Exception):
                await order_client.cancel_unconfirmed_orders(timeout_s=10.0)
        if fee_manager is not None:
            with contextlib.suppress(Exception):
                await fee_manager.close()
        if ws is not None:
            with contextlib.suppress(Exception):
                await ws.stop()
        if owns_client and client is not None:
            with contextlib.suppress(Exception):
                await client.close()
        if owns_api_client and api_client is not None:
            with contextlib.suppress(Exception):
                await api_client.close()


def run_cli(coro_factory: Callable[[], Any]) -> None:
    """Run a strategy coroutine from __main__ with clean Ctrl+C and SIGTERM cancellation."""

    async def _main() -> None:
        task = asyncio.current_task()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM,):
            with contextlib.suppress(NotImplementedError, ValueError):
                loop.add_signal_handler(sig, lambda: task.cancel() if task is not None else None)
        res = await coro_factory()
        print("Done:", res)

    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        pass
