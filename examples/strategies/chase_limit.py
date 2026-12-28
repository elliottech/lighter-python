"""
Chase limit order.

Keeps one post-only limit order at the best bid (buy) or best ask (sell) and
moves it with modify_order every REPRICE_INTERVAL_S until TOTAL_SIZE is filled.
The order is canceled when the script stops.
"""

import asyncio
import time
from typing import Any, Dict, Optional

from examples.strategies.common import (
    ORDER_EXPIRY_MS,
    RESTING_STATUSES,
    STRATEGY_CHASE,
    cap_at_index,
    get_lighter_integrator_fees,
    load_market,
    new_state,
    next_client_order_index,
    round_price,
    setup,
    stream,
    to_units,
)

MARKET_ID = 0
IS_ASK = False  # False = buy, True = sell
TOTAL_SIZE = 0.2
MAX_INDEX_DISTANCE_PCT = 3.0  # never chase further than this from the index price
REPRICE_INTERVAL_S = 5.0
REDUCE_ONLY = False


async def main():
    client, api_client, ws_connect = setup()
    size_decimals, price_decimals, min_base_amount, is_spot = await load_market(api_client, MARKET_ID)
    fees = await get_lighter_integrator_fees(client, api_client, is_spot)

    state = new_state()
    filled = 0.0  # filled by orders that are already done
    order: Optional[Dict[str, Any]] = None  # the working order: {"coi", "size", "price"}
    order_index = None

    async with ws_connect as ws:
        reader = asyncio.create_task(stream(ws, client, MARKET_ID, is_spot, state))
        try:
            while True:
                await asyncio.sleep(REPRICE_INTERVAL_S if order else 0.2)

                update = state["orders"].get(order["coi"]) if order else None
                if update:
                    order_index = int(update["order_index"])
                    if update["status"] not in RESTING_STATUSES:
                        filled += float(update["filled_base_amount"])
                        order, order_index = None, None

                best = state["best_ask"] if IS_ASK else state["best_bid"]
                if best is None or state["index_price"] is None:
                    continue
                price = round_price(
                    cap_at_index(best, state["index_price"], MAX_INDEX_DISTANCE_PCT, IS_ASK),
                    price_decimals,
                    IS_ASK,
                )

                if order is None:
                    size = round(TOTAL_SIZE - filled, size_decimals)
                    if size < min_base_amount:
                        break
                    coi = next_client_order_index(STRATEGY_CHASE)
                    _, _, err = await client.create_order(
                        market_index=MARKET_ID,
                        client_order_index=coi,
                        base_amount=to_units(size, size_decimals),
                        price=to_units(price, price_decimals),
                        is_ask=IS_ASK,
                        order_type=client.ORDER_TYPE_LIMIT,
                        time_in_force=client.ORDER_TIME_IN_FORCE_POST_ONLY,
                        reduce_only=REDUCE_ONLY,
                        order_expiry=int(time.time() * 1000) + ORDER_EXPIRY_MS,
                        **fees,
                    )
                    print(f"create size={size} price={price} err={err}")
                    if err is None:
                        order = {"coi": coi, "size": size, "price": price}
                elif order_index is not None and price != order["price"]:
                    _, _, err = await client.modify_order(
                        market_index=MARKET_ID,
                        order_index=order_index,
                        base_amount=to_units(order["size"], size_decimals),
                        price=to_units(price, price_decimals),
                        **fees,
                    )
                    print(f"modify price={price} err={err}")
                    if err is None:
                        order["price"] = price
        finally:
            if order_index is not None:
                await client.cancel_order(market_index=MARKET_ID, order_index=order_index)
            reader.cancel()
            await client.close()
            await api_client.close()

    print(f"done, filled {filled}/{TOTAL_SIZE}")


if __name__ == "__main__":
    asyncio.run(main())
