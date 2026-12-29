import asyncio
from decimal import Decimal
import time
import lighter
from examples.options.common import passive_bid_price, pick_tradeable_book
from examples.utils import default_example_setup

SYMBOL = "ETH"
SIZE = Decimal("0.1")


async def main():
    setup = default_example_setup()
    if setup is None:
        return
    client, api_client, _ = setup

    try:
        expiries = await lighter.OptionsApi(api_client).options_expiries(symbol=SYMBOL, status="active")
        book = pick_tradeable_book(expiries.expiries)
        bid_price = passive_bid_price(book)

        base_amount = int(SIZE * (Decimal(10) ** book.size_decimals))
        price_ticks = int(bid_price * (Decimal(10) ** book.price_decimals))
        client_order_index = int(time.time() * 1000) % 1_000_000_000

        # MMP quotes MUST be Limit + PostOnly and require MMP to be enabled first (see set_mmp.py)
        print(f"Placing MMP PostOnly bid on {book.symbol} (market_id={book.market_id}) @ {bid_price}")
        tx, resp, err = await client.create_order(
            market_index=book.market_id,
            client_order_index=client_order_index,
            base_amount=base_amount,
            price=price_ticks,
            is_ask=False,
            order_type=client.ORDER_TYPE_LIMIT,
            time_in_force=client.ORDER_TIME_IN_FORCE_POST_ONLY,
            is_mmp=True,
        )
        print(f"create_order (is_mmp=True): {resp=} {err=}")
        if err is not None:
            raise RuntimeError(err)
    finally:
        await client.close()
        await api_client.close()


if __name__ == "__main__":
    asyncio.run(main())
