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
        # 1. Preview switching to Portfolio Margin (account_trading_mode = 2)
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

        # 2. Inspect portfolio shock scenarios (works in any trading mode)
        scenarios = await options_api.portfolio_scenarios(account_index=client.account_index)
        print(f"portfolio_scenarios: {len(scenarios.assets or [])} asset group(s)")
        for asset in scenarios.assets or []:
            print(
                f"  {asset.symbol} (system_asset_index={asset.system_asset_index}): "
                f"worst_loss={asset.worst_loss} source={asset.worst_loss_source} "
                f"scenarios={len(asset.scenarios or [])}"
            )

        # 3. Switch to Portfolio Margin if no blockers
        if not preview.blockers and acc.account_trading_mode != client.ACCOUNT_TRADING_MODE_UNIFIED_PORTFOLIO:
            tx, resp, err = await client.update_account_config(
                account_trading_mode=client.ACCOUNT_TRADING_MODE_UNIFIED_PORTFOLIO,
            )
            print(f"update_account_config(mode=2): resp={resp} err={err}")
            if err is not None:
                raise RuntimeError(err)

            await asyncio.sleep(1.5)
            acc = (await account_api.account(by="index", value=str(client.account_index))).accounts[0]
            print(
                f"Verified mode={acc.account_trading_mode}, "
                f"available_order_balance={acc.available_order_balance}, "
                f"portfolio_risk={acc.portfolio_risk}"
            )

            # 4. Preview & switch back to Unified Standard Margin (mode = 1)
            back_preview = await options_api.trading_mode_preview(
                account_index=client.account_index,
                target_mode=client.ACCOUNT_TRADING_MODE_UNIFIED,
            )
            print(f"trading_mode_preview(target=1): blockers={back_preview.blockers}")
            if not back_preview.blockers:
                tx, resp, err = await client.update_account_config(
                    account_trading_mode=client.ACCOUNT_TRADING_MODE_UNIFIED,
                )
                print(f"update_account_config(mode=1): resp={resp} err={err}")
                if err is not None:
                    raise RuntimeError(err)
    finally:
        await client.close()
        await api_client.close()


if __name__ == "__main__":
    asyncio.run(main())
