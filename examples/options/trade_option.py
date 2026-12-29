import asyncio
from decimal import Decimal, ROUND_DOWN
import time
import lighter
from examples.utils import default_example_setup

SYMBOL = "ETH"
SIZE = Decimal("0.1")


def tick_for_price(price: Decimal, book) -> Decimal:
    tick = Decimal(book.tick_size)
    for step in sorted(book.tick_size_steps or [], key=lambda s: Decimal(s.above_price)):
        if price > Decimal(step.above_price):
            tick = Decimal(step.tick_size)
    return tick


def snap_price(price: Decimal, book) -> Decimal:
    tick = tick_for_price(price, book)
    return (price / tick).to_integral_value(rounding=ROUND_DOWN) * tick


def pick_tradeable_book(expiries):
    for exp in expiries:
        for book in exp.order_books:
            s = book.stats
            if not s.is_frozen and not s.is_mark_stale and s.mark_price and s.min_price and s.max_price:
                return book
    raise RuntimeError("No active, unfrozen option book with a fresh mark price found")


async def main():
    setup = default_example_setup()
    if setup is None:
        return
    client, api_client, _ = setup
    options_api = lighter.OptionsApi(api_client)
    order_api = lighter.OrderApi(api_client)
    account_api = lighter.AccountApi(api_client)

    try:
        expiries = await options_api.options_expiries(symbol=SYMBOL, status="active")
        book = pick_tradeable_book(expiries.expiries)
        s = book.stats

        # Quote a passive bid slightly above min_price (snapped to tick_size / tick_size_steps)
        min_p = Decimal(s.min_price)
        max_p = Decimal(s.max_price)
        mark_p = Decimal(s.mark_price)
        raw_bid = min(mark_p * Decimal("0.8"), max_p)
        if raw_bid < min_p:
            raw_bid = min_p
        bid_price = snap_price(raw_bid, book)
        if bid_price < min_p:
            bid_price = snap_price(min_p + tick_for_price(min_p, book), book)

        price_scale = Decimal(10) ** book.price_decimals
        size_scale = Decimal(10) ** book.size_decimals
        base_amount = int(SIZE * size_scale)
        price_ticks = int(bid_price * price_scale)
        client_order_index = int(time.time() * 1000) % 1_000_000_000

        print(
            f"Trading {book.symbol} (market_id={book.market_id}): "
            f"mark={s.mark_price} band=[{s.min_price}, {s.max_price}] bid={bid_price} ({price_ticks} ticks)"
        )

        # 1. Place Limit GTT order
        tx, resp, err = await client.create_order(
            market_index=book.market_id,
            client_order_index=client_order_index,
            base_amount=base_amount,
            price=price_ticks,
            is_ask=False,
            order_type=client.ORDER_TYPE_LIMIT,
            time_in_force=client.ORDER_TIME_IN_FORCE_GOOD_TILL_TIME,
            reduce_only=False,
        )
        print(f"create_order: resp={resp} err={err}")
        if err is not None:
            raise RuntimeError(err)

        await asyncio.sleep(1.5)

        # 2. Check active orders
        auth_token, auth_err = client.create_auth_token_with_expiry()
        if auth_err is not None:
            raise RuntimeError(auth_err)
        active = await order_api.account_active_orders(
            account_index=client.account_index,
            market_id=book.market_id,
            authorization=auth_token,
        )
        print(f"account_active_orders: {len(active.orders)} order(s)")

        # 3. Modify order price by +1 stepped tick (staying inside [min_price, max_price])
        step = tick_for_price(bid_price, book)
        new_bid = snap_price(min(bid_price + step, max_p), book)
        new_price_ticks = int(new_bid * price_scale)
        if new_price_ticks != price_ticks and active.orders:
            tx, resp, err = await client.modify_order(
                market_index=book.market_id,
                order_index=active.orders[0].order_index,
                base_amount=base_amount,
                price=new_price_ticks,
                trigger_price=client.NIL_TRIGGER_PRICE,
            )
            print(f"modify_order: resp={resp} err={err}")
            if err is not None:
                raise RuntimeError(err)
            await asyncio.sleep(1.0)

        # 4. Cancel order by client_order_index
        tx, resp, err = await client.cancel_order(
            market_index=book.market_id,
            order_index=client_order_index,
        )
        print(f"cancel_order: resp={resp} err={err}")
        if err is not None:
            raise RuntimeError(err)

        # 5. Place another order and cancel via cancel_all_orders
        tx, resp, err = await client.create_order(
            market_index=book.market_id,
            client_order_index=client_order_index + 1,
            base_amount=base_amount,
            price=price_ticks,
            is_ask=False,
            order_type=client.ORDER_TYPE_LIMIT,
            time_in_force=client.ORDER_TIME_IN_FORCE_GOOD_TILL_TIME,
            reduce_only=False,
        )
        if err is not None:
            raise RuntimeError(err)
        await asyncio.sleep(1.0)

        tx, resp, err = await client.cancel_all_orders(
            time_in_force=client.CANCEL_ALL_TIF_IMMEDIATE,
            timestamp_ms=0,
        )
        print(f"cancel_all_orders: resp={resp} err={err}")
        if err is not None:
            raise RuntimeError(err)

        # 6. Inspect account options positions, margin, and available_order_balance
        acc_resp = await account_api.account(by="index", value=str(client.account_index))
        acc = acc_resp.accounts[0]
        print(
            f"Account {acc.account_index}: mode={acc.account_trading_mode} "
            f"available_order_balance={acc.available_order_balance} "
            f"options_positions={len(acc.options_positions or [])} "
            f"options_margin={acc.options_margin}"
        )
    finally:
        await client.close()
        await api_client.close()


if __name__ == "__main__":
    asyncio.run(main())
