import asyncio
import logging
import signal

from account_state import AccountState
from api_key_pool import ApiKeyPool
from config import fetch_market_meta, load_config
from quoter import Quoter
from ws_feed import run_subscription_ws

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("premium-mm")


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

    state = AccountState()
    quoter = Quoter(config, meta, state, pool)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop_event.set)

    sub_task = asyncio.create_task(run_subscription_ws(config, pool, state, quoter, stop_event))
    try:
        await stop_event.wait()
    finally:
        log.info("Shutting down...")
        stop_event.set()
        try:
            await quoter.drain()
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
        log.info("Stopped.")


if __name__ == "__main__":
    asyncio.run(main())
