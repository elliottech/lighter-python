from dataclasses import dataclass
from decimal import Decimal
import json
from pathlib import Path
from typing import Dict

from dotenv import dotenv_values
import lighter

BASE_DIR = Path(__file__).resolve().parent


@dataclass(frozen=True)
class BotConfig:
    profile: lighter.EndpointProfile
    account_index: int
    api_private_keys: Dict[int, str]
    market_index: int
    order_size: Decimal
    spread_usd: Decimal


@dataclass(frozen=True)
class MarketMeta:
    market_index: int
    symbol: str
    price_decimals: int
    size_decimals: int
    min_base_amount: Decimal
    min_quote_amount: Decimal

    @property
    def price_scale(self) -> int:
        return 10 ** self.price_decimals

    @property
    def size_scale(self) -> int:
        return 10 ** self.size_decimals


def load_env(env_path: Path = BASE_DIR / ".env") -> Dict[str, str]:
    if not env_path.exists():
        raise FileNotFoundError(f"Missing {env_path}. Copy .env.example to .env and run setup_keys.py.")
    return {k: v.strip() for k, v in dotenv_values(env_path).items() if v is not None}


def load_config(
    env_path: Path = BASE_DIR / ".env",
    config_path: Path = BASE_DIR / "config.json",
) -> BotConfig:
    env = load_env(env_path)

    env_name = env.get("LIGHTER_ENV", "")
    if not env_name:
        raise ValueError("LIGHTER_ENV is required in .env (e.g. testnet)")
    profile = lighter.get_endpoint_profile(env_name)

    account_raw = env.get("LIGHTER_ACCOUNT_INDEX", "")
    start_raw = env.get("LIGHTER_API_KEY_START", "")
    keys_raw = env.get("LIGHTER_API_PRIVATE_KEYS", "")
    if not account_raw or not start_raw or not keys_raw:
        raise ValueError("Missing API key settings in .env. Run setup_keys.py first.")

    account_index = int(account_raw)
    key_start = int(start_raw)
    keys = [k.strip() for k in keys_raw.split(",") if k.strip()]
    if not keys:
        raise ValueError("LIGHTER_API_PRIVATE_KEYS is empty")
    api_private_keys = {key_start + i: key for i, key in enumerate(keys)}

    if not config_path.exists():
        raise FileNotFoundError(f"Missing {config_path}. Copy config.example.json to config.json.")
    raw = json.loads(config_path.read_text())

    order_size = Decimal(str(raw["order_size"]))
    spread_usd = Decimal(str(raw["spread_usd"]))
    if order_size <= 0:
        raise ValueError("order_size must be positive")
    if spread_usd <= 0:
        raise ValueError("spread_usd must be positive")

    return BotConfig(
        profile=profile,
        account_index=account_index,
        api_private_keys=api_private_keys,
        market_index=int(raw["market_index"]),
        order_size=order_size,
        spread_usd=spread_usd,
    )


async def fetch_market_meta(api_url: str, market_index: int) -> MarketMeta:
    api_client = lighter.ApiClient(configuration=lighter.Configuration(host=api_url))
    try:
        details = await lighter.OrderApi(api_client).order_book_details(market_id=market_index)
        candidates = list(details.order_book_details) + list(details.spot_order_book_details)
        for market in candidates:
            if market.market_id == market_index:
                return MarketMeta(
                    market_index=market.market_id,
                    symbol=market.symbol,
                    price_decimals=market.price_decimals,
                    size_decimals=market.size_decimals,
                    min_base_amount=Decimal(market.min_base_amount),
                    min_quote_amount=Decimal(market.min_quote_amount),
                )
        raise ValueError(f"Market {market_index} not found on {api_url}")
    finally:
        await api_client.close()
