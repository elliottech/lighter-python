"""
Iceberg order.

Fills TOTAL_SIZE at LIMIT_PRICE while showing only small chunks in the book:
at most MAX_RESTING_ORDERS orders of CHUNK_SIZE rest at a time, and a new chunk
is placed when one is filled. Resting chunks are canceled when the script stops.
"""

import asyncio
import time
from typing import Dict

from examples.strategies.common import (
    ORDER_EXPIRY_MS,
    RESTING_STATUSES,
    STRATEGY_ICEBERG,
    get_lighter_integrator_fees,
    load_market,
    new_state,
    next_client_order_index,
    setup,
    stream,
    to_units,
)

MARKET_ID = 0
IS_ASK = False  # False = buy, True = sell
TOTAL_SIZE = 1.0
CHUNK_SIZE = 0.2
LIMIT_PRICE = 2000.0
MAX_RESTING_ORDERS = 2
POST_ONLY = True
REDUCE_ONLY = False
POLL_INTERVAL_S = 1.0


async def main():
    client, api_client, ws_connect = setup()
    size_decimals, price_decimals, min_base_amount, is_spot = await load_market(api_client, MARKET_ID)
    fees = await get_lighter_integrator_fees(client, api_client, is_spot)
    time_in_force = (
        client.ORDER_TIME_IN_FORCE_POST_ONLY if POST_ONLY else client.ORDER_TIME_IN_FORCE_GOOD_TILL_TIME
    )

    state = new_state()
    filled = 0.0  # filled by chunks that are already done
    resting: Dict[int, float] = {}  # client_order_index -> chunk size

    async with ws_connect as ws:
        reader = asyncio.create_task(stream(ws, client, MARKET_ID, is_spot, state))
        try:
            while True:
                for chunk_coi in list(resting):
                    update = state["orders"].get(chunk_coi)
                    if update and update["status"] not in RESTING_STATUSES:
                        filled += float(update["filled_base_amount"])
                        del resting[chunk_coi]

                left = round(TOTAL_SIZE - filled - sum(resting.values()), size_decimals)
                if left < min_base_amount and not resting:
                    break

                while len(resting) < MAX_RESTING_ORDERS and left >= min_base_amount:
                    size = min(CHUNK_SIZE, left)
                    coi = next_client_order_index(STRATEGY_ICEBERG)
                    _, _, err = await client.create_order(
                        market_index=MARKET_ID,
                        client_order_index=coi,
                        base_amount=to_units(size, size_decimals),
                        price=to_units(LIMIT_PRICE, price_decimals),
                        is_ask=IS_ASK,
                        order_type=client.ORDER_TYPE_LIMIT,
                        time_in_force=time_in_force,
                        reduce_only=REDUCE_ONLY,
                        order_expiry=int(time.time() * 1000) + ORDER_EXPIRY_MS,
                        **fees,
                    )
                    print(f"create chunk size={size} price={LIMIT_PRICE} err={err}")
                    if err is not None:
                        break
                    resting[coi] = size
                    left = round(left - size, size_decimals)

                await asyncio.sleep(POLL_INTERVAL_S)
        finally:
            for chunk_coi in resting:
                update = state["orders"].get(chunk_coi)
                if update:
                    await client.cancel_order(market_index=MARKET_ID, order_index=int(update["order_index"]))
            reader.cancel()
            await client.close()
            await api_client.close()

    print(f"done, filled {filled}/{TOTAL_SIZE}")


if __name__ == "__main__":
    asyncio.run(main())
