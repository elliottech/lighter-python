import asyncio
import lighter
from examples.utils import default_example_setup

SYMBOL = "ETH"


async def main():
    setup = default_example_setup()
    if setup is None:
        return
    client, api_client, _ = setup
    options_api = lighter.OptionsApi(api_client)
    account_api = lighter.AccountApi(api_client)

    try:
        u = (await options_api.options_underlyings(symbol=SYMBOL)).underlyings[0]
        delta_scale = 10 ** u.mmp_delta_decimals
        vega_scale = 10 ** u.mmp_vega_decimals

        # Configure MMP (NOTE: bumps mmp.version, invalidating older resting MMP quotes)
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
        print(f"set_mmp: {resp=} {err=}")
        if err is not None:
            raise RuntimeError(err)

        await asyncio.sleep(1.5)

        auth_token, auth_err = client.create_auth_token_with_expiry()
        if auth_err is not None:
            raise RuntimeError(auth_err)
        mmp_state = await account_api.mmp(
            account_index=client.account_index,
            system_asset_index=u.system_asset_index,
            authorization=auth_token,
        )
        print(f"AccountApi.mmp: {mmp_state.mmp}")
    finally:
        await client.close()
        await api_client.close()


if __name__ == "__main__":
    asyncio.run(main())
