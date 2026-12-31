"""Account tier, pool detection, and integrator fee management.

1:1 Python port of `worker/workerAccountFees.ts`, extended with optional custom
partner `IntegratorConfig` overrides for all account tiers (including Plus/Premium).
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Callable, Optional

import lighter

from .types import IntegratorConfig

LIGHTER_INTEGRATOR_FEE_TICKS = 100  # 1 bp (0.01% = 100 / 1_000_000)
ACCOUNT_LIMITS_REFRESH_S = 5 * 60.0
POOL_ACCOUNT_TYPES = {2, 3}  # PublicPool, InsuranceFund

ZERO_FEES = IntegratorConfig(
    integrator_account_index=0,
    integrator_taker_fee=0,
    integrator_maker_fee=0,
)


async def fetch_account_record(
    api_client: lighter.ApiClient,
    account_index: int,
) -> Any:
    resp = await lighter.AccountApi(api_client).account(by="index", value=str(account_index))
    for entry in getattr(resp, "accounts", None) or []:
        if int(getattr(entry, "index", -1)) == account_index:
            return entry
    raise RuntimeError(f"Account {account_index} was not found")


def is_pool_account_record(account: Any) -> bool:
    return getattr(account, "account_type", None) in POOL_ACCOUNT_TYPES


def ensure_integrator_approved(
    account: Any,
    fees: IntegratorConfig,
    is_spot: bool,
) -> None:
    collector = fees.integrator_account_index
    if collector <= 0:
        return
    now_ms = int(time.time() * 1000)
    for approved in getattr(account, "approved_integrators", None) or []:
        max_taker = int(
            getattr(approved, "max_spot_taker_fee" if is_spot else "max_perps_taker_fee", 0) or 0
        )
        max_maker = int(
            getattr(approved, "max_spot_maker_fee" if is_spot else "max_perps_maker_fee", 0) or 0
        )
        if (
            int(getattr(approved, "account_index", 0) or 0) == collector
            and int(getattr(approved, "approval_expiry", 0) or 0) > now_ms + 24 * 3600 * 1000
            and max_taker >= fees.integrator_taker_fee
            and max_maker >= fees.integrator_maker_fee
        ):
            return
    raise RuntimeError(
        f"Integrator ({collector}) is not approved for this account. "
        "Run examples/integrator/approve.py "
        "(https://github.com/elliottech/lighter-python/blob/main/examples/integrator/approve.py) "
        "or approve in the Lighter web app once first."
    )


class AccountFeeManager:
    """Resolves integrator fees for each order and refreshes account tier every 5 min."""

    def __init__(
        self,
        api_client: lighter.ApiClient,
        account_index: int,
        is_spot: bool,
        get_auth_token: Callable[[], str],
        custom_integrator: Optional[IntegratorConfig] = None,
    ) -> None:
        self._api_client = api_client
        self._account_index = account_index
        self._is_spot = is_spot
        self._get_auth_token = get_auth_token
        self._custom_integrator = custom_integrator
        self._is_pool = False
        self._system_config: Any = None
        self._user_tier: Optional[str] = None
        self._fees: IntegratorConfig = ZERO_FEES
        self._refresh_task: Optional[asyncio.Task[None]] = None

    async def initialize(self) -> None:
        account = await fetch_account_record(self._api_client, self._account_index)
        self._is_pool = is_pool_account_record(account)

        if self._custom_integrator is not None:
            self._fees = self._custom_integrator
            ensure_integrator_approved(account, self._fees, self._is_spot)
            return

        if self._is_pool:
            self._user_tier = "premium"
            self._fees = ZERO_FEES
            return

        cfg, tier = await asyncio.gather(
            lighter.InfoApi(self._api_client).system_config(),
            self._load_user_tier(),
        )
        if not tier:
            raise RuntimeError(f"Account tier is not loaded for account {self._account_index}")
        self._system_config = cfg
        self._user_tier = tier
        self._recompute_default_fees()
        ensure_integrator_approved(account, self._fees, self._is_spot)
        self._refresh_task = asyncio.create_task(self._refresh_loop())

    async def close(self) -> None:
        if self._refresh_task is not None:
            self._refresh_task.cancel()
            await asyncio.gather(self._refresh_task, return_exceptions=True)
            self._refresh_task = None

    async def _load_user_tier(self) -> Optional[str]:
        limits = await lighter.AccountApi(self._api_client).account_limits(
            account_index=self._account_index,
            authorization=self._get_auth_token(),
        )
        tier = (getattr(limits, "user_tier", None) or "").strip().lower()
        return tier or None

    def _recompute_default_fees(self) -> None:
        cfg = self._system_config
        if cfg is None or self._is_pool:
            self._fees = ZERO_FEES
            return
        collector = int(getattr(cfg, "fee_collector_account_index", 0) or 0)
        if collector > 0 and (self._user_tier or "").lower() == "standard":
            max_taker = int(
                getattr(
                    cfg,
                    "max_integrator_spot_taker_fee"
                    if self._is_spot
                    else "max_integrator_perps_taker_fee",
                    0,
                )
                or 0
            )
            max_maker = int(
                getattr(
                    cfg,
                    "max_integrator_spot_maker_fee"
                    if self._is_spot
                    else "max_integrator_perps_maker_fee",
                    0,
                )
                or 0
            )
            self._fees = IntegratorConfig(
                integrator_account_index=collector,
                integrator_taker_fee=min(LIGHTER_INTEGRATOR_FEE_TICKS, max_taker),
                integrator_maker_fee=min(LIGHTER_INTEGRATOR_FEE_TICKS, max_maker),
            )
        else:
            self._fees = ZERO_FEES

    async def _refresh_loop(self) -> None:
        while True:
            await asyncio.sleep(ACCOUNT_LIMITS_REFRESH_S)
            try:
                cfg, tier = await asyncio.gather(
                    lighter.InfoApi(self._api_client).system_config(),
                    self._load_user_tier(),
                )
                if tier:
                    self._system_config = cfg
                    self._user_tier = tier
                    self._recompute_default_fees()
            except asyncio.CancelledError:
                raise
            except Exception:
                # Failed refresh keeps the last known tier and fees.
                pass

    def get_integrator_fees(self) -> IntegratorConfig:
        return self._fees
