import asyncio
from dataclasses import dataclass
import logging
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import lighter
from lighter.nonce_manager import NonceManagerType

from tx_ws import TxResult, TxWs

log = logging.getLogger(__name__)

SKIP_NONCE_ON = 1


@dataclass
class ApiKey:
    index: int
    ws: TxWs
    last_nonce: int = 0

    def next_nonce(self, now_ms: Optional[int] = None) -> int:
        ts = int(time.time() * 1000) if now_ms is None else now_ms
        self.last_nonce = max(ts, self.last_nonce + 1)
        return self.last_nonce


class ApiKeyPool:
    """Pool of API keys, each with its own monotonic timestamp nonce and tx WS."""

    def __init__(
        self,
        profile: lighter.EndpointProfile,
        account_index: int,
        api_private_keys: Dict[int, str],
        signer: Optional[lighter.SignerClient] = None,
        ws_factory: Optional[Callable[[str, int], TxWs]] = None,
    ):
        self.profile = profile
        self.account_index = account_index
        self.key_indexes: List[int] = sorted(api_private_keys.keys())
        self.signer = signer or lighter.SignerClient(
            url=profile.api_url,
            account_index=account_index,
            api_private_keys=dict(api_private_keys),
            nonce_management_type=NonceManagerType.NONE,
            chain_id=profile.chain_id,
        )
        factory = ws_factory or (lambda url, idx: TxWs(url, idx))
        self.keys: List[ApiKey] = [
            ApiKey(index=idx, ws=factory(profile.ws_url, idx)) for idx in self.key_indexes
        ]
        self._free: asyncio.Queue[ApiKey] = asyncio.Queue()

    def verify_keys(self) -> None:
        err = self.signer.check_client()
        if err is not None:
            raise RuntimeError(f"API key verification failed: {err}")
        log.info("Verified %d API key(s) against %s", len(self.keys), self.profile.name)

    async def start(self, connect_timeout: float = 10.0) -> None:
        for key in self.keys:
            key.ws.start()
        await asyncio.gather(*(key.ws.wait_connected(timeout=connect_timeout) for key in self.keys))
        for key in self.keys:
            self._free.put_nowait(key)

    async def close(self) -> None:
        await asyncio.gather(*(key.ws.close() for key in self.keys), return_exceptions=True)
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
    ) -> Tuple[str, asyncio.Future[TxResult]]:
        key = await self._acquire_connected_key()
        try:
            nonce = key.next_nonce()
            tx_type, tx_info, tx_hash, err = sign_fn(
                **kwargs,
                api_key_index=key.index,
                nonce=nonce,
                skip_nonce=SKIP_NONCE_ON,
            )
            if err is not None:
                raise RuntimeError(f"signing failed on key {key.index}: {err}")
            fut = await key.ws.send(tx_type, tx_info, tx_hash)
            return tx_hash, fut
        finally:
            self._free.put_nowait(key)

    async def _acquire_connected_key(self) -> ApiKey:
        skipped: List[ApiKey] = []
        try:
            for _ in range(len(self.keys)):
                key = await self._free.get()
                if key.ws.is_connected:
                    return key
                skipped.append(key)
            raise ConnectionError("All API key tx WebSockets are disconnected")
        finally:
            for key in skipped:
                self._free.put_nowait(key)
