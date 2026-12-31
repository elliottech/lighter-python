"""Limit-chase strategy engine.

1:1 Python port of `engine/LimitChaseEngine.ts`, with swarm safety fixes:
- Floors `total_size` to the market's `size_decimals` step and rejects <= 0
  (prevents reduce-only dust orders of size 0 from closing the entire position).
- Monotonic fill-crediting guard against out-of-order snapshots.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Set

from .errors import (
    REDUCE_ONLY_EXHAUSTED_REASON,
    format_unknown_error,
    is_non_retryable_order_error,
)
from .planner import PER_SLICE_SLIPPAGE_PCT, cap_at_bound, get_index_bound_price, get_min_slice_size
from .types import (
    CANCELED_REDUCE_ONLY,
    RESTING_STATUSES,
    STATUS_FILLED,
    CancelInput,
    ChaseResumeState,
    Clock,
    EngineEvent,
    EngineEventListener,
    EngineOrderType,
    EngineTimeInForce,
    FillUpdate,
    LimitChaseConfig,
    MarketDataSource,
    MarketMeta,
    ModifyOrderInput,
    OrderClient,
    OrderSnapshot,
    StrategyOrderKind,
    StrategyProgress,
    StrategyStatus,
    SubmitOrderInput,
    WorkingOrders,
    ceil_number,
    compute_worst_execution_price,
    convert_float_to_base,
    floor_number,
    round_number,
)

RESUBMITTABLE_TERMINAL_STATUSES: Set[str] = {
    "canceled",
    "canceled-post-only",
    "canceled-self-trade",
    "canceled-expired",
}

LIMIT_CHASE_ORDER_EXPIRY_MS = 60 * 60 * 1000


@dataclass
class LimitChaseDeps:
    market_data: MarketDataSource
    order_client: OrderClient
    clock: Clock


class LimitChaseEngine:
    def __init__(
        self,
        config: LimitChaseConfig,
        deps: LimitChaseDeps,
        listener: EngineEventListener,
        resume: Optional[ChaseResumeState] = None,
    ) -> None:
        self._config = config
        self._deps = deps
        self._listeners: Set[EngineEventListener] = set()
        self.on(listener)

        state = resume or ChaseResumeState()
        self._market: Optional[MarketMeta] = None
        self._timer: Optional[int] = None
        self._status: StrategyStatus = "running"
        self._abort_reason: Optional[str] = None
        self._total_base_amount = float(config.total_size)
        self._filled_base_amount = float(state.filled_base_amount)
        self._filled_quote_amount = float(state.filled_quote_amount)
        self._maker_base_amount = float(state.maker_base_amount)
        self._next_action_at: Optional[int] = None
        self._current_order: Optional[OrderSnapshot] = None
        self._result_in_flight = False
        self._in_flight_ops = 0
        self._resumed = resume is not None
        self._started = False
        self._tasks: Set[asyncio.Task[Any]] = set()

        market = deps.market_data.get_market(config.market_id)
        resumed_orders = list(state.working_orders.values())

        if len(resumed_orders) > 1:
            self._abort("Too many working orders")
            return

        if market is None:
            self._abort(f"Market {config.market_id} not found")
            return

        if config.reprice_interval_ms <= 0:
            self._abort("reprice_interval_ms must be positive")
            return

        self._market = market
        self._total_base_amount = floor_number(config.total_size, market.size_decimals)
        if self._total_base_amount <= 0:
            self._abort("total_size must be at least 1 base unit")
            return

        if resumed_orders and resumed_orders[0].status in RESTING_STATUSES:
            self._current_order = resumed_orders[0]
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
        )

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
                "resumed": self._resumed,
            },
        )
        self._spawn(self._chase())

    def stop(self, reason: str = "Stopped by user") -> None:
        self._abort(reason)

    def on_fill_update(self, update: FillUpdate) -> None:
        if (
            (self._status not in ("running", "aborting"))
            or self._result_in_flight
            or self._current_order is None
            or update.resting_order.order_id != self._current_order.order_id
        ):
            return

        self._credit_fill(update.resting_order, self._current_order, is_maker=True)

        if (
            self._status == "running"
            and self._started
            and self._should_resubmit_after(update.resting_order)
        ):
            self._clear_timeout()
            self._spawn(self._submit_remaining())

    def adopt_order(self, order: OrderSnapshot, is_maker: bool) -> None:
        if self._status != "running":
            return
        self._credit_fill(order, None, is_maker=is_maker)

    def _should_resubmit_after(self, order: OrderSnapshot) -> bool:
        return order.status in RESUBMITTABLE_TERMINAL_STATUSES or order.status == STATUS_FILLED

    def _get_target_resting_size(self, chase_price: float) -> float:
        assert self._market is not None
        remaining = round_number(
            self._total_base_amount - self._filled_base_amount,
            self._market.size_decimals,
        )
        chunk = max(
            round_number(self._config.resting_chunk_base_amount, self._market.size_decimals),
            get_min_slice_size(self._market, chase_price),
        )
        return min(chunk, remaining)

    async def _submit_remaining(self) -> None:
        assert self._market is not None
        if self._status != "running":
            return

        if self._filled_base_amount >= self._total_base_amount:
            self._complete()
            return

        chase_price = self._get_current_chase_price()
        if chase_price is None:
            self._schedule_next()
            return

        remaining = round_number(
            self._total_base_amount - self._filled_base_amount,
            self._market.size_decimals,
        )
        if remaining <= 0:
            self._complete()
            return

        if remaining < get_min_slice_size(self._market, chase_price):
            await self._submit_final_market_order()
            return

        try:
            await self._submit_working_order(chase_price, self._get_target_resting_size(chase_price))
        except Exception as error:
            self._emit(EngineEvent(type="error", error=error))
            self._abort_if_non_retryable(error)
            self._schedule_next()

    def _schedule_next(self) -> None:
        if self._status != "running":
            return
        self._clear_timeout()
        self._next_action_at = self._deps.clock.now() + self._config.reprice_interval_ms
        self._emit_progress()
        self._timer = self._deps.clock.set_timeout(
            lambda: self._spawn(self._chase()),
            self._config.reprice_interval_ms,
        )

    async def _chase(self) -> None:
        assert self._market is not None
        if self._status != "running":
            return
        if self._current_order is None:
            await self._submit_remaining()
            return

        chase_price = self._get_current_chase_price()
        if chase_price is None:
            self._schedule_next()
            return

        if chase_price == self._current_order.price:
            self._schedule_next()
            return

        working = self._current_order
        self._in_flight_ops += 1
        self._result_in_flight = True
        try:
            res = await self._deps.order_client.modify_order(
                ModifyOrderInput(
                    account_index=self._config.account_index,
                    market_id=self._market.market_id,
                    order_id=working.order_id,
                    client_order_index=working.client_order_index,
                    base_amount=convert_float_to_base(
                        working.initial_base_amount, self._market.size_decimals
                    ),
                    price=max(1, convert_float_to_base(chase_price, self._market.price_decimals)),
                    trigger_price=0,
                    is_ask=self._config.is_ask,
                )
            )
            self._credit_fill(res.order, working, is_maker=True)
            self._result_in_flight = False

            if self._status == "running" and self._should_resubmit_after(res.order):
                await self._submit_remaining()
                return
        except Exception as error:
            self._emit(EngineEvent(type="error", error=error))
            self._abort_if_non_retryable(error)
        finally:
            self._result_in_flight = False
            self._in_flight_ops -= 1
            if self._in_flight_ops == 0:
                await self._finish_abort()

        self._schedule_next()

    def _get_current_chase_price(self) -> Optional[float]:
        assert self._market is not None
        ref = (
            self._deps.market_data.get_best_ask_price(self._market.market_id)
            if self._config.is_ask == 1
            else self._deps.market_data.get_best_bid_price(self._market.market_id)
        )
        return self._compute_bounded_price(
            ref,
            self._config.max_distance_percent,
            self._config.is_ask != 1,
        )

    def _compute_bounded_price(
        self,
        reference_price: Optional[float],
        percent: float,
        is_short: bool,
    ) -> Optional[float]:
        assert self._market is not None
        if reference_price is None:
            return None

        index_price = self._deps.market_data.get_index_price(self._market.market_id)
        if not index_price:
            return None

        is_ask = self._config.is_ask
        round_fn = ceil_number if is_ask == 1 else floor_number

        bounded = cap_at_bound(
            compute_worst_execution_price(percent, is_short, reference_price),
            get_index_bound_price(index_price, PER_SLICE_SLIPPAGE_PCT, is_ask),
            is_ask,
        )
        if self._config.max_index_price_distance_percent is not None:
            bounded = cap_at_bound(
                bounded,
                get_index_bound_price(
                    index_price, self._config.max_index_price_distance_percent, is_ask
                ),
                is_ask,
            )
        return round_fn(bounded, self._market.price_decimals)

    def _build_order_input(self, human_price: float, base_amount: float) -> SubmitOrderInput:
        assert self._market is not None
        return SubmitOrderInput(
            account_index=self._config.account_index,
            order_book_index=self._market.market_id,
            base_amount=convert_float_to_base(base_amount, self._market.size_decimals),
            price=max(1, convert_float_to_base(human_price, self._market.price_decimals)),
            is_ask=self._config.is_ask,
            order_type=EngineOrderType.LIMIT,
            time_in_force=EngineTimeInForce.POST_ONLY,
            reduce_only=1 if self._config.reduce_only else 0,
            trigger_price=0,
            order_expiry=self._deps.clock.now() + LIMIT_CHASE_ORDER_EXPIRY_MS,
            strategy_order_kind=StrategyOrderKind.CHASE_LIMIT,
        )

    async def _submit_working_order(self, human_price: float, base_amount: float) -> None:
        if self._status != "running":
            return
        self._in_flight_ops += 1
        try:
            res = await self._deps.order_client.submit_order(
                self._build_order_input(human_price, base_amount)
            )
            self._credit_fill(res.order, None, is_maker=True)
        finally:
            self._in_flight_ops -= 1
            if self._in_flight_ops == 0:
                await self._finish_abort()

        self._schedule_next()

    async def _submit_final_market_order(self) -> None:
        assert self._market is not None
        remaining = round_number(
            self._total_base_amount - self._filled_base_amount,
            self._market.size_decimals,
        )
        base_units = convert_float_to_base(remaining, self._market.size_decimals)
        if base_units <= 0:
            self._complete()
            return

        ref = (
            self._deps.market_data.get_best_bid_price(self._market.market_id)
            if self._config.is_ask == 1
            else self._deps.market_data.get_best_ask_price(self._market.market_id)
        )
        bound = self._compute_bounded_price(ref, PER_SLICE_SLIPPAGE_PCT, self._config.is_ask == 1)
        if bound is None:
            self._complete()
            return

        self._in_flight_ops += 1
        try:
            res = await self._deps.order_client.submit_order(
                SubmitOrderInput(
                    account_index=self._config.account_index,
                    order_book_index=self._market.market_id,
                    base_amount=base_units,
                    price=max(1, convert_float_to_base(bound, self._market.price_decimals)),
                    is_ask=self._config.is_ask,
                    order_type=EngineOrderType.MARKET,
                    time_in_force=EngineTimeInForce.IMMEDIATE_OR_CANCEL,
                    reduce_only=1 if self._config.reduce_only else 0,
                    trigger_price=0,
                    order_expiry=0,
                    strategy_order_kind=StrategyOrderKind.CHASE_LIMIT,
                )
            )
            self._credit_fill(res.order, None, is_maker=False)
        except Exception as error:
            self._emit(EngineEvent(type="error", error=error))
            self._abort_if_non_retryable(error)
        finally:
            self._in_flight_ops -= 1
            if self._in_flight_ops == 0:
                await self._finish_abort()

        self._complete()

    def _complete(self) -> None:
        if self._status != "running":
            return
        self._clear_timeout()
        self._status = "completed"
        self._emit_progress()
        self._emit(EngineEvent(type="status", status="completed"))

    def _abort(self, reason: str) -> None:
        if self._status != "running":
            return
        self._clear_timeout()
        self._next_action_at = None

        if self._in_flight_ops == 0 and self._current_order is None:
            self._finalize_abort(reason)
            return

        self._status = "aborting"
        self._abort_reason = reason
        self._emit_progress()
        self._emit(EngineEvent(type="status", status="aborting", reason=reason))

        if self._in_flight_ops == 0:
            self._spawn(self._finish_abort())

    async def _finish_abort(self) -> None:
        if self._status != "aborting":
            return
        await self._cancel_working_order()
        if self._status != "aborting":
            return
        self._finalize_abort(self._abort_reason or "Stopped by user")

    def _finalize_abort(self, reason: str) -> None:
        self._clear_timeout()
        self._next_action_at = None
        self._abort_reason = reason
        self._status = "aborted"
        self._emit_progress()
        self._emit(EngineEvent(type="status", status="aborted", reason=reason))

    def _abort_if_non_retryable(self, error: BaseException) -> None:
        if is_non_retryable_order_error(error):
            self._abort(format_unknown_error(error))

    async def _cancel_working_order(
        self, working_order: Optional[OrderSnapshot] = None
    ) -> None:
        assert self._market is not None
        target = working_order if working_order is not None else self._current_order
        if target is None:
            return
        self._result_in_flight = True
        try:
            res = await self._deps.order_client.cancel_order(
                CancelInput(
                    account_index=self._config.account_index,
                    market_id=self._market.market_id,
                    order_id=target.order_id,
                    client_order_index=target.client_order_index,
                )
            )
            self._credit_fill(res.order, target, is_maker=True)
        except Exception as error:
            self._emit(EngineEvent(type="error", error=error))
        finally:
            self._result_in_flight = False

    def _is_reduce_only_exhausted(self, order: OrderSnapshot) -> bool:
        return self._config.reduce_only and order.status == CANCELED_REDUCE_ONLY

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

        if self._filled_base_amount >= self._total_base_amount:
            self._complete()
        elif self._is_reduce_only_exhausted(order):
            self._abort(REDUCE_ONLY_EXHAUSTED_REASON)

    def _emit_progress(self) -> None:
        self._emit(EngineEvent(type="progress", progress=self.get_progress()))

    def _clear_timeout(self) -> None:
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
