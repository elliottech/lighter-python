import asyncio
import time
import lighter
from examples.utils import default_example_setup


ETH_PRIVATE_KEY = ""
APPROVAL_EXPIRY = int(time.time() * 1000) + 90 * 24 * 60 * 60 * 1000  # now + 90 days, in ms


async def main():
    client, api_client, _ = default_example_setup()

    err = client.check_client()
    if err is not None:
        print(f"CheckClient error: {err}")
        return

    cfg = await lighter.InfoApi(api_client).system_config()

    tx_info, response, err = await client.approve_integrator(
        eth_private_key=ETH_PRIVATE_KEY,
        integrator_account_index=cfg.fee_collector_account_index,
        max_perps_taker_fee=cfg.max_integrator_perps_taker_fee,
        max_perps_maker_fee=cfg.max_integrator_perps_maker_fee,
        max_spot_taker_fee=cfg.max_integrator_spot_taker_fee,
        max_spot_maker_fee=cfg.max_integrator_spot_maker_fee,
        approval_expiry=APPROVAL_EXPIRY,
    )
    print(tx_info, response, err)

    await client.close()
    await api_client.close()


if __name__ == "__main__":
    asyncio.run(main())
