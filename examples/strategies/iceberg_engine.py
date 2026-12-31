"""Iceberg strategy engine.

1:1 Python port of `engine/IcebergEngine.ts`, with swarm safety fixes:
- Re-reads each order from `self._current_orders` during `_reprice_outdated_price_orders`
  so an order that filled while a previous order was modifying is never double-counted.
- Floors `total_size` to `size_decimals` step and validates inputs (`max_resting_orders > 0`,
  `resting_chunk_base_amount > 0`, `reprice_interval_ms > 0`).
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
    CancelInput,
    Clock,
    EngineEvent,
    EngineEventListener,
    EngineOrderType,
    EngineTimeInForce,
    FillUpdate,
    IcebergConfig,
    IcebergResumeState,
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

ICEBERG_ORDER_EXPIRY_MS = 60 * 60 * 1000


@dataclass
class IcebergDeps:
    market_data: MarketDataSource
    order_client: OrderClient
    clock: Clock


class IcebergEngine:
    def __init__(
        self,
        config: IcebergConfig,
        deps: IcebergDeps,
        listener: EngineEventListener,
        resume: Optional[IcebergResumeState] = None,
    ) -> None:
        self._config = config
        self._deps = deps
        self._listeners: Set[EngineEventListener] = set()
        self.on(listener)

        state = resume or IcebergResumeState()
        self._market: Optional[MarketMeta] = None
        self._timer: Optional[int] = None
        self._status: StrategyStatus = "running"
        self._abort_reason: Optional[str] = None
        self._started = False
        self._total_base_amount = float(config.total_size)
        self._filled_base_amount = float(state.filled_base_amount)
        self._filled_quote_amount = float(state.filled_quote_amount)
        self._maker_base_amount = float(state.maker_base_amount)
        self._next_action_at: Optional[int] = None
        self._current_orders: WorkingOrders = {}
        self._result_in_flight: Set[str] = set()
        self._in_flight_ops = 0
        self._resumed = resume is not None
        self._tasks: Set[asyncio.Task[Any]] = set()

        market = deps.market_data.get_market(config.market_id)
        if market is None:
            self._abort(f"Market {config.market_id} not found")
            return

        if config.max_resting_orders <= 0:
            self._abort("max_resting_orders must be positive")
            return
        if config.resting_chunk_base_amount <= 0:
            self._abort("resting_chunk_base_amount must be positive")
            return
        if config.reprice_interval_ms <= 0:
            self._abort("reprice_interval_ms must be positive")
            return

        self._market = market
        self._total_base_amount = floor_number(config.total_size, market.size_decimals)
        if self._total_base_amount <= 0:
            self._abort("total_size must be at least 1 base unit")
            return

        for order in state.working_orders.values():
            if order.status in RESTING_STATUSES:
                self._current_orders[order.order_id] = order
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
        self._spawn(self._iceberg())

    def stop(self, reason: str = "Stopped by user") -> None:
        self._abort(reason)

    def on_fill_update(self, update: FillUpdate) -> None:
        order = update.resting_order
        if (
            self._status not in ("running", "aborting")
            or order.order_id in self._result_in_flight
            or order.order_id not in self._current_orders
        ):
            return
        self._credit_fill(order, is_maker=True)

    def adopt_order(self, order: OrderSnapshot, is_maker: bool) -> None:
        if self._status != "running":
            return
        self._credit_fill(order, is_maker=is_maker)

    def _get_resting_base_amount(self) -> float:
        assert self._market is not None
        return sum(
            round_number(
                val.initial_base_amount - val.filled_base_amount,
                self._market.size_decimals,
            )
            for val in self._current_orders.values()
        )

    def _get_target_resting_size(self, chase_price: float) -> float:
        assert self._market is not None
        resting_base = self._get_resting_base_amount()
        remaining = round_number(
            self._total_base_amount - self._filled_base_amount - resting_base,
            self._market.size_decimals,
        )
        top_up = round_number(
            self._config.resting_chunk_base_amount - resting_base,
            self._market.size_decimals,
        )
        if remaining <= 0 or top_up <= 0:
            return 0.0

        min_slice_size = round_number(
            get_min_slice_size(self._market, chase_price) * 1.2,
            self._market.size_decimals,
        )
        target_size = min(top_up, remaining)
        remaining_after = round_number(remaining - target_size, self._market.size_decimals)
        if 0 < remaining_after < min_slice_size:
            return remaining
        return target_size

    def _schedule_next(self) -> None:
        if self._status != "running" or self._timer is not None:
            return
        self._next_action_at = self._deps.clock.now() + self._config.reprice_interval_ms
        self._emit_progress()

        def _fire() -> None:
            self._timer = None
            self._spawn(self._iceberg())

        self._timer = self._deps.clock.set_timeout(_fire, self._config.reprice_interval_ms)

    async def _iceberg(self) -> None:
        assert self._market is not None
        if self._status != "running":
            return

        await self._reprice_outdated_price_orders()

        if self._status != "running":
            return

        if self._filled_base_amount >= self._total_base_amount:
            self._complete()
            return

        price = self._get_target_price()
        if price is None:
            self._schedule_next()
            return

        resting_orders_count = len(self._current_orders)
        base_amount_to_place = self._get_target_resting_size(price)
        min_slice_size = get_min_slice_size(self._market, price)

        if 0 < base_amount_to_place < min_slice_size and resting_orders_count == 0:
            await self._submit_final_market_order(base_amount_to_place)
            return

        resting_base = self._get_resting_base_amount()
        remaining = round_number(
            self._total_base_amount - self._filled_base_amount - resting_base,
            self._market.size_decimals,
        )
        min_resting_order_threshold = max(
            round_number(
                self._config.resting_chunk_base_amount / self._config.max_resting_orders,
                self._market.size_decimals,
            ),
            min_slice_size,
        )

        if resting_orders_count >= self._config.max_resting_orders:
            self._schedule_next()
            return

        if base_amount_to_place <= 0:
            self._schedule_next()
            return

        if base_amount_to_place < min_resting_order_threshold and (
            base_amount_to_place != remaining or base_amount_to_place < min_slice_size
        ):
            self._schedule_next()
            return

        base_units = convert_float_to_base(base_amount_to_place, self._market.size_decimals)
        if base_units <= 0:
            self._schedule_next()
            return

        self._in_flight_ops += 1
        try:
            res = await self._deps.order_client.submit_order(
                SubmitOrderInput(
                    account_index=self._config.account_index,
                    order_book_index=self._market.market_id,
                    base_amount=base_units,
                    price=max(1, convert_float_to_base(price, self._market.price_decimals)),
                    is_ask=self._config.is_ask,
                    order_type=EngineOrderType.LIMIT,
                    time_in_force=(
                        EngineTimeInForce.POST_ONLY
                        if self._config.post_only
                        else EngineTimeInForce.GOOD_TILL_TIME
                    ),
                    reduce_only=1 if self._config.reduce_only else 0,
                    trigger_price=0,
                    order_expiry=self._deps.clock.now() + ICEBERG_ORDER_EXPIRY_MS,
                    strategy_order_kind=StrategyOrderKind.ICEBERG,
                )
            )
            self._credit_fill(res.order, is_maker=True)
        except Exception as error:
            self._emit(EngineEvent(type="error", error=error))
            self._abort_if_non_retryable(error)
        finally:
            self._in_flight_ops -= 1
            if self._in_flight_ops == 0:
                await self._finish_abort()

        self._schedule_next()

    async def _submit_final_market_order(self, base_amount: float) -> None:
        assert self._market is not None
        base_units = convert_float_to_base(base_amount, self._market.size_decimals)
        if base_units <= 0:
            self._complete()
            return

        ref = (
            self._deps.market_data.get_best_bid_price(self._market.market_id)
            if self._config.is_ask == 1
            else self._deps.market_data.get_best_ask_price(self._market.market_id)
        )
        index_price = self._deps.market_data.get_index_price(self._market.market_id)

        if (
            not ref
            or not index_price
            or cap_at_bound(ref, self._config.limit_price, self._config.is_ask) != ref
        ):
            self._schedule_next()
            return

        worst_price = cap_at_bound(
            cap_at_bound(
                compute_worst_execution_price(
                    PER_SLICE_SLIPPAGE_PCT, self._config.is_ask == 1, ref
                ),
                get_index_bound_price(index_price, PER_SLICE_SLIPPAGE_PCT, self._config.is_ask),
                self._config.is_ask,
            ),
            self._config.limit_price,
            self._config.is_ask,
        )
        round_fn = ceil_number if self._config.is_ask == 1 else floor_number
        bound = round_fn(worst_price, self._market.price_decimals)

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
                    strategy_order_kind=StrategyOrderKind.ICEBERG,
                )
            )
            self._credit_fill(res.order, is_maker=False)
            if self._status != "running":
                return
        except Exception as error:
            self._emit(EngineEvent(type="error", error=error))
            self._abort_if_non_retryable(error)
        finally:
            self._in_flight_ops -= 1
            if self._in_flight_ops == 0:
                await self._finish_abort()

        self._schedule_next()

    async def _reprice_outdated_price_orders(self) -> None:
        assert self._market is not None
        # Iterate over IDs and re-read from self._current_orders each step so an order
        # that filled while a previous modify was awaiting is skipped (prevents double-count).
        for order_id in list(self._current_orders.keys()):
            if self._status != "running":
                return
            order_to_reprice = self._current_orders.get(order_id)
            if order_to_reprice is None:
                continue
            new_price = self._get_target_price()
            index_bound = self._get_index_bound()
            if new_price is None or index_bound is None:
                return
            order_price = order_to_reprice.price
            is_outdated = (
                (order_price > new_price if self._config.is_ask == 1 else order_price < new_price)
                or cap_at_bound(order_price, index_bound, self._config.is_ask) != order_price
            )
            if not is_outdated:
                continue

            self._in_flight_ops += 1
            self._result_in_flight.add(order_id)
            try:
                res = await self._deps.order_client.modify_order(
                    ModifyOrderInput(
                        account_index=self._config.account_index,
                        market_id=self._market.market_id,
                        order_id=order_to_reprice.order_id,
                        client_order_index=order_to_reprice.client_order_index,
                        base_amount=convert_float_to_base(
                            order_to_reprice.initial_base_amount, self._market.size_decimals
                        ),
                        price=max(1, convert_float_to_base(new_price, self._market.price_decimals)),
                        trigger_price=0,
                        is_ask=self._config.is_ask,
                    )
                )
                self._credit_fill(res.order, is_maker=True)
            except Exception as error:
                self._emit(EngineEvent(type="error", error=error))
                self._abort_if_non_retryable(error)
                return
            finally:
                self._result_in_flight.discard(order_id)
                self._in_flight_ops -= 1
                if self._in_flight_ops == 0:
                    await self._finish_abort()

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

        if self._in_flight_ops == 0 and not self._current_orders:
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
        await self._cancel_working_orders()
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

    async def _cancel_working_orders(
        self, working_orders: Optional[WorkingOrders] = None
    ) -> None:
        assert self._market is not None
        targets = list((working_orders if working_orders is not None else self._current_orders).values())

        async def _cancel_one(working_order: OrderSnapshot) -> None:
            assert self._market is not None
            self._result_in_flight.add(working_order.order_id)
            try:
                res = await self._deps.order_client.cancel_order(
                    CancelInput(
                        account_index=self._config.account_index,
                        market_id=self._market.market_id,
                        order_id=working_order.order_id,
                        client_order_index=working_order.client_order_index,
                    )
                )
                self._credit_fill(res.order, is_maker=True)
            except Exception as error:
                self._emit(EngineEvent(type="error", error=error))
            finally:
                self._result_in_flight.discard(working_order.order_id)

        if targets:
            await asyncio.gather(*(_cancel_one(o) for o in targets), return_exceptions=True)

    def _is_reduce_only_exhausted(self, order: OrderSnapshot) -> bool:
        return self._config.reduce_only and order.status == CANCELED_REDUCE_ONLY

    def _credit_fill(self, order: OrderSnapshot, is_maker: bool = False) -> None:
        assert self._market is not None
        baseline = self._current_orders.get(order.order_id)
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
            self._current_orders = {**self._current_orders, order.order_id: order}
            self._emit(EngineEvent(type="updateWorkingOrder", order=order))
        else:
            if baseline is not None:
                self._current_orders = {
                    k: v for k, v in self._current_orders.items() if k != order.order_id
                }
            self._emit(EngineEvent(type="removeWorkingOrder", order=order))

        self._emit_progress()

        if self._filled_base_amount >= self._total_base_amount:
            self._complete()
        elif self._is_reduce_only_exhausted(order):
            self._abort(REDUCE_ONLY_EXHAUSTED_REASON)

    def _get_crossing_price(self) -> Optional[float]:
        assert self._market is not None
        if not self._config.post_only:
            return self._config.limit_price
        price = (
            self._deps.market_data.get_best_ask_price(self._market.market_id)
            if self._config.is_ask == 1
            else self._deps.market_data.get_best_bid_price(self._market.market_id)
        )
        if price is None:
            return None
        return round_number(price, self._market.price_decimals)

    def _get_index_bound(self) -> Optional[float]:
        assert self._market is not None
        index_price = self._deps.market_data.get_index_price(self._market.market_id)
        if not index_price:
            return None
        return get_index_bound_price(index_price, PER_SLICE_SLIPPAGE_PCT, self._config.is_ask)

    def _get_target_price(self) -> Optional[float]:
        assert self._market is not None
        crossing_price = self._get_crossing_price()
        index_bound = self._get_index_bound()
        if crossing_price is None or index_bound is None:
            return None
        round_fn = ceil_number if self._config.is_ask == 1 else floor_number
        chosen = (
            max(self._config.limit_price, crossing_price)
            if self._config.is_ask == 1
            else min(self._config.limit_price, crossing_price)
        )
        return round_fn(
            cap_at_bound(chosen, index_bound, self._config.is_ask),
            self._market.price_decimals,
        )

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
        return dict(self._current_orders)
