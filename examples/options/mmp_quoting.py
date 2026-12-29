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


async def main():
    setup = default_example_setup()
    if setup is None:
        return
    client, api_client, _ = setup
    options_api = lighter.OptionsApi(api_client)
    account_api = lighter.AccountApi(api_client)

    try:
        # 1. Fetch MMP scaling decimals from optionsUnderlyings
        underlyings = await options_api.options_underlyings(symbol=SYMBOL)
        u = underlyings.underlyings[0]
        delta_scale = 10 ** u.mmp_delta_decimals
        vega_scale = 10 ** u.mmp_vega_decimals
        print(
            f"Underlying {u.symbol} (system_asset_index={u.system_asset_index}): "
            f"delta_scale={delta_scale}, vega_scale={vega_scale}"
        )

        # 2. Configure MMP (NOTE: bumps mmp.version, invalidating older resting MMP quotes)
        tx, resp, err = await client.set_mmp(
            system_asset_index=u.system_asset_index,
            window_ms=5_000,
            frozen_time_ms=10_000,
            qty_limit=int(50 * delta_scale),
            net_delta_limit=int(10 * delta_scale),
            abs_delta_limit=int(25 * delta_scale),
            net_vega_limit=int(500 * vega_scale),
            abs_vega_limit=int(1000 * vega_scale),
        )
        print(f"set_mmp (enable): resp={resp} err={err}")
        if err is not None:
            raise RuntimeError(err)

        await asyncio.sleep(1.5)

        # 3. Inspect live MMP state & rolling usage
        auth_token, auth_err = client.create_auth_token_with_expiry()
        if auth_err is not None:
            raise RuntimeError(auth_err)
        mmp_state = await account_api.mmp(
            account_index=client.account_index,
            system_asset_index=u.system_asset_index,
            authorization=auth_token,
        )
        print(f"AccountApi.mmp: {mmp_state.mmp}")

        # 4. Place an MMP-protected quote (MUST be Limit + PostOnly)
        expiries = await options_api.options_expiries(symbol=SYMBOL, status="active")
        book = next(
            b
            for e in expiries.expiries
            for b in e.order_books
            if not b.stats.is_frozen and not b.stats.is_mark_stale and b.stats.mark_price and b.stats.min_price
        )
        min_p = Decimal(book.stats.min_price)
        bid_price = snap_price(min_p + tick_for_price(min_p, book), book)
        base_amount = int(SIZE * (Decimal(10) ** book.size_decimals))
        price_ticks = int(bid_price * (Decimal(10) ** book.price_decimals))
        client_order_index = int(time.time() * 1000) % 1_000_000_000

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
        print(f"create_order (is_mmp=True on {book.symbol}): resp={resp} err={err}")
        if err is not None:
            raise RuntimeError(err)

        await asyncio.sleep(1.0)

        # 5. Cancel the MMP quote
        tx, resp, err = await client.cancel_order(
            market_index=book.market_id,
            order_index=client_order_index,
        )
        print(f"cancel_order: resp={resp} err={err}")
        if err is not None:
            raise RuntimeError(err)

        # 6. Reset MMP (unfreezes early / clears rolling window without bumping version)
        tx, resp, err = await client.reset_mmp(system_asset_index=u.system_asset_index)
        print(f"reset_mmp: resp={resp} err={err}")
        if err is not None:
            raise RuntimeError(err)

        # 7. Disable MMP (window_ms=0)
        tx, resp, err = await client.set_mmp(
            system_asset_index=u.system_asset_index,
            window_ms=0,
            frozen_time_ms=0,
            qty_limit=0,
            net_delta_limit=0,
            abs_delta_limit=0,
            net_vega_limit=0,
            abs_vega_limit=0,
        )
        print(f"set_mmp (disable): resp={resp} err={err}")
        if err is not None:
            raise RuntimeError(err)
    finally:
        await client.close()
        await api_client.close()


if __name__ == "__main__":
    asyncio.run(main())
