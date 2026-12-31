"""Advanced TWAP strategy engine.

1:1 Python port of `engine/AdvancedTwapEngine.ts`, preserving exact schedule
generation (mulberry32 PRNG, balanced jitter, cumulative rounding), execution
styles (passive/neutral/aggressive), schedule tolerance, final sweep retry loop,
and non-blocking concurrent dispatch.
"""

from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Literal, Optional, Set, Tuple

from .errors import (
    REDUCE_ONLY_EXHAUSTED_REASON,
    format_unknown_error,
    is_non_retryable_order_error,
)
from .planner import cap_at_bound, create_rng, get_index_bound_price, get_min_slice_size
from .types import (
    CANCELED_REDUCE_ONLY,
    RESTING_STATUSES,
    AdvancedTwapConfig,
    CancelInput,
    Clock,
    EngineEvent,
    EngineEventListener,
    EngineOrderType,
    EngineTimeInForce,
    FillUpdate,
    MarketDataSource,
    MarketMeta,
    ModifyOrderInput,
    OrderClient,
    OrderSnapshot,
    StrategyOrderKind,
    StrategyProgress,
    StrategyStatus,
    SubmitOrderInput,
    TwapExecutionStyle,
    TwapResumeState,
    WorkingOrders,
    convert_float_to_base,
    floor_number,
    round_number,
)

# 28d - 1s
TWAP_LIMIT_ORDER_EXPIRY_MS = 28 * 24 * 60 * 60 * 1000 - 1000
MIN_STALE_SLICE_WINDOW_MS = 5 * 60 * 1000
FINAL_SWEEP_RETRY_MS = 10_000

SCHEDULE_TOLERANCE: Dict[TwapExecutionStyle, float] = {
    "passive": 0.1,
    "neutral": 0.05,
    "aggressive": 0.01,
}


@dataclass
class TwapDeps:
    market_data: MarketDataSource
    order_client: OrderClient
    clock: Clock
    created_at: int


class AdvancedTwapEngine:
    def __init__(
        self,
        config: AdvancedTwapConfig,
        deps: TwapDeps,
        listener: EngineEventListener,
        resume: Optional[TwapResumeState] = None,
    ) -> None:
        self._config = config
        self._deps = deps
        self._listeners: Set[EngineEventListener] = set()
        self.on(listener)

        state = resume or TwapResumeState()
        self._market: Optional[MarketMeta] = None
        self._timer: Optional[int] = None
        self._status: StrategyStatus = "running"
        self._abort_reason: Optional[str] = None
        self._started = False
        self._rng: Callable[[], float] = create_rng(0)

        self._total_base_amount = float(config.total_size)
        self._filled_base_amount = float(state.filled_base_amount)
        self._filled_quote_amount = float(state.filled_quote_amount)
        self._maker_base_amount = float(state.maker_base_amount)
        self._failed_base_amount = float(state.failed_base_amount)

        self._start_at = 0
        self._end_at = 0
        self._slot_ats: List[int] = []
        self._slot_sizes: List[float] = []
        self._consumed_slices = int(state.consumed_slices)
        self._next_action_at: Optional[int] = None

        self._current_order: Optional[OrderSnapshot] = None
        self._in_flight_slices = 0
        self._slice_index = 0
        self._final_boundary_ran = False
        self._result_in_flight = False
        self._resumed = resume is not None
        self._tasks: Set[asyncio.Task[Any]] = set()

        resumed_orders = list(state.working_orders.values())
        if len(resumed_orders) > 1:
            self._abort("Too many working orders")
            return
        if config.slice_count <= 0:
            self._abort("slice_count must be positive")
            return
        if config.base_interval_ms <= 0:
            self._abort("base_interval_ms must be positive")
            return
        if config.non_blocking and self._get_schedule_tolerance() > 0:
            self._abort("Non-blocking execution requires schedule_tolerance == 0")
            return
        min_interval_ms = math.floor(config.base_interval_ms * (1.0 - config.interval_jitter))
        if config.non_blocking and self._get_stale_slice_window_ms() >= min_interval_ms:
            self._abort(
                "Non-blocking execution requires stale_slice_window_ms < base_interval_ms * (1 - interval_jitter)"
            )
            return

        market = deps.market_data.get_market(config.market_id)
        if market is None:
            self._abort(f"Market {config.market_id} not found")
            return

        self._market = market
        self._total_base_amount = floor_number(config.total_size, market.size_decimals)
        if self._total_base_amount <= 0:
            self._abort("total_size must be at least 1 base unit")
            return

        self._current_order = resumed_orders[0] if resumed_orders else None
        self._rng = create_rng(deps.created_at & 0xFFFFFFFF)
        self._status = "running"

    def _spawn(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def wait_tasks(self) -> None:
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    def on(self, listener: EngineEventListener) -> Callable[[], None]:
        self._listeners.add(listener)

        def _unsub() -> None:
            self._listeners.discard(listener)

        return _unsub

    def get_progress(self) -> StrategyProgress:
        return StrategyProgress(
            status=self._status,
            total_base_amount=self._total_base_amount,
            filled_base_amount=self._filled_base_amount,
            filled_quote_amount=self._filled_quote_amount,
            maker_base_amount=self._maker_base_amount,
            next_action_at=self._next_action_at if self._status == "running" else None,
            reason=self._abort_reason,
            consumed_slices=self._consumed_slices,
            failed_base_amount=self._failed_base_amount,
        )

    def on_fill_update(self, update: FillUpdate) -> None:
        if (
            self._status not in ("running", "aborting")
            or self._result_in_flight
            or self._current_order is None
            or update.resting_order.order_id != self._current_order.order_id
        ):
            return
        self._credit_fill(update.resting_order, self._current_order, is_maker=True)

    def adopt_order(self, order: OrderSnapshot, is_maker: bool) -> None:
        if self._status != "running":
            return
        self._credit_fill(order, None, is_maker=is_maker)

    def start(self) -> None:
        if self._status != "running":
            raise RuntimeError("engine aborted before start")
        if self._started:
            raise RuntimeError("engine already started")
        self._started = True
        self._emit(EngineEvent(type="status", status="running"))
        self._emit_track(
            "started",
            {
                "marketId": self._config.market_id,
                "side": "sell" if self._config.is_ask == 1 else "buy",
                "totalBase": self._total_base_amount,
                "filledBase": self._filled_base_amount,
                "failedBase": self._failed_base_amount,
                "resumed": self._resumed,
            },
        )
        self._start_at = self._deps.clock.now()
        self._end_at = self._deps.created_at + self._config.slice_count * self._config.base_interval_ms
        self._build_schedule(self._deps.created_at)
        self._next_action_at = self._get_next_slot_at()
        self._emit_progress()
        self._execute_boundary()

    def stop(self, reason: str = "Stopped by user") -> None:
        self._abort(reason)

    def _build_schedule(self, schedule_start: int) -> None:
        count = self._config.slice_count
        size_jitters = self._draw_balanced_jitter(count)
        interval_jitters = self._draw_balanced_jitter(count)
        avg_size = self._total_base_amount / count

        self._slot_ats = []
        self._slot_sizes = []
        size_cum = 0.0
        size_cum_rounded = 0.0
        interval_cum = 0.0

        for i in range(count):
            self._slot_ats.append(schedule_start + round(interval_cum))
            interval_cum += self._config.base_interval_ms * (
                1.0 + interval_jitters[i] * self._config.interval_jitter
            )
            size_cum += avg_size * (1.0 + size_jitters[i] * self._config.size_jitter)
            rounded = self._round_base(size_cum)
            self._slot_sizes.append(self._round_base(rounded - size_cum_rounded))
            size_cum_rounded = rounded

    def _draw_balanced_jitter(self, count: int) -> List[float]:
        draws = [self._rng() * 2.0 - 1.0 for _ in range(count)]
        excess = sum(draws)
        if excess == 0.0:
            return draws
        slacks = [(z + 1.0 if excess > 0 else 1.0 - z) for z in draws]
        total_slack = sum(slacks)
        if total_slack == 0.0:
            return draws
        return [z - (excess * slack) / total_slack for z, slack in zip(draws, slacks)]

    def _get_execution_style(self) -> TwapExecutionStyle:
        return self._config.execution_style

    def _get_schedule_tolerance(self) -> float:
        if self._config.schedule_tolerance is not None:
            return self._config.schedule_tolerance
        return SCHEDULE_TOLERANCE[self._get_execution_style()]

    def _get_stale_slice_window_ms(self) -> int:
        if self._config.stale_slice_window_ms is not None:
            return self._config.stale_slice_window_ms
        return max(MIN_STALE_SLICE_WINDOW_MS, self._config.base_interval_ms)

    def _get_strategy_order_kind(self) -> StrategyOrderKind:
        return self._config.strategy_order_kind

    def _is_schedule_finished(self) -> bool:
        return (
            self._consumed_slices >= self._config.slice_count
            if self._config.non_blocking
            else self._final_boundary_ran
        )

    def _remaining_to_execute(self) -> float:
        return self._round_base(
            self._total_base_amount - self._filled_base_amount - self._failed_base_amount
        )

    def _resting_unfilled(self) -> float:
        if self._current_order is None:
            return 0.0
        return self._round_base(
            self._current_order.initial_base_amount - self._current_order.filled_base_amount
        )

    def _execute_boundary(self) -> None:
        if self._status != "running":
            return
        work = self._plan_boundary(self._deps.clock.now())
        if work is None:
            self._schedule_next_or_complete()
            return
        if self._config.non_blocking:
            self._spawn(self._dispatch_slice(work))
            self._schedule_next_or_complete()
            return
        self._spawn(self._dispatch_slice(work, on_done=self._schedule_next_or_complete))

    def _plan_boundary(self, now: int) -> Optional[Callable[[], Awaitable[None]]]:
        stale_cutoff = now - self._get_stale_slice_window_ms()
        due_slots = self._consume_due_slots(now, stale_cutoff)
        if due_slots is not None:
            self._mark_failed(due_slots[1])

        if now >= self._end_at and not self._config.non_blocking:
            return self._plan_final_boundary(self._end_at < stale_cutoff)

        return self._plan_regular_boundary(due_slots[0] if due_slots is not None else 0.0)

    def _plan_regular_boundary(self, planned: float) -> Optional[Callable[[], Awaitable[None]]]:
        assert self._market is not None
        if planned == 0.0:
            return None

        slice_price = self._get_slice_price()
        if slice_price is None:
            self._mark_failed(planned)
            return None

        max_resting = self._round_base(self._get_schedule_tolerance() * self._total_base_amount)
        while (
            not self._config.non_blocking
            and self._current_order is None
            and planned < get_min_slice_size(self._market, slice_price)
            and self._consumed_slices < self._config.slice_count
        ):
            planned = self._round_base(planned + self._slot_sizes[self._consumed_slices])
            self._consumed_slices += 1

        resolved_price = slice_price
        self._emit_progress()
        return lambda: self._execute_slice(planned, resolved_price, max_resting)

    def _plan_final_boundary(self, is_stale: bool) -> Callable[[], Awaitable[None]]:
        self._final_boundary_ran = True
        slice_price = self._get_slice_price()
        planned = self._remaining_to_execute()

        if slice_price is None or is_stale:
            async def _retire_and_fail() -> None:
                await self._retire_working_order()
                if self._current_order is None:
                    self._mark_failed(self._remaining_to_execute())

            return _retire_and_fail

        resolved_price = slice_price
        self._emit_progress()
        return lambda: self._execute_slice(planned, resolved_price, 0.0)

    async def _dispatch_slice(
        self,
        work: Callable[[], Awaitable[None]],
        on_done: Optional[Callable[[], None]] = None,
    ) -> None:
        self._in_flight_slices += 1
        self._slice_index += 1
        try:
            await work()
        finally:
            self._in_flight_slices -= 1
            if self._status == "aborting":
                if self._in_flight_slices == 0:
                    await self._finish_abort()
            elif self._status == "running":
                self._maybe_complete()
                if on_done is not None:
                    on_done()

    def _maybe_complete(self) -> None:
        if (
            self._status != "running"
            or self._in_flight_slices > 0
            or self._current_order is not None
        ):
            return
        if self._remaining_to_execute() <= 0 or self._is_schedule_finished():
            if self._config.non_blocking:
                self._mark_failed(max(0.0, self._remaining_to_execute()))
            self._complete()

    def _schedule_next_or_complete(self) -> None:
        self._maybe_complete()
        if self._status != "running":
            return
        if self._final_boundary_ran:
            self._schedule_next(self._deps.clock.now() + FINAL_SWEEP_RETRY_MS)
            return
        if self._is_schedule_finished():
            if self._next_action_at is not None:
                self._next_action_at = None
                self._emit_progress()
            return
        self._schedule_next()

    def _consume_due_slots(self, now: int, stale_cutoff: int) -> Optional[Tuple[float, float]]:
        consumed = False
        planned = 0.0
        stale_base = 0.0
        while (
            self._consumed_slices < self._config.slice_count
            and self._slot_ats[self._consumed_slices] <= now
        ):
            slot_at = self._slot_ats[self._consumed_slices]
            slice_base = self._slot_sizes[self._consumed_slices]
            if slot_at < stale_cutoff:
                stale_base = self._round_base(stale_base + slice_base)
            else:
                planned = self._round_base(planned + slice_base)
            consumed = True
            self._consumed_slices += 1
        return (planned, stale_base) if consumed else None

    async def _execute_slice(
        self,
        slice_base: float,
        slice_price: float,
        max_resting: float,
    ) -> None:
        if self._current_order is None:
            await self._post_fresh_slice(slice_base, slice_price, max_resting)
            return

        remaining = self._remaining_to_execute()
        unfilled = self._resting_unfilled()
        if self._round_base(unfilled + slice_base) <= remaining:
            resting_delta = min(slice_base, max_resting - unfilled)
            market_part = slice_base - resting_delta
        else:
            resting_delta = remaining - slice_base - unfilled
            market_part = slice_base

        resting_delta = self._round_base(resting_delta)
        market_part = self._round_base(market_part)

        outcome, applied_growth = await self._modify_working_order(resting_delta, slice_price)
        if outcome == "failed":
            return

        if outcome == "terminal":
            if self._status != "running":
                return
            fresh_base = self._round_base(
                min(max(0.0, resting_delta - applied_growth) + market_part, self._remaining_to_execute())
            )
            if fresh_base > 0:
                await self._post_fresh_slice(fresh_base, slice_price, max_resting)
            return

        if market_part > 0:
            safe_part = self._round_base(
                min(market_part, self._remaining_to_execute() - self._resting_unfilled())
            )
            if safe_part > 0:
                await self._submit_market_order(safe_part, slice_price)

    async def _post_fresh_slice(
        self,
        slice_base: float,
        slice_price: float,
        max_resting: float,
    ) -> None:
        assert self._market is not None
        if slice_base <= 0 or self._status != "running":
            return
        min_slice = get_min_slice_size(self._market, slice_price)
        limit_part = min(slice_base, max_resting)
        market_part = self._round_base(slice_base - limit_part)

        if limit_part < min_slice:
            await self._submit_market_order(slice_base, slice_price)
            return

        await self._submit_limit_slice(limit_part, slice_price)
        if market_part > 0:
            await self._submit_market_order(market_part, slice_price)

    async def _modify_working_order(
        self,
        resting_delta: float,
        slice_price: float,
    ) -> Tuple[Literal["resting", "terminal", "failed"], float]:
        assert self._market is not None
        if self._current_order is None:
            return ("terminal", 0.0)

        working = self._current_order
        target_base = self._round_base(working.initial_base_amount + resting_delta)
        if target_base < get_min_slice_size(self._market, slice_price):
            await self._retire_working_order()
            return ("terminal" if self._current_order is None else "failed", 0.0)

        self._result_in_flight = True
        try:
            res = await self._deps.order_client.modify_order(
                ModifyOrderInput(
                    account_index=self._config.account_index,
                    market_id=self._market.market_id,
                    order_id=working.order_id,
                    client_order_index=working.client_order_index,
                    base_amount=convert_float_to_base(target_base, self._market.size_decimals),
                    price=self._get_slice_price_units(slice_price),
                    trigger_price=0,
                    is_ask=self._config.is_ask,
                )
            )
            applied_growth = max(
                0.0, self._round_base(res.order.initial_base_amount - working.initial_base_amount)
            )
            self._credit_fill(res.order, working, is_maker=True)
            return (
                "resting" if res.order.status in RESTING_STATUSES else "terminal",
                applied_growth,
            )
        except Exception as error:
            self._emit(EngineEvent(type="error", error=error))
            self._abort_if_non_retryable(error)
            return ("failed", 0.0)
        finally:
            self._result_in_flight = False

    async def _retire_working_order(self) -> None:
        if self._current_order is None:
            return
        working = self._current_order
        self._result_in_flight = True
        try:
            res = await self._deps.order_client.cancel_order(
                CancelInput(
                    account_index=self._config.account_index,
                    market_id=self._config.market_id,
                    order_id=working.order_id,
                    client_order_index=working.client_order_index,
                )
            )
            self._credit_fill(res.order, working, is_maker=True)
        except Exception as error:
            self._emit(EngineEvent(type="error", error=error))
        finally:
            self._result_in_flight = False

    def _schedule_next(self, next_at: Optional[int] = None) -> None:
        if self._status != "running":
            return
        target = self._get_next_slot_at() if next_at is None else next_at
        delay = max(0, target - self._deps.clock.now())
        self._clear_timer()
        self._next_action_at = target
        self._emit_progress()
        self._timer = self._deps.clock.set_timeout(self._execute_boundary, delay)

    def _get_next_slot_at(self) -> int:
        if self._consumed_slices < self._config.slice_count:
            return self._slot_ats[self._consumed_slices]
        return self._end_at

    def _get_reference_price(self) -> Optional[float]:
        assert self._market is not None
        style = self._get_execution_style()
        if style == "neutral":
            return self._deps.market_data.get_mid_price(self._market.market_id)
        use_ask = (style == "passive") == (self._config.is_ask == 1)
        return (
            self._deps.market_data.get_best_ask_price(self._market.market_id)
            if use_ask
            else self._deps.market_data.get_best_bid_price(self._market.market_id)
        )

    def _get_slice_price(self) -> Optional[float]:
        live_price = self._get_reference_price()
        if not live_price:
            return None
        return self._apply_protections(live_price)

    def _apply_protections(self, price: float) -> Optional[float]:
        assert self._market is not None
        index_price = self._deps.market_data.get_index_price(self._market.market_id)
        if not index_price:
            return None
        is_ask = self._config.is_ask
        capped = cap_at_bound(
            self._clamp_to_price_bound(price),
            get_index_bound_price(index_price, self._config.max_slippage_pct, is_ask),
            is_ask,
        )
        if self._config.max_index_price_distance_percent is None:
            return capped
        return cap_at_bound(
            capped,
            get_index_bound_price(index_price, self._config.max_index_price_distance_percent, is_ask),
            is_ask,
        )

    def _clamp_to_price_bound(self, price: float) -> float:
        if self._config.is_ask == 1:
            floor = self._config.min_price if self._config.min_price is not None else 0.0
            return max(price, floor)
        cap = self._config.max_price if self._config.max_price is not None else float("inf")
        return min(price, cap)

    def _get_slice_price_units(self, clamped_price: float) -> int:
        assert self._market is not None
        units = max(1, convert_float_to_base(clamped_price, self._market.price_decimals))
        if self._get_execution_style() != "aggressive":
            return units
        return units + 1 if self._config.is_ask == 1 else max(1, units - 1)

    async def _submit_limit_slice(self, base_amount: float, slice_price: float) -> None:
        assert self._market is not None
        if self._status != "running":
            return
        price = self._apply_protections(slice_price)
        if price is None:
            self._mark_failed(base_amount)
            return
        if base_amount < get_min_slice_size(self._market, price):
            await self._submit_market_order(base_amount, price)
            return
        try:
            res = await self._deps.order_client.submit_order(
                self._build_limit_order_input(base_amount, price)
            )
            self._credit_fill(res.order, None, is_maker=True)
        except Exception as error:
            self._emit(EngineEvent(type="error", error=error))
            self._abort_if_non_retryable(error)
            self._mark_failed(base_amount)

    async def _submit_market_order(
        self, base_amount: float, reference_price: float
    ) -> Optional[OrderSnapshot]:
        if self._status != "running":
            return None
        bound = self._get_protected_taker_price(reference_price)
        if bound is None:
            self._mark_failed(base_amount)
            return None
        try:
            res = await self._deps.order_client.submit_order(
                self._build_market_order_input(base_amount, bound)
            )
            self._credit_fill(res.order, None, is_maker=False)
            self._mark_failed(max(0.0, self._round_base(base_amount - res.order.filled_base_amount)))
            return res.order
        except Exception as error:
            self._emit(EngineEvent(type="error", error=error))
            self._abort_if_non_retryable(error)
            self._mark_failed(base_amount)
            return None

    def _is_reduce_only_exhausted(self, order: OrderSnapshot) -> bool:
        return self._config.reduce_only and order.status == CANCELED_REDUCE_ONLY

    def _mark_failed(self, base_amount: float) -> None:
        if self._status != "running" or base_amount <= 0.0:
            return
        self._failed_base_amount = self._round_base(self._failed_base_amount + base_amount)
        self._emit_progress()

    def _credit_fill(
        self,
        order: OrderSnapshot,
        baseline: Optional[OrderSnapshot],
        is_maker: bool = False,
    ) -> None:
        assert self._market is not None
        prev_base = baseline.filled_base_amount if baseline is not None else 0.0
        prev_quote = baseline.filled_quote_amount if baseline is not None else 0.0
        base_delta = max(0.0, order.filled_base_amount - prev_base)
        quote_delta = max(0.0, order.filled_quote_amount - prev_quote)

        self._filled_base_amount = round_number(
            self._filled_base_amount + base_delta, self._market.size_decimals
        )
        self._filled_quote_amount += quote_delta
        if is_maker:
            self._maker_base_amount = round_number(
                self._maker_base_amount + base_delta, self._market.size_decimals
            )

        if order.status in RESTING_STATUSES:
            self._current_order = order
            self._emit(EngineEvent(type="updateWorkingOrder", order=order))
        else:
            if self._current_order is not None and self._current_order.order_id == order.order_id:
                self._current_order = None
            self._emit(EngineEvent(type="removeWorkingOrder", order=order))

        self._emit_progress()

        if (
            self._remaining_to_execute() <= 0
            and self._current_order is None
            and self._in_flight_slices == 0
        ):
            self._complete()
        elif self._is_reduce_only_exhausted(order):
            self._abort(REDUCE_ONLY_EXHAUSTED_REASON)

    def _round_base(self, value: float) -> float:
        assert self._market is not None
        return round_number(value, self._market.size_decimals)

    def _get_protected_taker_price(self, reference_price: float) -> Optional[float]:
        slippage_factor = self._config.max_slippage_pct / 100.0
        pushed = (
            reference_price * (1.0 - slippage_factor)
            if self._config.is_ask == 1
            else reference_price * (1.0 + slippage_factor)
        )
        return self._apply_protections(pushed)

    def _build_limit_order_input(self, base_amount: float, clamped_price: float) -> SubmitOrderInput:
        assert self._market is not None
        return SubmitOrderInput(
            account_index=self._config.account_index,
            order_book_index=self._market.market_id,
            base_amount=convert_float_to_base(base_amount, self._market.size_decimals),
            price=self._get_slice_price_units(clamped_price),
            is_ask=self._config.is_ask,
            order_type=EngineOrderType.LIMIT,
            time_in_force=EngineTimeInForce.GOOD_TILL_TIME,
            reduce_only=1 if self._config.reduce_only else 0,
            trigger_price=0,
            order_expiry=self._deps.clock.now() + TWAP_LIMIT_ORDER_EXPIRY_MS,
            strategy_order_kind=self._get_strategy_order_kind(),
        )

    def _build_market_order_input(self, base_amount: float, bound: float) -> SubmitOrderInput:
        assert self._market is not None
        return SubmitOrderInput(
            account_index=self._config.account_index,
            order_book_index=self._market.market_id,
            base_amount=convert_float_to_base(base_amount, self._market.size_decimals),
            price=max(1, convert_float_to_base(bound, self._market.price_decimals)),
            is_ask=self._config.is_ask,
            order_type=EngineOrderType.MARKET,
            time_in_force=EngineTimeInForce.IMMEDIATE_OR_CANCEL,
            reduce_only=1 if self._config.reduce_only else 0,
            trigger_price=0,
            order_expiry=0,
            strategy_order_kind=self._get_strategy_order_kind(),
        )

    def _complete(self) -> None:
        if self._status != "running":
            return
        self._clear_timer()
        self._status = "completed"
        self._emit_progress()
        self._emit(EngineEvent(type="status", status="completed"))

    def _abort(self, reason: str) -> None:
        if self._status != "running":
            return
        self._clear_timer()
        self._next_action_at = None

        if self._in_flight_slices == 0 and self._current_order is None:
            self._finalize_abort(reason)
            return

        self._status = "aborting"
        self._abort_reason = reason
        self._emit_progress()
        self._emit(EngineEvent(type="status", status="aborting", reason=reason))

        if self._in_flight_slices == 0:
            self._spawn(self._finish_abort())

    async def _finish_abort(self) -> None:
        if self._status != "aborting":
            return
        await self._retire_working_order()
        if self._status != "aborting":
            return
        self._finalize_abort(self._abort_reason or "Stopped by user")

    def _finalize_abort(self, reason: str) -> None:
        self._clear_timer()
        self._next_action_at = None
        self._abort_reason = reason
        self._status = "aborted"
        self._emit_progress()
        self._emit(EngineEvent(type="status", status="aborted", reason=reason))

    def _abort_if_non_retryable(self, error: BaseException) -> None:
        if is_non_retryable_order_error(error):
            self._abort(format_unknown_error(error))

    def _emit_progress(self) -> None:
        self._emit(EngineEvent(type="progress", progress=self.get_progress()))

    def _clear_timer(self) -> None:
        if self._timer is not None:
            self._deps.clock.clear_timeout(self._timer)
            self._timer = None

    def _emit(self, event: EngineEvent) -> None:
        for listener in list(self._listeners):
            listener(event)

    def _emit_track(self, message: str, data: Dict[str, Any]) -> None:
        self._emit(EngineEvent(type="track", message=message, data=data))

    def get_working_orders(self) -> WorkingOrders:
        if self._current_order is not None:
            return {self._current_order.order_id: self._current_order}
        return {}
