"""Strategy error types and retryability classification.

1:1 Python port of `engine/errors.ts`.
"""

from __future__ import annotations

import re
from typing import Any, Optional, Set

NON_RETRYABLE_ORDER_ERROR_CODES: Set[int] = {
    21732,  # reduce only increases position
    21738,  # invalid reduce only direction
    21739,  # not enough margin to create the order
}

RATE_LIMIT_ERROR_CODE = 23000
VOLUME_QUOTA_ABORT_THRESHOLD = 5

REDUCE_ONLY_EXHAUSTED_REASON = (
    "No position left to reduce, the reduce-only order was canceled by the exchange"
)


class ApiError(Exception):
    """Structured exchange rejection error carrying an optional numeric code."""

    def __init__(self, message: str, code: Optional[int] = None) -> None:
        super().__init__(message)
        if code is None:
            match = re.search(r"code\W{1,3}(\d+)", message)
            code = int(match.group(1)) if match else None
        self.code = code
        self.message = message


class VolumeQuotaExhaustedError(Exception):
    def __init__(self) -> None:
        super().__init__(
            f"Stopped after {VOLUME_QUOTA_ABORT_THRESHOLD} orders in a row "
            "were rejected for not enough volume quota"
        )


class OrderPriceGuardError(Exception):
    """Raised before signing when an order price breaches the index-price guard."""


class UnconfirmedOrderError(Exception):
    """Raised when a signed tx may have executed but could not be confirmed."""


class OrderNotSentError(Exception):
    """Raised when a tx could not be written to the socket (never left the client)."""


class StrategyAbortError(Exception):
    """Raised by high-level runner entrypoints when a strategy aborts."""


def is_volume_quota_error(err: Any) -> bool:
    return (
        isinstance(err, ApiError)
        and err.code == RATE_LIMIT_ERROR_CODE
        and "volume quota" in err.message.lower()
    )


def is_non_retryable_order_error(err: Any) -> bool:
    if isinstance(
        err,
        (
            OrderPriceGuardError,
            UnconfirmedOrderError,
            VolumeQuotaExhaustedError,
        ),
    ):
        return True
    return (
        isinstance(err, ApiError)
        and err.code is not None
        and err.code in NON_RETRYABLE_ORDER_ERROR_CODES
    )


def format_unknown_error(err: Any) -> str:
    if isinstance(err, ApiError):
        return f"{err.message} ({err.code})" if err.code is not None else err.message
    if isinstance(err, BaseException) and str(err):
        return str(err)
    if isinstance(err, str) and err:
        return err
    if isinstance(err, dict):
        msg = err.get("message")
        if isinstance(msg, str) and msg:
            code = err.get("code")
            return f"{msg} ({code})" if isinstance(code, int) else msg
        err_str = err.get("error")
        if isinstance(err_str, str) and err_str:
            return err_str
    return "Something went wrong"
