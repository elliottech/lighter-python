"""WebSocket transport for market_stats, account_all_orders, and jsonapi/sendtx.

1:1 Python port of `worker/WorkerWebsocket.ts` adapted to Lighter's Python SDK,
incorporating reconnect reconciliation, monotonic order caching, and clean
async-generator shutdown.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from typing import Any, Callable, Dict, Iterable, Optional, Set

import lighter
import websockets

from .errors import ApiError, OrderNotSentError
from .market_data import WorkerMarketData
from .order_lifecycle import convert_order_model, fetch_order_snapshot
from .types import OrderSnapshot, StrategyEngine, is_order_active

WS_TX_TIMEOUT_S = 10.0


def _should_accept_order_update(
    existing: Optional[OrderSnapshot],
    incoming: OrderSnapshot,
) -> bool:
    """Monotonicity guard: never revert a terminal order or shrink filled_base_amount."""
    if existing is None:
        return True
    if not is_order_active(existing) and is_order_active(incoming):
        return False
    if incoming.filled_base_amount + 1e-12 < existing.filled_base_amount:
        return False
    return True


class StrategyWebsocket:
    """Manages the strategy WS stream, order cache, reconnect reconciliation, and sendtx."""

    def __init__(
        self,
        ws_url: str,
        api_client: lighter.ApiClient,
        account_index: int,
        market_data: WorkerMarketData,
        watch_market_ids: Iterable[int],
        get_auth_token: Callable[[], str],
        get_engines: Callable[[], Dict[str, StrategyEngine]],
        on_order: Callable[[OrderSnapshot], None],
    ) -> None:
        self._ws_url = ws_url
        self._api_client = api_client
        self._account_index = account_index
        self._market_data = market_data
        self._watch_market_ids: Set[int] = set(watch_market_ids)
        self._get_auth_token = get_auth_token
        self._get_engines = get_engines
        self._on_order = on_order

        self._ws: Any = None
        self._ws_ready = asyncio.Event()
        self._reader_task: Optional[asyncio.Task[None]] = None
        self._reconcile_tasks: Set[asyncio.Task[None]] = set()
        self._orders_by_coi: Dict[int, OrderSnapshot] = {}
        self._order_subscribers: Dict[int, Set[Callable[[OrderSnapshot], None]]] = {}
        self._pending_txs: Dict[str, asyncio.Future[Dict[str, Any]]] = {}
        self._tx_seq = 0
        self._stopped = False

    def is_live(self) -> bool:
        return self._ws is not None and self._ws_ready.is_set()

    def start(self) -> None:
        if self._reader_task is not None:
            return
        self._stopped = False
        self._reader_task = asyncio.create_task(self._run_stream())

    async def stop(self) -> None:
        self._stopped = True
        self._ws_ready.clear()
        if self._ws is not None:
            with contextlib.suppress(Exception):
                await self._ws.close()
        if self._reader_task is not None:
            self._reader_task.cancel()
            await asyncio.gather(self._reader_task, return_exceptions=True)
            self._reader_task = None
        for task in list(self._reconcile_tasks):
            task.cancel()
        if self._reconcile_tasks:
            await asyncio.gather(*self._reconcile_tasks, return_exceptions=True)
            self._reconcile_tasks.clear()
        self._fail_pending_txs("WebSocket stopped")

    def get_order_by_client_index(self, client_order_index: int) -> Optional[OrderSnapshot]:
        return self._orders_by_coi.get(client_order_index)

    def subscribe_order(
        self,
        client_order_index: int,
        callback: Callable[[OrderSnapshot], None],
    ) -> Callable[[], None]:
        subs = self._order_subscribers.setdefault(client_order_index, set())
        subs.add(callback)

        def _unsub() -> None:
            subs.discard(callback)
            if not subs:
                self._order_subscribers.pop(client_order_index, None)

        return _unsub

    def record_order(self, order: OrderSnapshot) -> None:
        existing = self._orders_by_coi.get(order.client_order_index)
        if not _should_accept_order_update(existing, order):
            return
        self._orders_by_coi[order.client_order_index] = order
        subs = self._order_subscribers.get(order.client_order_index)
        if subs:
            for cb in list(subs):
                cb(order)
        self._on_order(order)

    def _fail_pending_txs(self, reason: str) -> None:
        for fut in list(self._pending_txs.values()):
            if not fut.done():
                fut.set_exception(ConnectionError(reason))
                # Mark exception retrieved so shutdown never logs unretrieved-future warnings.
                fut.add_done_callback(lambda f: f.exception() if not f.cancelled() else None)
        self._pending_txs.clear()

    async def send_tx(self, tx_type: int, tx_info: str) -> Optional[str]:
        """Send a signed tx via WS jsonapi/sendtx. Returns tx_hash if accepted."""
        try:
            await asyncio.wait_for(self._ws_ready.wait(), timeout=WS_TX_TIMEOUT_S)
        except asyncio.TimeoutError as exc:
            raise OrderNotSentError("WebSocket not ready for sendtx") from exc

        ws = self._ws
        if ws is None:
            raise OrderNotSentError("WebSocket disconnected before sendtx")

        self._tx_seq += 1
        req_id = f"tx-{self._tx_seq}"
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Dict[str, Any]] = loop.create_future()
        self._pending_txs[req_id] = fut

        payload = json.dumps(
            {
                "type": "jsonapi/sendtx",
                "data": {
                    "id": req_id,
                    "tx_type": int(tx_type),
                    "tx_info": json.loads(tx_info),
                },
            }
        )
        try:
            await ws.send(payload)
        except Exception as exc:
            self._pending_txs.pop(req_id, None)
            raise OrderNotSentError(f"WebSocket send failed: {exc}") from exc

        try:
            resp = await asyncio.wait_for(fut, timeout=WS_TX_TIMEOUT_S)
        except asyncio.TimeoutError as exc:
            raise TimeoutError("WS sendtx response timed out") from exc
        finally:
            self._pending_txs.pop(req_id, None)

        err = resp.get("error")
        if err is not None:
            if isinstance(err, dict):
                raw_code = err.get("code")
                code: Optional[int] = None
                if raw_code is not None:
                    try:
                        code = int(raw_code)
                    except (TypeError, ValueError):
                        code = None
                msg = str(err.get("message") or err)
                if code is not None:
                    raise ApiError(msg, code=code)
                # Error without numeric code is treated as ambiguous (not definitive rejection).
                raise RuntimeError(msg)
            raise RuntimeError(str(err))

        resp_code = resp.get("code")
        if resp_code is not None:
            try:
                parsed_code = int(resp_code)
            except (TypeError, ValueError):
                parsed_code = None
            if parsed_code is not None and parsed_code != 200:
                raise ApiError(str(resp.get("message") or resp), code=parsed_code)

        tx_hash = resp.get("tx_hash")
        return str(tx_hash) if tx_hash else None

    async def _run_stream(self) -> None:
        backoff = 0.5
        while not self._stopped:
            try:
                async with websockets.connect(
                    self._ws_url, ping_interval=20, ping_timeout=20
                ) as ws:
                    if self._stopped:
                        return
                    backoff = 0.5
                    self._ws = ws
                    try:
                        await self._subscribe_all(ws)
                        self._ws_ready.set()
                        self._market_data.recheck_prices()
                        async for raw in ws:
                            self._handle_message(json.loads(raw))
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        pass
                    finally:
                        self._ws_ready.clear()
                        self._ws = None
                        self._fail_pending_txs("WebSocket disconnected")
                    if self._stopped:
                        return
            except asyncio.CancelledError:
                return
            except Exception:
                if self._stopped:
                    return
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2.0, 10.0)

    async def _subscribe_all(self, ws: Any) -> None:
        for market_id in sorted(self._watch_market_ids):
            meta = self._market_data.get_market(market_id)
            channel = (
                f"spot_market_stats/{market_id}"
                if (meta is not None and meta.is_spot)
                else f"market_stats/{market_id}"
            )
            await ws.send(json.dumps({"type": "subscribe", "channel": channel}))
        await ws.send(
            json.dumps(
                {
                    "type": "subscribe",
                    "channel": f"account_all_orders/{self._account_index}",
                    "auth": self._get_auth_token(),
                }
            )
        )

    def _handle_message(self, msg: Dict[str, Any]) -> None:
        msg_type = msg.get("type")
        if msg_type == "ping":
            ws = self._ws
            if ws is not None:
                asyncio.create_task(self._send_pong(ws))
            return

        req_id = msg.get("id")
        if isinstance(req_id, str) and req_id in self._pending_txs:
            fut = self._pending_txs.pop(req_id)
            if not fut.done():
                fut.set_result(msg)
            return

        if msg_type in (
            "subscribed/market_stats",
            "update/market_stats",
            "subscribed/spot_market_stats",
            "update/spot_market_stats",
        ):
            stats = msg.get("market_stats") or msg.get("spot_market_stats")
            if isinstance(stats, dict) and stats.get("market_id") is not None:
                self._market_data.apply_market_stats_patch(int(stats["market_id"]), stats)
            return

        if msg_type in ("subscribed/account_all_orders", "update/account_all_orders"):
            orders_by_market = msg.get("orders") or {}
            seen_order_ids: Set[str] = set()
            if isinstance(orders_by_market, dict):
                for order_list in orders_by_market.values():
                    for raw_order in order_list or ():
                        snap = convert_order_model(raw_order)
                        seen_order_ids.add(snap.order_id)
                        self.record_order(snap)
            if msg_type == "subscribed/account_all_orders":
                task = asyncio.create_task(self._reconcile_working_orders(seen_order_ids))
                self._reconcile_tasks.add(task)
                task.add_done_callback(self._reconcile_tasks.discard)

    async def _send_pong(self, ws: Any) -> None:
        with contextlib.suppress(Exception):
            await ws.send(json.dumps({"type": "pong"}))

    async def _reconcile_working_orders(self, seen_order_ids: Set[str]) -> None:
        """Reconcile any engine working order missing from the reconnect snapshot over REST."""
        engines = self._get_engines()
        for engine in list(engines.values()):
            for order_id, working in list(engine.get_working_orders().items()):
                if order_id in seen_order_ids:
                    continue
                try:
                    rest_order = await fetch_order_snapshot(
                        api_client=self._api_client,
                        account_index=self._account_index,
                        client_order_index=working.client_order_index,
                        auth=self._get_auth_token(),
                    )
                    if rest_order is not None:
                        self.record_order(rest_order)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    # Per-order error isolation: never tear down the healthy WS.
                    pass
