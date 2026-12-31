"""Order lifecycle confirmation helpers (WS + REST fallback + tx_hash error lookup).

1:1 Python port of `orderLifecycle.ts` and `orderSnapshot.ts`, with two live-tested
enhancements:
- Inspects `tx_hash` `event_info` when an accepted tx fails execution on L2 (e.g.
  21738 invalid reduce-only direction), aborting immediately instead of waiting 11m.
- Treats pre-send transport failures (`OrderNotSentError`) as not-sent rather than
  ambiguous, avoiding an 11m wait for a tx that never left the client.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any, Awaitable, Callable, Optional, Protocol

import lighter

from .errors import (
    ApiError,
    OrderNotSentError,
    UnconfirmedOrderError,
    is_non_retryable_order_error,
)
from .types import (
    CancelInput,
    MarketMeta,
    ModifyOrderInput,
    OrderSnapshot,
    SubmitOrderInput,
    convert_float_to_base,
    is_order_active,
)

ORDER_CONFIRMATION_TIMEOUT_MS = 10_000
# A signed tx can still execute until its ExpiredAt, 10 minutes after signing;
# the extra minute covers clock skew with the committer.
SIGNED_TX_LIFETIME_MS = 11 * 60_000

CANCEL_RESEND_DELAYS_MS = [5_000, 10_000, 20_000, 30_000, 60_000, 60_000, 60_000]
CANCEL_CONFIRMATION_TIMEOUT_MS = sum(CANCEL_RESEND_DELAYS_MS) + ORDER_CONFIRMATION_TIMEOUT_MS

TX_STATUS_FAILED = 3


class OrderNotFoundError(Exception):
    """The venue's last lookup found no such order."""


class OrderStore(Protocol):
    """Minimal reactive order cache backed by the account WS stream."""

    def get_order_by_client_index(self, client_order_index: int) -> Optional[OrderSnapshot]: ...
    def subscribe_order(
        self,
        client_order_index: int,
        callback: Callable[[OrderSnapshot], None],
    ) -> Callable[[], None]: ...


def convert_order_model(order: Any) -> OrderSnapshot:
    """Convert either a REST pydantic Order model or a WS order dict into OrderSnapshot."""
    if isinstance(order, dict):
        get = order.get
        order_id = str(get("order_id") or get("order_index") or "")
        coi = int(get("client_order_index") or 0)
        market_index = int(get("market_index") or 0)
        status = str(get("status") or "")
        price = float(get("price") or 0.0)
        trigger_price = float(get("trigger_price") or 0.0)
        initial_base = float(get("initial_base_amount") or 0.0)
        filled_base = float(get("filled_base_amount") or 0.0)
        filled_quote = float(get("filled_quote_amount") or 0.0)
    else:
        order_id = str(getattr(order, "order_id", None) or getattr(order, "order_index", ""))
        coi = int(getattr(order, "client_order_index", 0) or 0)
        market_index = int(getattr(order, "market_index", 0) or 0)
        status = str(getattr(order, "status", "") or "")
        price = float(getattr(order, "price", 0.0) or 0.0)
        trigger_price = float(getattr(order, "trigger_price", 0.0) or 0.0)
        initial_base = float(getattr(order, "initial_base_amount", 0.0) or 0.0)
        filled_base = float(getattr(order, "filled_base_amount", 0.0) or 0.0)
        filled_quote = float(getattr(order, "filled_quote_amount", 0.0) or 0.0)
    return OrderSnapshot(
        order_id=order_id,
        client_order_index=coi,
        market_index=market_index,
        status=status,
        price=price,
        trigger_price=trigger_price,
        initial_base_amount=initial_base,
        filled_base_amount=filled_base,
        filled_quote_amount=filled_quote,
    )


async def fetch_order_snapshot(
    api_client: lighter.ApiClient,
    account_index: int,
    client_order_index: int,
    auth: str,
) -> Optional[OrderSnapshot]:
    resp = await lighter.OrderApi(api_client).account_orders(
        account_index=account_index,
        client_order_indexes=str(client_order_index),
        authorization=auth,
    )
    orders = getattr(resp, "orders", None) or []
    return convert_order_model(orders[0]) if orders else None


def _parse_tx_event_error(event_info: str) -> Optional[ApiError]:
    if not event_info:
        return None
    try:
        parsed = json.loads(event_info)
    except Exception:
        parsed = None

    if isinstance(parsed, dict):
        # Exchange stores execution errors inside event_info["ae"] (JSON string or dict)
        # or directly as {"code": ..., "message": ...}.
        ae = parsed.get("ae")
        if isinstance(ae, str) and ae:
            try:
                ae_obj = json.loads(ae)
            except Exception:
                ae_obj = None
            if isinstance(ae_obj, dict) and ("code" in ae_obj or "message" in ae_obj):
                raw_code = ae_obj.get("code")
                code = int(raw_code) if raw_code is not None else None
                msg = str(ae_obj.get("message") or ae)
                return ApiError(msg, code=code)
            match = re.search(r"(\d{5})", ae)
            return ApiError(ae, code=int(match.group(1)) if match else None)
        if isinstance(ae, dict) and ("code" in ae or "message" in ae):
            raw_code = ae.get("code")
            code = int(raw_code) if raw_code is not None else None
            return ApiError(str(ae.get("message") or ae), code=code)
        if "code" in parsed and int(parsed["code"]) != 200:
            return ApiError(str(parsed.get("message") or event_info), code=int(parsed["code"]))
        return None

    match = re.search(r"\b(\d{5})\b", event_info)
    if match:
        return ApiError(event_info, code=int(match.group(1)))
    return None


async def fetch_tx_execution_error(
    api_client: lighter.ApiClient,
    tx_hash: str,
) -> Optional[ApiError]:
    """Query TransactionApi.tx(by='hash') and return ApiError if L2 execution failed."""
    if not tx_hash:
        return None
    try:
        tx = await lighter.TransactionApi(api_client).tx(by="hash", value=tx_hash)
    except Exception:
        return None
    event_info = getattr(tx, "event_info", "") or ""
    err = _parse_tx_event_error(event_info)
    if err is not None:
        return err
    if getattr(tx, "status", None) == TX_STATUS_FAILED:
        return ApiError(event_info or f"Transaction {tx_hash} failed on L2")
    return None


async def watch_order_by_client_index(
    order_store: OrderStore,
    fetch_snapshot: Callable[[int], Awaitable[Optional[OrderSnapshot]]],
    client_order_index: int,
    predicate: Callable[[OrderSnapshot], bool],
    timeout_ms: int = ORDER_CONFIRMATION_TIMEOUT_MS,
    check_tx_error: Optional[Callable[[], Awaitable[Optional[ApiError]]]] = None,
) -> OrderSnapshot:
    existing = order_store.get_order_by_client_index(client_order_index)
    if existing is not None and predicate(existing):
        return existing

    loop = asyncio.get_running_loop()
    fut: asyncio.Future[OrderSnapshot] = loop.create_future()

    def _on_order(order: OrderSnapshot) -> None:
        if not fut.done() and predicate(order):
            fut.set_result(order)

    unsubscribe = order_store.subscribe_order(client_order_index, _on_order)
    try:
        # Re-check after subscribing to avoid a missed event between check and subscribe.
        existing = order_store.get_order_by_client_index(client_order_index)
        if existing is not None and predicate(existing):
            return existing

        deadline = time.monotonic() + (timeout_ms / 1000.0)
        step_s = ORDER_CONFIRMATION_TIMEOUT_MS / 1000.0
        # First REST/tx check happens quickly (1s) if we have a tx_hash to inspect
        # (catches 21738 invalid reduce-only direction in ~1s instead of 10s), then every 10s.
        first_tx_check_done = check_tx_error is None
        next_lookup = min(deadline, time.monotonic() + (1.0 if not first_tx_check_done else step_s))

        while True:
            wait_s = max(0.0, next_lookup - time.monotonic())
            if wait_s > 0:
                try:
                    return await asyncio.wait_for(asyncio.shield(fut), timeout=wait_s)
                except asyncio.TimeoutError:
                    pass
            elif fut.done():
                return fut.result()

            if check_tx_error is not None:
                tx_err = await check_tx_error()
                if tx_err is not None:
                    raise tx_err
                if not first_tx_check_done:
                    first_tx_check_done = True
                    next_lookup = min(deadline, time.monotonic() + step_s)
                    if time.monotonic() < deadline:
                        continue

            snapshot: Optional[OrderSnapshot] = None
            lookup_err: Optional[Exception] = None
            try:
                snapshot = await fetch_snapshot(client_order_index)
            except Exception as exc:
                lookup_err = exc

            if fut.done():
                return fut.result()

            if snapshot is not None and predicate(snapshot):
                return snapshot

            if time.monotonic() >= deadline:
                msg = f"Order {client_order_index} not confirmed within {timeout_ms}ms"
                if lookup_err is not None:
                    raise lookup_err
                if snapshot is not None:
                    raise RuntimeError(msg)
                raise OrderNotFoundError(msg)

            next_lookup = min(deadline, time.monotonic() + step_s)
    finally:
        unsubscribe()


def is_definitive_rejection(error: BaseException) -> bool:
    return isinstance(error, ApiError) and error.code is not None


async def create_order_until(
    send_create: Callable[[SubmitOrderInput, int], Awaitable[Optional[str]]],
    order_store: OrderStore,
    fetch_snapshot: Callable[[int], Awaitable[Optional[OrderSnapshot]]],
    order_input: SubmitOrderInput,
    client_order_index: int,
    predicate: Callable[[OrderSnapshot], bool],
    check_tx_error_by_hash: Optional[Callable[[str], Awaitable[Optional[ApiError]]]] = None,
) -> OrderSnapshot:
    executed = False
    tx_hash: Optional[str] = None
    try:
        tx_hash = await send_create(order_input, client_order_index)
        executed = True
    except OrderNotSentError:
        raise
    except BaseException as error:
        if is_definitive_rejection(error):
            raise
        executed = False

    check_fn = (
        (lambda: check_tx_error_by_hash(tx_hash))
        if (check_tx_error_by_hash is not None and tx_hash)
        else None
    )

    try:
        return await watch_order_by_client_index(
            order_store=order_store,
            fetch_snapshot=fetch_snapshot,
            client_order_index=client_order_index,
            predicate=predicate,
            timeout_ms=SIGNED_TX_LIFETIME_MS,
            check_tx_error=check_fn,
        )
    except ApiError:
        raise
    except Exception as error:
        if executed:
            raise UnconfirmedOrderError(
                f"Order {client_order_index} was placed but never confirmed"
            ) from error
        if not isinstance(error, OrderNotFoundError):
            raise UnconfirmedOrderError(
                f"Order {client_order_index} could not be looked up"
            ) from error
        raise


async def modify_order_until_applied(
    send_modify: Callable[[ModifyOrderInput], Awaitable[Optional[str]]],
    order_store: OrderStore,
    fetch_snapshot: Callable[[int], Awaitable[Optional[OrderSnapshot]]],
    market: MarketMeta,
    request: ModifyOrderInput,
) -> OrderSnapshot:
    def _is_applied(order: OrderSnapshot) -> bool:
        return (
            convert_float_to_base(order.price, market.price_decimals) == request.price
            and convert_float_to_base(order.trigger_price, market.price_decimals)
            == request.trigger_price
            and convert_float_to_base(order.initial_base_amount, market.size_decimals)
            == request.base_amount
        )

    modify_error: Optional[BaseException] = None
    try:
        await send_modify(request)
    except BaseException as error:
        if is_non_retryable_order_error(error):
            raise
        modify_error = error

    try:
        return await watch_order_by_client_index(
            order_store=order_store,
            fetch_snapshot=fetch_snapshot,
            client_order_index=request.client_order_index,
            predicate=lambda order: _is_applied(order) or not is_order_active(order),
            timeout_ms=ORDER_CONFIRMATION_TIMEOUT_MS,
        )
    except Exception as error:
        if modify_error is not None:
            raise modify_error from error
        raise


async def cancel_order_until_terminal_state(
    send_cancel: Callable[[CancelInput], Awaitable[Optional[str]]],
    order_store: OrderStore,
    fetch_snapshot: Callable[[int], Awaitable[Optional[OrderSnapshot]]],
    request: CancelInput,
) -> OrderSnapshot:
    async def _try_cancel() -> None:
        try:
            await send_cancel(request)
        except Exception:
            pass

    await _try_cancel()

    async def _resend_loop() -> None:
        for delay_ms in CANCEL_RESEND_DELAYS_MS:
            await asyncio.sleep(delay_ms / 1000.0)
            await _try_cancel()

    resender = asyncio.create_task(_resend_loop())
    try:
        return await watch_order_by_client_index(
            order_store=order_store,
            fetch_snapshot=fetch_snapshot,
            client_order_index=request.client_order_index,
            predicate=lambda order: not is_order_active(order),
            timeout_ms=CANCEL_CONFIRMATION_TIMEOUT_MS,
        )
    finally:
        resender.cancel()
        await asyncio.gather(resender, return_exceptions=True)
