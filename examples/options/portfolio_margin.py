import asyncio
import lighter
from examples.utils import default_example_setup


async def main():
    client, api_client, _ = default_example_setup()
    account_api = lighter.AccountApi(api_client)

    try:
        # 1. Switch to Portfolio Margin (account_trading_mode = 2)
        tx, resp, err = await client.update_account_config(
            account_trading_mode=client.ACCOUNT_TRADING_MODE_UNIFIED_PORTFOLIO,
        )
        print(f"update_account_config(mode=2): {resp=} {err=}")
        if err is not None:
            raise Exception(err)

        await asyncio.sleep(1.5)
        acc = (await account_api.account(by="index", value=str(client.account_index))).accounts[0]
        print(
            f"Verified mode={acc.account_trading_mode}, "
            f"available_order_balance={acc.available_order_balance}, "
            f"portfolio_risk={acc.portfolio_risk}"
        )

        # 2. Switch back to normal Unified Standard Margin (account_trading_mode = 1)
        tx, resp, err = await client.update_account_config(
            account_trading_mode=client.ACCOUNT_TRADING_MODE_UNIFIED,
        )
        print(f"update_account_config(mode=1): {resp=} {err=}")
        if err is not None:
            raise Exception(err)
    finally:
        await client.close()
        await api_client.close()


if __name__ == "__main__":
    asyncio.run(main())
