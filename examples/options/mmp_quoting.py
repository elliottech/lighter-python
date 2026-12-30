import asyncio
import time
import lighter
from examples.utils import default_example_setup

SYMBOL = "ETH"
SIZE = 0.1


async def main():
    client, api_client, _ = default_example_setup()
    options_api = lighter.OptionsApi(api_client)
    account_api = lighter.AccountApi(api_client)

    try:
        # 1. Fetch MMP scaling decimals from optionsUnderlyings
        u = (await options_api.options_underlyings(symbol=SYMBOL)).underlyings[0]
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
            net_vega_limit=int(50 * vega_scale),
            abs_vega_limit=int(100 * vega_scale),
        )
        print(f"set_mmp (enable): {resp=} {err=}")
        if err is not None:
            raise Exception(err)

        await asyncio.sleep(1.5)

        # 3. Inspect live MMP state & rolling usage
        auth_token, auth_err = client.create_auth_token_with_expiry()
        if auth_err is not None:
            raise Exception(auth_err)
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
            if not b.stats.is_frozen and not b.stats.is_mark_stale and b.stats.mark_price
        )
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
            time_in_force=client.ORDER_TIME_IN_FORCE_POST_ONLY,
            is_mmp=True,
        )
        print(f"create_order (is_mmp=True on {book.symbol}): {resp=} {err=}")
        if err is not None:
            raise Exception(err)

        await asyncio.sleep(1.0)

        # 5. Cancel the MMP quote
        tx, resp, err = await client.cancel_order(
            market_index=book.market_id,
            order_index=client_order_index,
        )
        print(f"cancel_order: {resp=} {err=}")
        if err is not None:
            raise Exception(err)

        # 6. Reset MMP (unfreezes early / clears rolling window without bumping version)
        tx, resp, err = await client.reset_mmp(system_asset_index=u.system_asset_index)
        print(f"reset_mmp: {resp=} {err=}")
        if err is not None:
            raise Exception(err)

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
        print(f"set_mmp (disable): {resp=} {err=}")
        if err is not None:
            raise Exception(err)
    finally:
        await client.close()
        await api_client.close()


if __name__ == "__main__":
    asyncio.run(main())
