"""
Advanced TWAP.

Splits TOTAL_SIZE into SLICE_COUNT orders sent over time, with random size and
interval so the flow is harder to detect. Each slice is sent as:
  - "aggressive": market order, at most MAX_SLIPPAGE_PCT through the book
  - "neutral":    limit order at the mid price
  - "passive":    limit order at the best bid (buy) / best ask (sell)
A slice is skipped when its price is outside MIN_PRICE / MAX_PRICE.
"""

import asyncio
import random
import time

from examples.strategies.common import (
    ORDER_EXPIRY_MS,
    STRATEGY_TWAP,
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
TOTAL_SIZE = 0.5
SLICE_COUNT = 5
INTERVAL_S = 15.0
INTERVAL_JITTER = 0.4  # +/- 40%
SIZE_JITTER = 0.3  # +/- 30%
EXECUTION_STYLE = "aggressive"  # "passive" | "neutral" | "aggressive"
MAX_SLIPPAGE_PCT = 1.0
MAX_INDEX_DISTANCE_PCT = 3.0  # never trade further than this from the index price
MIN_PRICE = None
MAX_PRICE = None
REDUCE_ONLY = False


def slice_price(state, price_decimals):
    bid, ask, index_price = state["best_bid"], state["best_ask"], state["index_price"]
    if bid is None or ask is None or index_price is None:
        return None
    if EXECUTION_STYLE == "passive":
        price = ask if IS_ASK else bid
    elif EXECUTION_STYLE == "neutral":
        price = (bid + ask) / 2
    else:
        price = bid * (1 - MAX_SLIPPAGE_PCT / 100) if IS_ASK else ask * (1 + MAX_SLIPPAGE_PCT / 100)
    price = round_price(cap_at_index(price, index_price, MAX_INDEX_DISTANCE_PCT, IS_ASK), price_decimals, IS_ASK)
    if (MIN_PRICE is not None and price < MIN_PRICE) or (MAX_PRICE is not None and price > MAX_PRICE):
        return None
    return price


async def main():
    client, api_client, ws_connect = setup()
    size_decimals, price_decimals, min_base_amount, is_spot = await load_market(api_client, MARKET_ID)
    fees = await get_lighter_integrator_fees(client, api_client, is_spot)
    is_limit = EXECUTION_STYLE != "aggressive"

    weights = [1 + random.uniform(-SIZE_JITTER, SIZE_JITTER) for _ in range(SLICE_COUNT)]
    state = new_state()
    left = TOTAL_SIZE

    async with ws_connect as ws:
        reader = asyncio.create_task(stream(ws, client, MARKET_ID, is_spot, state))
        try:
            for i in range(SLICE_COUNT):
                await asyncio.sleep(INTERVAL_S * (1 + random.uniform(-INTERVAL_JITTER, INTERVAL_JITTER)) if i else 2)

                # the last slice takes whatever is left
                size = left if i == SLICE_COUNT - 1 else min(left, TOTAL_SIZE * weights[i] / sum(weights))
                size = round(size, size_decimals)
                price = slice_price(state, price_decimals)
                if price is None or size < min_base_amount:
                    print(f"slice {i + 1}/{SLICE_COUNT} skipped size={size} price={price}")
                    continue

                _, _, err = await client.create_order(
                    market_index=MARKET_ID,
                    client_order_index=next_client_order_index(STRATEGY_TWAP),
                    base_amount=to_units(size, size_decimals),
                    price=to_units(price, price_decimals),
                    is_ask=IS_ASK,
                    order_type=client.ORDER_TYPE_LIMIT if is_limit else client.ORDER_TYPE_MARKET,
                    time_in_force=(
                        client.ORDER_TIME_IN_FORCE_GOOD_TILL_TIME
                        if is_limit
                        else client.ORDER_TIME_IN_FORCE_IMMEDIATE_OR_CANCEL
                    ),
                    reduce_only=REDUCE_ONLY,
                    order_expiry=int(time.time() * 1000) + ORDER_EXPIRY_MS if is_limit else client.DEFAULT_IOC_EXPIRY,
                    **fees,
                )
                print(f"slice {i + 1}/{SLICE_COUNT} size={size} price={price} err={err}")
                if err is None:
                    left = round(left - size, size_decimals)
        finally:
            reader.cancel()
            await client.close()
            await api_client.close()


if __name__ == "__main__":
    asyncio.run(main())
