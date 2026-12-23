import asyncio
import json
import logging
import signal
from typing import Any

import websockets

from account_state import AccountState
from api_key_pool import ApiKeyPool
from config import BotConfig, fetch_market_meta, load_config
from order_book import OrderBook
from quoter import Quoter

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("advanced-mm")

PING_INTERVAL_S = 30.0
RECONNECT_MIN_S = 1.0
RECONNECT_MAX_S = 5.0


async def run_subscription_ws(
    config: BotConfig,
    pool: ApiKeyPool,
    book: OrderBook,
    state: AccountState,
    quoter: Quoter,
    stop_event: asyncio.Event,
) -> None:
    """Single subscription WS for order_book and account_market, separate from tx WSs."""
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
                        await ws.send(
                            json.dumps(
                                {"type": "subscribe", "channel": f"order_book/{config.market_index}"}
                            )
                        )
                        auth_token = pool.create_auth_token()
                        await ws.send(
                            json.dumps(
                                {
                                    "type": "subscribe",
                                    "channel": f"account_market/{config.market_index}/{config.account_index}",
                                    "auth": auth_token,
                                }
                            )
                        )
                    elif msg_type == "ping":
                        await ws.send(json.dumps({"type": "pong"}))
                    elif msg_type == "subscribed/order_book":
                        book.apply_snapshot(msg["order_book"])
                        if not stop_event.is_set():
                            await quoter.step()
                    elif msg_type == "update/order_book":
                        if not book.apply_delta(msg["order_book"]):
                            log.warning("Reconnecting subscription WS after order book gap")
                            break
                        if not stop_event.is_set():
                            await quoter.step()
                    elif msg_type == "subscribed/account_market":
                        extras = state.apply_snapshot(msg)
                        for extra in extras:
                            asyncio.create_task(quoter.cancel_extra_order(extra))
                        if not stop_event.is_set():
                            await quoter.step()
                    elif msg_type == "update/account_market":
                        extras = state.apply_update(msg)
                        for extra in extras:
                            asyncio.create_task(quoter.cancel_extra_order(extra))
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
            book.reset()
            state.reset()

        if not stop_event.is_set():
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, RECONNECT_MAX_S)


async def _ping_loop(ws: Any, stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        await asyncio.sleep(PING_INTERVAL_S)
        await ws.send(json.dumps({"type": "ping"}))


async def _wait_for_no_orders(state: AccountState, timeout_s: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout_s
    while state.orders and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.1)


async def main() -> None:
    config = load_config()
    meta = await fetch_market_meta(config.profile.api_url, config.market_index)
    log.info(
        "Starting on %s market=%s (%s) account=%s keys=%s",
        config.profile.name,
        meta.market_index,
        meta.symbol,
        config.account_index,
        sorted(config.api_private_keys.keys()),
    )

    pool = ApiKeyPool(config.profile, config.account_index, config.api_private_keys)
    pool.verify_keys()
    await pool.start()

    book = OrderBook()
    state = AccountState()
    quoter = Quoter(config, meta, book, state, pool)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop_event.set)

    sub_task = asyncio.create_task(run_subscription_ws(config, pool, book, state, quoter, stop_event))

    try:
        await stop_event.wait()
    finally:
        log.info("Shutting down...")
        stop_event.set()
        try:
            await quoter.cancel_all_immediate()
            await _wait_for_no_orders(state, timeout_s=5.0)
        except Exception as exc:
            log.warning("Shutdown cancel-all failed: %s", exc)
        sub_task.cancel()
        try:
            await sub_task
        except asyncio.CancelledError:
            pass
        await pool.close()
        log.info("Stopped. position=%s total_filled=%s", state.position, state.total_filled)


if __name__ == "__main__":
    asyncio.run(main())
