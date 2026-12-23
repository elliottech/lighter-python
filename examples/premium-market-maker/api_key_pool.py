import asyncio
from dataclasses import dataclass
import logging
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import lighter
from lighter.models import RespSendTx
from lighter.nonce_manager import NonceManagerType

log = logging.getLogger(__name__)

SKIP_NONCE_ON = 1


@dataclass
class ApiKey:
    index: int
    last_nonce: int = 0

    def next_nonce(self) -> int:
        ts = int(time.time() * 1000)
        self.last_nonce = max(ts, self.last_nonce + 1)
        return self.last_nonce


class ApiKeyPool:
    """Pool of maker-only API keys, each with its own monotonic timestamp nonce."""

    def __init__(
        self,
        profile: lighter.EndpointProfile,
        account_index: int,
        api_private_keys: Dict[int, str],
    ):
        self.profile = profile
        self.account_index = account_index
        self.key_indexes: List[int] = sorted(api_private_keys.keys())
        self.signer = lighter.SignerClient(
            url=profile.api_url,
            account_index=account_index,
            api_private_keys=dict(api_private_keys),
            nonce_management_type=NonceManagerType.NONE,
            chain_id=profile.chain_id,
        )
        self._free: asyncio.Queue[ApiKey] = asyncio.Queue()
        for idx in self.key_indexes:
            self._free.put_nowait(ApiKey(index=idx))

    def verify_keys(self) -> None:
        err = self.signer.check_client()
        if err is not None:
            raise RuntimeError(f"API key verification failed: {err}")
        log.info("Verified %d API key(s) against %s", len(self.key_indexes), self.profile.name)

    async def close(self) -> None:
        await self.signer.close()

    def create_auth_token(self, ttl_seconds: int = 3600) -> str:
        token, err = self.signer.create_auth_token_with_expiry(
            deadline=ttl_seconds,
            api_key_index=self.key_indexes[0],
        )
        if err is not None:
            raise RuntimeError(f"create_auth_token failed: {err}")
        return token

    async def send(
        self,
        sign_fn: Callable[..., Tuple[Any, Any, Any, Optional[str]]],
        **kwargs: Any,
    ) -> RespSendTx:
        key = await self._free.get()
        try:
            nonce = key.next_nonce()
            tx_type, tx_info, _, err = sign_fn(
                **kwargs,
                api_key_index=key.index,
                nonce=nonce,
                skip_nonce=SKIP_NONCE_ON,
            )
            if err is not None:
                raise RuntimeError(f"signing failed on key {key.index}: {err}")
        finally:
            self._free.put_nowait(key)
        return await self.signer.send_tx(tx_type=tx_type, tx_info=tx_info)
