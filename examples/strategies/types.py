"""Domain types, math helpers, and injected interfaces shared by strategy engines.

1:1 Python port of `engine/types.ts` and supporting precision helpers.
"""

from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Callable, Dict, Literal, Optional, Protocol, Set, Union

IsAsk = Literal[0, 1]
TwapExecutionStyle = Literal["passive", "neutral", "aggressive"]
StrategyStatus = Literal["running", "aborting", "completed", "aborted"]
StrategyKind = Literal["advanced-twap", "burst", "chase-limit", "iceberg"]

RESTING_STATUSES: Set[str] = {"in-progress", "pending", "open"}
CANCELED_REDUCE_ONLY = "canceled-reduce-only"
STATUS_FILLED = "filled"


class StrategyOrderKind(IntEnum):
    NONE = 0
    ADVANCED_TWAP = 1
    CHASE_LIMIT = 2
    ICEBERG = 3
    BURST = 4


class EngineOrderType(IntEnum):
    LIMIT = 0
    MARKET = 1


class EngineTimeInForce(IntEnum):
    IMMEDIATE_OR_CANCEL = 0
    GOOD_TILL_TIME = 1
    POST_ONLY = 2


def is_order_active(order: "OrderSnapshot") -> bool:
    return order.status in RESTING_STATUSES


def convert_float_to_base(value: Union[str, float, int], decimals: int) -> int:
    scale = 10 ** decimals
    return math.floor((float(value) + 0.1 * (10 ** -decimals)) * scale)


def ceil_number(value: float, decimals: int) -> float:
    scale = 10 ** decimals
    return math.ceil(round(value * scale, 9)) / scale


def floor_number(value: float, decimals: int) -> float:
    scale = 10 ** decimals
    return math.floor(round(value * scale, 9)) / scale


def round_number(value: float, decimals: int) -> float:
    scale = 10 ** decimals
    if value < 0:
        return -math.floor(-value * scale + 0.5) / scale
    return math.floor(value * scale + 0.5) / scale


def compute_worst_execution_price(
    max_slippage: float,
    is_short: bool,
    best_price: float,
) -> float:
    return best_price * (1.0 + (max_slippage / 100.0) * (-1.0 if is_short else 1.0))


@dataclass(frozen=True)
class MarketMeta:
    market_id: int
    size_decimals: int
    price_decimals: int
    min_base_amount: float
    min_quote_amount: float
    is_spot: bool = False


@dataclass(frozen=True)
class OrderSnapshot:
    order_id: str
    client_order_index: int
    market_index: int
    status: str
    price: float
    trigger_price: float
    initial_base_amount: float
    filled_base_amount: float
    filled_quote_amount: float


WorkingOrders = Dict[str, OrderSnapshot]


@dataclass(frozen=True)
class IntegratorConfig:
    integrator_account_index: int
    integrator_taker_fee: int
    integrator_maker_fee: int


@dataclass(frozen=True)
class PriceTrigger:
    market_id: int
    source: Literal["index", "mark", "mid", "best-bid", "best-ask"]
    operator: Literal["above", "below"]
    threshold: float


@dataclass
class AdvancedTwapConfig:
    account_index: int
    market_id: int
    is_ask: IsAsk
    total_size: float
    slice_count: int
    base_interval_ms: int
    interval_jitter: float
    size_jitter: float
    reduce_only: bool
    max_slippage_pct: float
    execution_style: TwapExecutionStyle = "aggressive"
    min_price: Optional[float] = None
    max_price: Optional[float] = None
    max_index_price_distance_percent: Optional[float] = None
    schedule_tolerance: Optional[float] = None
    stale_slice_window_ms: Optional[int] = None
    non_blocking: bool = False
    strategy_order_kind: StrategyOrderKind = StrategyOrderKind.ADVANCED_TWAP


@dataclass
class LimitChaseConfig:
    account_index: int
    market_id: int
    is_ask: IsAsk
    total_size: float
    reduce_only: bool
    max_distance_percent: float
    resting_chunk_base_amount: float
    reprice_interval_ms: int
    max_index_price_distance_percent: Optional[float] = None


@dataclass
class IcebergConfig:
    account_index: int
    market_id: int
    is_ask: IsAsk
    total_size: float
    reduce_only: bool
    post_only: bool
    resting_chunk_base_amount: float
    reprice_interval_ms: int
    limit_price: float
    max_resting_orders: int


@dataclass
class BaseResumeState:
    filled_base_amount: float = 0.0
    filled_quote_amount: float = 0.0
    maker_base_amount: float = 0.0
    working_orders: WorkingOrders = field(default_factory=dict)


ChaseResumeState = BaseResumeState
IcebergResumeState = BaseResumeState


@dataclass
class TwapResumeState(BaseResumeState):
    failed_base_amount: float = 0.0
    consumed_slices: int = 0


@dataclass(frozen=True)
class SubmitOrderInput:
    account_index: int
    order_book_index: int
    base_amount: int
    price: int
    is_ask: IsAsk
    order_type: int
    time_in_force: int
    reduce_only: Literal[0, 1]
    trigger_price: int
    order_expiry: int
    strategy_order_kind: StrategyOrderKind


@dataclass(frozen=True)
class SubmitResult:
    order: OrderSnapshot


@dataclass(frozen=True)
class ModifyOrderInput:
    account_index: int
    market_id: int
    order_id: str
    client_order_index: int
    base_amount: int
    price: int
    trigger_price: int
    is_ask: IsAsk


@dataclass(frozen=True)
class ModifyResult:
    order: OrderSnapshot


@dataclass(frozen=True)
class CancelInput:
    account_index: int
    market_id: int
    order_id: str
    client_order_index: int


@dataclass(frozen=True)
class CancelResult:
    order: OrderSnapshot


@dataclass(frozen=True)
class FillUpdate:
    resting_order: OrderSnapshot


@dataclass
class StrategyProgress:
    status: StrategyStatus
    total_base_amount: float
    filled_base_amount: float
    filled_quote_amount: float
    maker_base_amount: float
    next_action_at: Optional[int]
    reason: Optional[str] = None
    consumed_slices: Optional[int] = None
    failed_base_amount: Optional[float] = None


@dataclass(frozen=True)
class EngineEvent:
    type: Literal[
        "progress",
        "status",
        "track",
        "updateWorkingOrder",
        "removeWorkingOrder",
        "error",
    ]
    progress: Optional[StrategyProgress] = None
    status: Optional[StrategyStatus] = None
    reason: Optional[str] = None
    message: Optional[str] = None
    data: Optional[Dict[str, Any]] = None
    order: Optional[OrderSnapshot] = None
    error: Optional[BaseException] = None


EngineEventListener = Callable[[EngineEvent], None]


class MarketDataSource(Protocol):
    def get_market(self, market_id: int) -> Optional[MarketMeta]: ...
    def get_index_price(self, market_id: int) -> Optional[float]: ...
    def get_mark_price(self, market_id: int) -> Optional[float]: ...
    def get_mid_price(self, market_id: int) -> Optional[float]: ...
    def get_best_bid_price(self, market_id: int) -> Optional[float]: ...
    def get_best_ask_price(self, market_id: int) -> Optional[float]: ...


class OrderClient(Protocol):
    async def submit_order(self, order_input: SubmitOrderInput) -> SubmitResult: ...
    async def modify_order(self, order_input: ModifyOrderInput) -> ModifyResult: ...
    async def cancel_order(self, order_input: CancelInput) -> CancelResult: ...


class Clock(Protocol):
    def now(self) -> int: ...
    def set_timeout(self, fn: Callable[[], Any], ms: int) -> int: ...
    def clear_timeout(self, handle: int) -> None: ...


class StrategyEngine(Protocol):
    def start(self) -> None: ...
    def stop(self, reason: str = "Stopped by user") -> None: ...
    def on_fill_update(self, update: FillUpdate) -> None: ...
    def adopt_order(self, order: OrderSnapshot, is_maker: bool) -> None: ...
    def on(self, listener: EngineEventListener) -> Callable[[], None]: ...
    def get_progress(self) -> StrategyProgress: ...
    def get_working_orders(self) -> WorkingOrders: ...


class AsyncioClock:
    """Real asyncio-backed Clock with tracked timer handles."""

    def __init__(self, loop: Optional[asyncio.AbstractEventLoop] = None) -> None:
        self._loop = loop
        self._next_id = 0
        self._handles: Dict[int, asyncio.TimerHandle] = {}

    def _get_loop(self) -> asyncio.AbstractEventLoop:
        if self._loop is None:
            self._loop = asyncio.get_running_loop()
        return self._loop

    def now(self) -> int:
        return int(time.time() * 1000)

    def set_timeout(self, fn: Callable[[], Any], ms: int) -> int:
        self._next_id += 1
        handle_id = self._next_id

        def _cb() -> None:
            self._handles.pop(handle_id, None)
            fn()

        self._handles[handle_id] = self._get_loop().call_later(max(0.0, ms / 1000.0), _cb)
        return handle_id

    def clear_timeout(self, handle: int) -> None:
        timer = self._handles.pop(handle, None)
        if timer is not None:
            timer.cancel()

    def clear_all(self) -> None:
        for timer in list(self._handles.values()):
            timer.cancel()
        self._handles.clear()
