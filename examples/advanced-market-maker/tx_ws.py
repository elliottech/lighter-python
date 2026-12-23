import asyncio
from dataclasses import dataclass
import json
import logging
from typing import Any, Callable, Dict, Optional, Tuple
import uuid

import websockets

log = logging.getLogger(__name__)

PING_INTERVAL_S = 30.0
RECONNECT_MIN_S = 1.0
RECONNECT_MAX_S = 5.0


@dataclass(frozen=True)
class TxResult:
    ok: bool
    tx_hash: str
    error_code: Optional[int] = None
    error_message: Optional[str] = None


class TxWs:
    """Dedicated send-only WebSocket connection for one API key."""

    def __init__(
        self,
        ws_url: str,
        key_index: int,
        connect_fn: Callable[[str], Any] = websockets.connect,
    ):
        self.ws_url = ws_url
        self.key_index = key_index
        self._connect_fn = connect_fn
        self._ws: Any = None
        self._connected = asyncio.Event()
        self._closing = False
        self._task: Optional[asyncio.Task] = None
        self.pending: Dict[str, Tuple[asyncio.Future[TxResult], str]] = {}

    @property
    def is_connected(self) -> bool:
        return self._ws is not None and self._connected.is_set()

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name=f"tx-ws-{self.key_index}")

    async def wait_connected(self, timeout: float = 10.0) -> None:
        await asyncio.wait_for(self._connected.wait(), timeout=timeout)

    async def send(self, tx_type: int, tx_info: str, tx_hash: str) -> asyncio.Future[TxResult]:
        ws = self._ws
        if ws is None:
            raise ConnectionError(f"tx WS for key {self.key_index} is disconnected")

        req_id = uuid.uuid4().hex[:20]
        fut: asyncio.Future[TxResult] = asyncio.get_running_loop().create_future()
        self.pending[req_id] = (fut, tx_hash)

        payload = json.dumps(
            {
                "type": "jsonapi/sendtx",
                "data": {
                    "id": req_id,
                    "tx_type": tx_type,
                    "tx_info": json.loads(tx_info),
                },
            }
        )
        try:
            await ws.send(payload)
        except Exception:
            self.pending.pop(req_id, None)
            raise
        return fut

    async def close(self) -> None:
        self._closing = True
        self._connected.clear()
        ws = self._ws
        self._ws = None
        if ws is not None:
            try:
                await ws.close()
            except Exception:
                pass
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        self._fail_all_pending("websocket closed")

    async def _run(self) -> None:
        backoff = RECONNECT_MIN_S
        while not self._closing:
            ping_task: Optional[asyncio.Task] = None
            try:
                async with self._connect_fn(self.ws_url) as ws:
                    self._ws = ws
                    self._connected.set()
                    backoff = RECONNECT_MIN_S
                    log.info("tx WS connected (key=%s)", self.key_index)
                    ping_task = asyncio.create_task(self._ping_loop(ws))
                    async for raw in ws:
                        await self._handle_message(ws, raw)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                if not self._closing:
                    log.warning("tx WS disconnected (key=%s): %s", self.key_index, exc)
            finally:
                if ping_task is not None:
                    ping_task.cancel()
                    try:
                        await ping_task
                    except asyncio.CancelledError:
                        pass
                self._connected.clear()
                self._ws = None
                self._fail_all_pending("websocket disconnected")

            if not self._closing:
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, RECONNECT_MAX_S)

    async def _ping_loop(self, ws: Any) -> None:
        while not self._closing:
            await asyncio.sleep(PING_INTERVAL_S)
            await ws.send(json.dumps({"type": "ping"}))

    async def _handle_message(self, ws: Any, raw: Any) -> None:
        msg = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
        msg_type = msg.get("type")
        if msg_type == "ping":
            await ws.send(json.dumps({"type": "pong"}))
            return
        if msg_type in ("connected", "pong"):
            return

        req_id = msg.get("id")
        if not req_id:
            return
        entry = self.pending.pop(req_id, None)
        if entry is None:
            return
        fut, expected_hash = entry
        if fut.done():
            return

        err = msg.get("error")
        if err:
            code = err.get("code") if isinstance(err, dict) else -1
            message = err.get("message") if isinstance(err, dict) else str(err)
            fut.set_result(TxResult(ok=False, tx_hash=expected_hash, error_code=code, error_message=message))
        else:
            tx_hash = msg.get("tx_hash") or expected_hash
            fut.set_result(TxResult(ok=True, tx_hash=tx_hash))

    def _fail_all_pending(self, reason: str) -> None:
        if not self.pending:
            return
        stale = list(self.pending.values())
        self.pending.clear()
        log.warning("Failing %d in-flight tx(s) on key=%s: %s", len(stale), self.key_index, reason)
        for fut, tx_hash in stale:
            if not fut.done():
                fut.set_result(TxResult(ok=False, tx_hash=tx_hash, error_code=-1, error_message=reason))
