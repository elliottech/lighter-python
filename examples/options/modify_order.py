import asyncio
import time
import lighter
from examples.utils import default_example_setup

SYMBOL = "ETH"
SIZE = 0.1


async def main():
    client, api_client, _ = default_example_setup()

    expiries = await lighter.OptionsApi(api_client).options_expiries(symbol=SYMBOL, status="active")
    book = next(
        b
        for e in expiries.expiries
        for b in e.order_books
        if not b.stats.is_frozen and not b.stats.is_mark_stale and b.stats.mark_price
    )
    print(f"{book.symbol} market_id={book.market_id} mark={book.stats.mark_price}")

    base_amount = int(SIZE * 10**book.size_decimals)
    price = max(1, round(float(book.stats.mark_price))) * 10**book.price_decimals
    client_order_index = int(time.time() * 1000) % 1_000_000_000

    # 1. Create order
    api_key_index, nonce = client.nonce_manager.next_nonce()
    tx, resp, err = await client.create_order(
        market_index=book.market_id,
        client_order_index=client_order_index,
        base_amount=base_amount,
        price=price,
        is_ask=False,
        order_type=client.ORDER_TYPE_LIMIT,
        time_in_force=client.ORDER_TIME_IN_FORCE_GOOD_TILL_TIME,
        reduce_only=False,
        nonce=nonce,
        api_key_index=api_key_index,
    )
    print(f"Create Order {tx=} {resp=} {err=}")
    if err is not None:
        raise Exception(err)

    # 2. Modify order price by +$1 (same API key so it executes right after create)
    api_key_index, nonce = client.nonce_manager.next_nonce(api_key_index)
    tx, resp, err = await client.modify_order(
        market_index=book.market_id,
        order_index=client_order_index,
        base_amount=base_amount,
        price=price + 10**book.price_decimals,
        trigger_price=client.NIL_TRIGGER_PRICE,
        nonce=nonce,
        api_key_index=api_key_index,
    )
    print(f"Modify Order {tx=} {resp=} {err=}")
    if err is not None:
        raise Exception(err)

    await client.close()
    await api_client.close()


if __name__ == "__main__":
    asyncio.run(main())
