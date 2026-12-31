"""OrderClient implementation backed by SignerClient + WS jsonapi/sendtx.

1:1 Python port of `worker/makeOrderClient.ts`, with:
- Monotonic per-(account_index, api_key_index) ms nonces + skip_nonce=1
- Tagged client_order_index (bits 45-47 = StrategyOrderKind, bit 44 = 1, 8-bit CRC32)
- 10% index-price guard before signing
- 5x consecutive volume-quota (23000) abort counter
- adopt_or_cancel when an order settles after the engine left 'running'
- Unconfirmed order tracking + cleanup for external task cancellation
- tx_hash L2 execution error lookup (catches 21738 invalid reduce-only immediately)
"""

from __future__ import annotations

import asyncio
import struct
import time
import zlib
from typing import Any, Callable, Dict, Optional, Tuple

import lighter

from .account_fees import AccountFeeManager
from .errors import (
    VOLUME_QUOTA_ABORT_THRESHOLD,
    VolumeQuotaExhaustedError,
    is_volume_quota_error,
)
from .order_lifecycle import (
    cancel_order_until_terminal_state,
    create_order_until,
    fetch_order_snapshot,
    fetch_tx_execution_error,
    modify_order_until_applied,
)
from .planner import assert_order_price_near_index
from .types import (
    CancelInput,
    CancelResult,
    EngineOrderType,
    MarketDataSource,
    ModifyOrderInput,
    ModifyResult,
    OrderSnapshot,
    StrategyEngine,
    StrategyOrderKind,
    SubmitOrderInput,
    SubmitResult,
    is_order_active,
)
from .websocket import StrategyWebsocket

_last_coi_ms = 0
_last_nonce_by_key: Dict[Tuple[int, int], int] = {}


def next_client_order_index(kind: StrategyOrderKind) -> int:
    """Mint a unique 48-bit client_order_index: bits 45-47=kind, bit 44=1, bits 36-43=CRC32, bits 0-35=ms."""
    global _last_coi_ms
    _last_coi_ms = max(int(time.time() * 1000), _last_coi_ms + 1)
    ts = _last_coi_ms & ((1 << 36) - 1)
    header = ((int(kind) & 0x7) << 1) | 1
    checksum = zlib.crc32(struct.pack("<BQ", header, ts)) & 0xFF
    return (header << 44) | (checksum << 36) | ts


def next_monotonic_nonce(account_index: int, api_key_index: int) -> int:
    key = (account_index, api_key_index)
    now_ms = int(time.time() * 1000)
    prev = _last_nonce_by_key.get(key, 0)
    nxt = max(now_ms, prev + 1)
    _last_nonce_by_key[key] = nxt
    return nxt


class StrategyOrderClient:
    """Concrete OrderClient signing locally with SignerClient and sending via WS sendtx."""

    def __init__(
        self,
        signer_client: lighter.SignerClient,
        api_client: lighter.ApiClient,
        ws: StrategyWebsocket,
        market_data: MarketDataSource,
        fee_manager: AccountFeeManager,
        get_auth_token: Callable[[], str],
        get_engine: Callable[[], Optional[StrategyEngine]],
        api_key_index: int,
    ) -> None:
        self._signer = signer_client
        self._api_client = api_client
        self._ws = ws
        self._market_data = market_data
        self._fee_manager = fee_manager
        self._get_auth_token = get_auth_token
        self._get_engine = get_engine
        self._api_key_index = api_key_index
        self._volume_quota_rejections = 0
        # Maps client_order_index -> (account_index, market_id) while a create is in flight.
        self._unconfirmed: Dict[int, Tuple[int, int]] = {}

    async def _fetch_snapshot(self, client_order_index: int) -> Optional[OrderSnapshot]:
        return await fetch_order_snapshot(
            api_client=self._api_client,
            account_index=self._signer.account_index,
            client_order_index=client_order_index,
            auth=self._get_auth_token(),
        )

    async def _count_volume_quota(self, coro: Any) -> Any:
        try:
            result = await coro
            self._volume_quota_rejections = 0
            return result
        except Exception as err:
            self._volume_quota_rejections = (
                self._volume_quota_rejections + 1 if is_volume_quota_error(err) else 0
            )
            if self._volume_quota_rejections >= VOLUME_QUOTA_ABORT_THRESHOLD:
                raise VolumeQuotaExhaustedError() from err
            raise

    async def _adopt_or_cancel(
        self,
        order: OrderSnapshot,
        account_index: int,
        market_id: int,
    ) -> OrderSnapshot:
        if not is_order_active(order):
            return order
        engine = self._get_engine()
        if engine is not None and engine.get_progress().status == "running":
            return order
        try:
            return await self._cancel_raw(
                CancelInput(
                    account_index=account_index,
                    market_id=market_id,
                    order_id=order.order_id,
                    client_order_index=order.client_order_index,
                )
            )
        except Exception:
            return order

    async def _send_create(
        self,
        order_input: SubmitOrderInput,
        client_order_index: int,
    ) -> Optional[str]:
        fees = self._fee_manager.get_integrator_fees()
        nonce = next_monotonic_nonce(self._signer.account_index, self._api_key_index)
        tx_type, tx_info, tx_hash, err = self._signer.sign_create_order(
            market_index=order_input.order_book_index,
            client_order_index=client_order_index,
            base_amount=order_input.base_amount,
            price=order_input.price,
            is_ask=bool(order_input.is_ask),
            order_type=order_input.order_type,
            time_in_force=order_input.time_in_force,
            reduce_only=bool(order_input.reduce_only),
            trigger_price=order_input.trigger_price,
            order_expiry=order_input.order_expiry,
            nonce=nonce,
            api_key_index=self._api_key_index,
            integrator_account_index=fees.integrator_account_index,
            integrator_taker_fee=fees.integrator_taker_fee,
            integrator_maker_fee=fees.integrator_maker_fee,
            skip_nonce=1,
        )
        if err is not None or tx_type is None or tx_info is None:
            raise RuntimeError(f"sign_create_order failed: {err}")
        ws_hash = await self._ws.send_tx(int(tx_type), str(tx_info))
        return ws_hash or tx_hash

    async def _send_modify(self, order_input: ModifyOrderInput) -> Optional[str]:
        fees = self._fee_manager.get_integrator_fees()
        nonce = next_monotonic_nonce(self._signer.account_index, self._api_key_index)
        tx_type, tx_info, tx_hash, err = self._signer.sign_modify_order(
            market_index=order_input.market_id,
            order_index=int(order_input.order_id),
            base_amount=order_input.base_amount,
            price=order_input.price,
            trigger_price=order_input.trigger_price,
            nonce=nonce,
            api_key_index=self._api_key_index,
            integrator_account_index=fees.integrator_account_index,
            integrator_taker_fee=fees.integrator_taker_fee,
            integrator_maker_fee=fees.integrator_maker_fee,
            skip_nonce=1,
        )
        if err is not None or tx_type is None or tx_info is None:
            raise RuntimeError(f"sign_modify_order failed: {err}")
        ws_hash = await self._ws.send_tx(int(tx_type), str(tx_info))
        return ws_hash or tx_hash

    async def _send_cancel(self, order_input: CancelInput) -> Optional[str]:
        nonce = next_monotonic_nonce(self._signer.account_index, self._api_key_index)
        tx_type, tx_info, tx_hash, err = self._signer.sign_cancel_order(
            market_index=order_input.market_id,
            order_index=int(order_input.order_id),
            nonce=nonce,
            api_key_index=self._api_key_index,
            skip_nonce=1,
        )
        if err is not None or tx_type is None or tx_info is None:
            raise RuntimeError(f"sign_cancel_order failed: {err}")
        ws_hash = await self._ws.send_tx(int(tx_type), str(tx_info))
        return ws_hash or tx_hash

    async def _submit_raw(self, order_input: SubmitOrderInput) -> SubmitResult:
        if order_input.base_amount <= 0:
            raise ValueError(f"Refusing to submit order with base_amount={order_input.base_amount}")
        assert_order_price_near_index(
            self._market_data,
            order_input.order_book_index,
            order_input.price,
            order_input.is_ask,
        )
        is_market = order_input.order_type == EngineOrderType.MARKET
        coi = next_client_order_index(order_input.strategy_order_kind)
        self._unconfirmed[coi] = (order_input.account_index, order_input.order_book_index)
        try:
            order = await create_order_until(
                send_create=self._send_create,
                order_store=self._ws,
                fetch_snapshot=self._fetch_snapshot,
                order_input=order_input,
                client_order_index=coi,
                predicate=lambda o: (not is_market) or (not is_order_active(o)),
                check_tx_error_by_hash=lambda h: fetch_tx_execution_error(self._api_client, h),
            )
        except asyncio.CancelledError:
            # Keep coi in self._unconfirmed so cleanup can look up & cancel it if it landed!
            raise
        except Exception:
            self._unconfirmed.pop(coi, None)
            raise
        self._unconfirmed.pop(coi, None)
        settled = await self._adopt_or_cancel(
            order, order_input.account_index, order_input.order_book_index
        )
        return SubmitResult(order=settled)

    async def _modify_raw(self, order_input: ModifyOrderInput) -> ModifyResult:
        assert_order_price_near_index(
            self._market_data,
            order_input.market_id,
            order_input.price,
            order_input.is_ask,
        )
        market = self._market_data.get_market(order_input.market_id)
        if market is None:
            raise RuntimeError(f"Market {order_input.market_id} not loaded")
        order = await modify_order_until_applied(
            send_modify=self._send_modify,
            order_store=self._ws,
            fetch_snapshot=self._fetch_snapshot,
            market=market,
            request=order_input,
        )
        settled = await self._adopt_or_cancel(
            order, order_input.account_index, order_input.market_id
        )
        return ModifyResult(order=settled)

    async def _cancel_raw(self, order_input: CancelInput) -> OrderSnapshot:
        return await cancel_order_until_terminal_state(
            send_cancel=self._send_cancel,
            order_store=self._ws,
            fetch_snapshot=self._fetch_snapshot,
            request=order_input,
        )

    async def submit_order(self, order_input: SubmitOrderInput) -> SubmitResult:
        return await self._count_volume_quota(self._submit_raw(order_input))

    async def modify_order(self, order_input: ModifyOrderInput) -> ModifyResult:
        return await self._count_volume_quota(self._modify_raw(order_input))

    async def cancel_order(self, order_input: CancelInput) -> CancelResult:
        order = await self._cancel_raw(order_input)
        return CancelResult(order=order)

    async def cancel_unconfirmed_orders(self, timeout_s: float = 15.0) -> None:
        """Best-effort lookup and cancel of any create_order that was interrupted mid-submit."""
        pending = list(self._unconfirmed.items())
        self._unconfirmed.clear()
        if not pending:
            return

        async def _settle_one(coi: int, account_index: int, market_id: int) -> None:
            deadline = time.monotonic() + timeout_s
            while time.monotonic() < deadline:
                snap = self._ws.get_order_by_client_index(coi)
                if snap is None:
                    try:
                        snap = await self._fetch_snapshot(coi)
                    except Exception:
                        snap = None
                if snap is not None:
                    if is_order_active(snap):
                        try:
                            await self._cancel_raw(
                                CancelInput(
                                    account_index=account_index,
                                    market_id=market_id,
                                    order_id=snap.order_id,
                                    client_order_index=snap.client_order_index,
                                )
                            )
                        except Exception:
                            pass
                    return
                await asyncio.sleep(0.5)

        await asyncio.gather(
            *(_settle_one(coi, acc, mid) for coi, (acc, mid) in pending),
            return_exceptions=True,
        )
