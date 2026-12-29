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

    # MMP quotes MUST be Limit + PostOnly and require MMP to be enabled first (see set_mmp.py)
    tx, resp, err = await client.create_order(
        market_index=book.market_id,
        client_order_index=client_order_index,
        base_amount=base_amount,
        price=price,
        is_ask=False,
        order_type=client.ORDER_TYPE_LIMIT,
        time_in_force=client.ORDER_TIME_IN_FORCE_POST_ONLY,
        is_mmp=True,
    )
    print(f"Create MMP Quote {tx=} {resp=} {err=}")
    if err is not None:
        raise Exception(err)

    await client.close()
    await api_client.close()


if __name__ == "__main__":
    asyncio.run(main())
