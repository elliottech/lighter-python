import asyncio
import lighter
from examples.utils import default_example_setup

SYMBOL = "ETH"


async def main():
    setup = default_example_setup()
    if setup is None:
        return
    client, api_client, _ = setup

    try:
        u = (await lighter.OptionsApi(api_client).options_underlyings(symbol=SYMBOL)).underlyings[0]

        # Setting window_ms=0 disables MMP, clears any freeze, and invalidates resting is_mmp=True quotes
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
        print(f"set_mmp (disable {u.symbol}): {resp=} {err=}")
        if err is not None:
            raise RuntimeError(err)
    finally:
        await client.close()
        await api_client.close()


if __name__ == "__main__":
    asyncio.run(main())
