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
        preview = await options_api.trading_mode_preview(
            account_index=client.account_index,
            target_mode=client.ACCOUNT_TRADING_MODE_UNIFIED_PORTFOLIO,
        )
        if preview.blockers:
            print(f"Cannot switch to Portfolio Margin yet; blockers={preview.blockers}")
            return

        tx, resp, err = await client.update_account_config(
            account_trading_mode=client.ACCOUNT_TRADING_MODE_UNIFIED_PORTFOLIO,
        )
        print(f"update_account_config(mode=2): {resp=} {err=}")
        if err is not None:
            raise RuntimeError(err)

        await asyncio.sleep(1.5)
        acc = (await account_api.account(by="index", value=str(client.account_index))).accounts[0]
        print(
            f"Verified mode={acc.account_trading_mode}, "
            f"available_order_balance={acc.available_order_balance}, "
            f"portfolio_risk={acc.portfolio_risk}"
        )
    finally:
        await client.close()
        await api_client.close()


if __name__ == "__main__":
    asyncio.run(main())
