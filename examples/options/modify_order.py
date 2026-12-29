import asyncio
from decimal import Decimal
import lighter
from examples.options.common import pick_tradeable_book, snap_price, tick_for_price
from examples.utils import default_example_setup

SYMBOL = "ETH"


async def main():
    setup = default_example_setup()
    if setup is None:
        return
    client, api_client, _ = setup
    order_api = lighter.OrderApi(api_client)

    try:
        expiries = await lighter.OptionsApi(api_client).options_expiries(symbol=SYMBOL, status="active")
        book = pick_tradeable_book(expiries.expiries)

        auth_token, auth_err = client.create_auth_token_with_expiry()
        if auth_err is not None:
            raise RuntimeError(auth_err)

        active = await order_api.account_active_orders(
            account_index=client.account_index,
            market_id=book.market_id,
            authorization=auth_token,
        )
        if not active.orders:
            print(f"No active orders on {book.symbol} (market_id={book.market_id}) to modify.")
            return

        order = active.orders[0]
        cur_price = Decimal(order.price)
        max_p = Decimal(book.stats.max_price)
        new_price = snap_price(min(cur_price + tick_for_price(cur_price, book), max_p), book)

        base_amount = int(Decimal(order.remaining_base_amount) * (Decimal(10) ** book.size_decimals))
        price_ticks = int(new_price * (Decimal(10) ** book.price_decimals))

        print(f"Modifying order {order.order_index} on {book.symbol}: {cur_price} -> {new_price}")
        tx, resp, err = await client.modify_order(
            market_index=book.market_id,
            order_index=order.order_index,
            base_amount=base_amount,
            price=price_ticks,
            trigger_price=client.NIL_TRIGGER_PRICE,
        )
        print(f"modify_order: {resp=} {err=}")
        if err is not None:
            raise RuntimeError(err)
    finally:
        await client.close()
        await api_client.close()


if __name__ == "__main__":
    asyncio.run(main())
