import asyncio
import time
import lighter
from examples.utils import default_example_setup

SYMBOL = "ETH"
SIZE = 0.1


async def main():
    client, api_client, _ = default_example_setup()

    # Discover an active option book with a fresh oracle mark price
    expiries = await lighter.OptionsApi(api_client).options_expiries(symbol=SYMBOL, status="active")
    book = next(
        b
        for e in expiries.expiries
        for b in e.order_books
        if not b.stats.is_frozen and not b.stats.is_mark_stale and b.stats.mark_price
    )
    print(f"{book.symbol} market_id={book.market_id} mark={book.stats.mark_price} band=[{book.stats.min_price}, {book.stats.max_price}]")

    # Whole-dollar price near mark_price (fits tick_size / tick_size_steps and [min_price, max_price])
    base_amount = int(SIZE * 10**book.size_decimals)
    price = max(1, round(float(book.stats.mark_price))) * 10**book.price_decimals
    client_order_index = int(time.time() * 1000) % 1_000_000_000

    tx, resp, err = await client.create_order(
        market_index=book.market_id,
        client_order_index=client_order_index,
        base_amount=base_amount,
        price=price,
        is_ask=False,
        order_type=client.ORDER_TYPE_LIMIT,
        time_in_force=client.ORDER_TIME_IN_FORCE_GOOD_TILL_TIME,
        reduce_only=False,
    )
    print(f"Create Order {tx=} {resp=} {err=}")
    if err is not None:
        raise Exception(err)

    await client.close()
    await api_client.close()


if __name__ == "__main__":
    asyncio.run(main())
