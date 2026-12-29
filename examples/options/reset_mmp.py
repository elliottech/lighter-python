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

        # Unfreezes an MMP-frozen account early (or when frozen_time_ms == 0) without bumping mmp.version
        tx, resp, err = await client.reset_mmp(system_asset_index=u.system_asset_index)
        print(f"reset_mmp({u.symbol}): {resp=} {err=}")
        if err is not None:
            raise RuntimeError(err)
    finally:
        await client.close()
        await api_client.close()


if __name__ == "__main__":
    asyncio.run(main())
