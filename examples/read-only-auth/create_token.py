import asyncio, time, lighter
from examples.utils import default_example_setup

async def main():
    client, api_client, _ = default_example_setup()
    auth_token, err = client.create_auth_token_with_expiry()
    assert err is None

    # the returned token is only shown once
    resp = await lighter.AccountApi(api_client).tokens_create(
        name="read-only-example",
        account_index=client.account_index,
        expiry=int(time.time()) + 30 * 24 * 3600,  # 5 minutes to 10 years ahead
        sub_account_access=True,  # a master account's token also covers its sub-accounts
        scopes="read.*",
        authorization=auth_token,
    )
    print(f"token_id={resp.token_id} token={resp.api_token}")

    await client.close()
    await api_client.close()

if __name__ == "__main__":
    asyncio.run(main())
