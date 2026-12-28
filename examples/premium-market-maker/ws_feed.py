import asyncio
from decimal import Decimal
import json
import logging
from typing import Any

import websockets

from account_state import AccountState
from api_key_pool import ApiKeyPool
from config import BotConfig
from quoter import Quoter

log = logging.getLogger(__name__)

PING_INTERVAL_S = 30.0
RECONNECT_MIN_S = 1.0
RECONNECT_MAX_S = 5.0


async def _ping_loop(ws: Any, stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        await asyncio.sleep(PING_INTERVAL_S)
        await ws.send(json.dumps({"type": "ping"}))


async def run_subscription_ws(
    config: BotConfig,
    pool: ApiKeyPool,
    state: AccountState,
    quoter: Quoter,
    stop_event: asyncio.Event,
) -> None:
    """Auto-reconnecting WebSocket for market_stats and authenticated account_market."""
    backoff = RECONNECT_MIN_S
    while not stop_event.is_set():
        ping_task = None
        try:
            async with websockets.connect(config.profile.ws_url) as ws:
                backoff = RECONNECT_MIN_S
                log.info("Subscription WS connected to %s", config.profile.ws_url)
                ping_task = asyncio.create_task(_ping_loop(ws, stop_event))

                async for raw in ws:
                    msg = json.loads(raw)
                    msg_type = msg.get("type")

                    if msg_type == "connected":
                        auth_token = pool.create_auth_token()
                        await ws.send(json.dumps({
                            "type": "subscribe",
                            "channel": f"market_stats/{config.market_index}",
                        }))
                        await ws.send(json.dumps({
                            "type": "subscribe",
                            "channel": f"account_market/{config.market_index}/{config.account_index}",
                            "auth": auth_token,
                        }))
                        await ws.send(json.dumps({
                            "type": "subscribe",
                            "channel": f"account_tx/{config.account_index}",
                            "auth": auth_token,
                        }))
                    elif msg_type == "ping":
                        await ws.send(json.dumps({"type": "pong"}))
                    elif msg_type in ("subscribed/market_stats", "update/market_stats"):
                        mark_price = (msg.get("market_stats") or {}).get("mark_price")
                        if mark_price:
                            quoter.mark_price = Decimal(str(mark_price))
                            if not stop_event.is_set():
                                await quoter.step()
                    elif msg_type == "subscribed/account_market":
                        state.apply_snapshot(msg)
                        if not stop_event.is_set():
                            await quoter.step()
                    elif msg_type == "update/account_market":
                        state.apply_update(msg)
                        if not stop_event.is_set():
                            await quoter.step()
                    elif msg_type == "update/account_tx":
                        quoter.on_tx_update(msg)
                        if not stop_event.is_set():
                            await quoter.step()
        except asyncio.CancelledError:
            break
        except Exception as exc:
            if not stop_event.is_set():
                log.warning("Subscription WS disconnected: %s", exc)
        finally:
            if ping_task is not None:
                ping_task.cancel()
                try:
                    await ping_task
                except asyncio.CancelledError:
                    pass
            quoter.reset()
            state.reset()

        if not stop_event.is_set():
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, RECONNECT_MAX_S)
