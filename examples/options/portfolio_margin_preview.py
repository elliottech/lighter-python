import asyncio
import lighter
from examples.utils import default_example_setup


async def main():
    setup = default_example_setup()
    if setup is None:
        return
    client, api_client, _ = setup
    options_api = lighter.OptionsApi(api_client)
    account_api = lighter.AccountApi(api_client)

    try:
        acc = (await account_api.account(by="index", value=str(client.account_index))).accounts[0]
        preview = await options_api.trading_mode_preview(
            account_index=client.account_index,
            target_mode=client.ACCOUNT_TRADING_MODE_UNIFIED_PORTFOLIO,
        )
        print(
            f"trading_mode_preview(target={preview.target_mode}): current_mode={acc.account_trading_mode} "
            f"meets_im={preview.meets_initial_margin} blockers={preview.blockers} "
            f"available={preview.available_balance}"
        )

        scenarios = await options_api.portfolio_scenarios(account_index=client.account_index)
        print(f"portfolio_scenarios: {len(scenarios.assets or [])} asset group(s)")
        for asset in scenarios.assets or []:
            print(
                f"  {asset.symbol} (system_asset_index={asset.system_asset_index}): "
                f"worst_loss={asset.worst_loss} source={asset.worst_loss_source} "
                f"scenarios={len(asset.scenarios or [])}"
            )
    finally:
        await client.close()
        await api_client.close()


if __name__ == "__main__":
    asyncio.run(main())
