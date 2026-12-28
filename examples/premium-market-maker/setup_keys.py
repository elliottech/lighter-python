import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Dict

import eth_account
import lighter

from config import BASE_DIR, load_env

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

# API key indexes registered by this script: [API_KEY_START, API_KEY_START + NUM_API_KEYS)
# Must be >= 4 for maker-only API keys (and avoids index 0 used by the web app).
API_KEY_START = 10
NUM_API_KEYS = 4


def upsert_env_values(env_path: Path, updates: Dict[str, str]) -> None:
    lines = env_path.read_text().splitlines() if env_path.exists() else []
    remaining = dict(updates)
    out = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in remaining:
                out.append(f"{key}={remaining.pop(key)}")
                continue
        out.append(line)
    for key, value in remaining.items():
        out.append(f"{key}={value}")
    fd = os.open(env_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(out) + "\n")
    os.chmod(env_path, 0o600)


async def resolve_account_index(api_client: lighter.ApiClient, eth_private_key: str) -> int:
    eth_address = eth_account.Account.from_key(eth_private_key).address
    response = await lighter.AccountApi(api_client).accounts_by_l1_address(l1_address=eth_address)
    if not response.sub_accounts:
        raise ValueError(f"No Lighter account found for L1 address {eth_address}")
    account = min(response.sub_accounts, key=lambda acc: int(acc.index))
    return int(account.index)


async def setup_keys(env_path: Path = BASE_DIR / ".env") -> None:
    env = load_env(env_path)
    env_name = env.get("LIGHTER_ENV", "")
    eth_private_key = env.get("LIGHTER_ETH_PRIVATE_KEY", "")
    if not env_name:
        raise ValueError("LIGHTER_ENV is required in .env")
    if not eth_private_key:
        raise ValueError("LIGHTER_ETH_PRIVATE_KEY is required in .env for setup")

    profile = lighter.get_endpoint_profile(env_name)
    api_client = lighter.ApiClient(configuration=lighter.Configuration(host=profile.api_url))
    try:
        account_index = await resolve_account_index(api_client, eth_private_key)
    finally:
        await api_client.close()

    log.info("Resolved account_index=%s on %s", account_index, profile.name)

    private_keys: Dict[int, str] = {}
    public_keys: Dict[int, str] = {}
    for i in range(NUM_API_KEYS):
        key_index = API_KEY_START + i
        priv, pub, err = lighter.create_api_key()
        if err is not None:
            raise RuntimeError(f"create_api_key failed for index {key_index}: {err}")
        private_keys[key_index] = priv
        public_keys[key_index] = pub

    tx_client = lighter.SignerClient(
        url=profile.api_url,
        account_index=account_index,
        api_private_keys=private_keys,
        chain_id=profile.chain_id,
    )
    try:
        for key_index, pub in public_keys.items():
            log.info("Registering API key index %s...", key_index)
            _, err = await tx_client.change_api_key(
                eth_private_key=eth_private_key,
                new_pubkey=pub,
                api_key_index=key_index,
            )
            if err is not None:
                raise RuntimeError(f"change_api_key failed for index {key_index}: {err}")

        log.info("Waiting 10s for key registration to settle...")
        await asyncio.sleep(10)

        err = tx_client.check_client()
        if err is not None:
            raise RuntimeError(f"check_client failed after setup: {err}")

        # Mark the registered keys as maker-only (replaces the account's full maker-only list;
        # rate-limited to once per hour; requires a Premium+ account when sending txs).
        key_indexes = list(range(API_KEY_START, API_KEY_START + NUM_API_KEYS))
        auth_token, err = tx_client.create_auth_token_with_expiry(api_key_index=API_KEY_START)
        if err is not None:
            raise RuntimeError(f"create_auth_token failed: {err}")
        await lighter.AccountApi(tx_client.api_client).set_maker_only_api_keys(
            account_index=account_index,
            api_key_indexes=json.dumps(key_indexes),
            authorization=auth_token,
        )
        log.info("Marked API keys %s as maker-only", key_indexes)
    finally:
        await tx_client.close()

    ordered_keys = [private_keys[API_KEY_START + i] for i in range(NUM_API_KEYS)]
    upsert_env_values(
        env_path,
        {
            "LIGHTER_ACCOUNT_INDEX": str(account_index),
            "LIGHTER_API_KEY_START": str(API_KEY_START),
            "LIGHTER_API_PRIVATE_KEYS": ",".join(ordered_keys),
        },
    )
    log.info(
        "Registered %d API keys (indexes %d..%d) and updated %s. "
        "You can now remove LIGHTER_ETH_PRIVATE_KEY from .env.",
        NUM_API_KEYS,
        API_KEY_START,
        API_KEY_START + NUM_API_KEYS - 1,
        env_path,
    )


if __name__ == "__main__":
    asyncio.run(setup_keys())
