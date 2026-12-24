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
    price_scale: int
    size_scale: int
    min_base_amount: Decimal
    min_quote_amount: Decimal


def load_env(env_path: Path = BASE_DIR / ".env") -> Dict[str, str]:
    return {k: v.strip() for k, v in dotenv_values(env_path).items() if v is not None}


def load_config(
    env_path: Path = BASE_DIR / ".env",
    config_path: Path = BASE_DIR / "config.json",
) -> BotConfig:
    env = load_env(env_path)
    key_start = int(env["LIGHTER_API_KEY_START"])
    keys = [k.strip() for k in env["LIGHTER_API_PRIVATE_KEYS"].split(",") if k.strip()]
    raw = json.loads(config_path.read_text())

    return BotConfig(
        profile=lighter.get_endpoint_profile(env["LIGHTER_ENV"]),
        account_index=int(env["LIGHTER_ACCOUNT_INDEX"]),
        api_private_keys={key_start + i: key for i, key in enumerate(keys)},
        market_index=int(raw["market_index"]),
        order_size=Decimal(str(raw["order_size"])),
        spread_usd=Decimal(str(raw["spread_usd"])),
    )


async def fetch_market_meta(api_url: str, market_index: int) -> MarketMeta:
    api_client = lighter.ApiClient(configuration=lighter.Configuration(host=api_url))
    try:
        details = await lighter.OrderApi(api_client).order_book_details(market_id=market_index)
        for m in list(details.order_book_details) + list(details.spot_order_book_details):
            if m.market_id == market_index:
                return MarketMeta(
                    market_index=m.market_id,
                    symbol=m.symbol,
                    price_scale=10 ** m.price_decimals,
                    size_scale=10 ** m.size_decimals,
                    min_base_amount=Decimal(m.min_base_amount),
                    min_quote_amount=Decimal(m.min_quote_amount),
                )
        raise ValueError(f"Market {market_index} not found on {api_url}")
    finally:
        await api_client.close()
