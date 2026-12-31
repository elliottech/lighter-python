"""Unit tests for the file-by-file strategy engines and lifecycle helpers in examples/strategies/."""

from __future__ import annotations

import asyncio
from typing import Any, Callable, Dict, List, Optional

import pytest

from examples.strategies.advanced_twap_engine import AdvancedTwapEngine, TwapDeps
from examples.strategies.errors import (
    ApiError,
    OrderNotSentError,
    OrderPriceGuardError,
    VolumeQuotaExhaustedError,
    is_non_retryable_order_error,
)
from examples.strategies.iceberg_engine import IcebergDeps, IcebergEngine
from examples.strategies.limit_chase_engine import LimitChaseDeps, LimitChaseEngine
from examples.strategies.market_data import PriceSnapshot, WorkerMarketData
from examples.strategies.order_lifecycle import (
    _parse_tx_event_error,
    cancel_order_until_terminal_state,
    create_order_until,
)
from examples.strategies.planner import (
    assert_order_price_near_index,
    cap_at_bound,
    create_rng,
    get_index_bound_price,
    get_min_slice_size,
)
from examples.strategies.types import (
    AdvancedTwapConfig,
    CancelInput,
    CancelResult,
    EngineEvent,
    FillUpdate,
    IcebergConfig,
    LimitChaseConfig,
    MarketMeta,
    ModifyOrderInput,
    ModifyResult,
    OrderSnapshot,
    PriceTrigger,
    SubmitOrderInput,
    SubmitResult,
)


class FakeClock:
    def __init__(self, start_ms: int = 1_700_000_000_000) -> None:
        self._now = start_ms
        self._next_id = 1
        self._timers: Dict[int, tuple[int, Callable[[], None]]] = {}

    def now(self) -> int:
        return self._now

    def set_timeout(self, callback: Callable[[], None], delay_ms: int) -> int:
        tid = self._next_id
        self._next_id += 1
        self._timers[tid] = (self._now + max(0, int(delay_ms)), callback)
        return tid

    def clear_timeout(self, timer_id: int) -> None:
        self._timers.pop(timer_id, None)

    async def advance(self, delta_ms: int) -> None:
        target = self._now + delta_ms
        while True:
            due = [(at, tid, cb) for tid, (at, cb) in self._timers.items() if at <= target]
            if not due:
                break
            due.sort(key=lambda x: (x[0], x[1]))
            at, tid, cb = due[0]
            self._timers.pop(tid, None)
            self._now = at
            cb()
            await asyncio.sleep(0)
        self._now = target
        await asyncio.sleep(0)


class FakeOrderStore:
    def __init__(self) -> None:
        self._orders: Dict[int, OrderSnapshot] = {}
        self._listeners: Dict[int, List[Callable[[OrderSnapshot], None]]] = {}

    def get_order_by_client_index(self, client_order_index: int) -> Optional[OrderSnapshot]:
        return self._orders.get(client_order_index)

    def subscribe_order(
        self, client_order_index: int, listener: Callable[[OrderSnapshot], None]
    ) -> Callable[[], None]:
        self._listeners.setdefault(client_order_index, []).append(listener)

        def _unsub() -> None:
            lst = self._listeners.get(client_order_index)
            if lst and listener in lst:
                lst.remove(listener)

        return _unsub

    def push(self, order: OrderSnapshot) -> None:
        self._orders[order.client_order_index] = order
        for fn in list(self._listeners.get(order.client_order_index, [])):
            fn(order)


def _eth_market() -> MarketMeta:
    return MarketMeta(
        market_id=0,
        size_decimals=2,
        price_decimals=2,
        min_base_amount=0.01,
        min_quote_amount=10.0,
        is_spot=False,
    )


def _live_market_data(bid: float = 2000.0, ask: float = 2001.0, index: float = 2000.5) -> WorkerMarketData:
    md = WorkerMarketData(is_price_feed_live=lambda: True)
    md.set_market(_eth_market())
    md.apply_price(
        PriceSnapshot(
            market_id=0,
            index_price=index,
            mark_price=index,
            best_bid_price=bid,
            best_ask_price=ask,
        )
    )
    return md


# ---------------------------------------------------------------------------
# Planner & Error tests
# ---------------------------------------------------------------------------


def test_planner_price_guard_and_bounds() -> None:
    md = _live_market_data(bid=2000.0, ask=2001.0, index=2000.0)
    # Within 10%
    assert_order_price_near_index(md, 0, 219_000, is_ask=0)
    assert_order_price_near_index(md, 0, 181_000, is_ask=1)
    # Beyond 10%
    with pytest.raises(OrderPriceGuardError):
        assert_order_price_near_index(md, 0, 225_000, is_ask=0)
    with pytest.raises(OrderPriceGuardError):
        assert_order_price_near_index(md, 0, 175_000, is_ask=1)
    # Price <= 0 rejected for buys too
    with pytest.raises(OrderPriceGuardError):
        assert_order_price_near_index(md, 0, 0, is_ask=0)

    assert cap_at_bound(2100.0, 2050.0, is_ask=0) == 2050.0
    assert cap_at_bound(1900.0, 1950.0, is_ask=1) == 1950.0
    assert get_index_bound_price(2000.0, 3.0, is_ask=0) == pytest.approx(2060.0)
    assert get_index_bound_price(2000.0, 3.0, is_ask=1) == pytest.approx(1940.0)
    assert get_min_slice_size(_eth_market(), 2000.0) == pytest.approx(0.01)


def test_mulberry32_determinism() -> None:
    r1 = create_rng(12345)
    r2 = create_rng(12345)
    seq1 = [r1() for _ in range(10)]
    seq2 = [r2() for _ in range(10)]
    assert seq1 == seq2
    assert all(0.0 <= v < 1.0 for v in seq1)


def test_non_retryable_and_tx_event_error_parsing() -> None:
    assert is_non_retryable_order_error(ApiError("bad dir", code=21738))
    assert is_non_retryable_order_error(ApiError("inc pos", code=21732))
    assert is_non_retryable_order_error(ApiError("margin", code=21739))
    assert is_non_retryable_order_error(VolumeQuotaExhaustedError())
    assert not is_non_retryable_order_error(ApiError("rate limit", code=23000))

    err1 = _parse_tx_event_error('{"ae": "{\\"code\\": 21738, \\"message\\": \\"invalid reduce only direction\\"}"}')
    assert err1 is not None and err1.code == 21738
    err2 = _parse_tx_event_error("execution failed: 21732 reduce only increases position")
    assert err2 is not None and err2.code == 21732
    assert _parse_tx_event_error("ok") is None


# ---------------------------------------------------------------------------
# MarketData tests (swarm fixes: empty book side, dynamic mid, triggers)
# ---------------------------------------------------------------------------


def test_market_data_empty_book_side_and_dynamic_mid() -> None:
    md = _live_market_data(bid=2000.0, ask=2002.0, index=2001.0)
    assert md.get_mid_price(0) == pytest.approx(2001.0)

    # Update ask -> mid must NOT freeze at 2001.0
    md.apply_market_stats_patch(0, {"best_ask_price": "2006.0"})
    assert md.get_mid_price(0) == pytest.approx(2003.0)

    # Empty string / "0" clears cached price instead of keeping stale value
    md.apply_market_stats_patch(0, {"best_bid_price": ""})
    assert md.get_best_bid_price(0) is None
    assert md.get_mid_price(0) is None

    md.apply_market_stats_patch(0, {"best_bid_price": "0", "best_ask_price": "2010.0"})
    assert md.get_best_bid_price(0) is None
    assert md.get_best_ask_price(0) == pytest.approx(2010.0)


def test_market_data_trigger_validation_and_firing() -> None:
    async def _run() -> None:
        md = _live_market_data(bid=2000.0, ask=2001.0, index=2000.0)
        with pytest.raises(ValueError):
            await md.wait_for_trigger(PriceTrigger(market_id=0, source="index", operator="invalid", threshold=100.0))  # type: ignore[arg-type]

        task = asyncio.create_task(
            md.wait_for_trigger(PriceTrigger(market_id=0, source="index", operator="above", threshold=2050.0))
        )
        await asyncio.sleep(0)
        assert not task.done()
        md.apply_market_stats_patch(0, {"index_price": "2060.0"})
        await asyncio.wait_for(task, timeout=1.0)

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# OrderLifecycle tests (fast-fail on OrderNotSentError & tx_hash 21738)
# ---------------------------------------------------------------------------


def test_create_order_fast_fails_on_not_sent_and_tx_hash_21738() -> None:
    async def _run() -> None:
        from examples.strategies.types import EngineOrderType, EngineTimeInForce, StrategyOrderKind

        store = FakeOrderStore()
        order_input = SubmitOrderInput(
            account_index=1,
            order_book_index=0,
            base_amount=10,
            price=200_000,
            is_ask=1,
            order_type=EngineOrderType.LIMIT,
            time_in_force=EngineTimeInForce.POST_ONLY,
            reduce_only=1,
            trigger_price=0,
            order_expiry=0,
            strategy_order_kind=StrategyOrderKind.CHASE_LIMIT,
        )

        async def _never_found(_coi: int) -> Optional[OrderSnapshot]:
            return None

        async def _fail_not_sent(_inp: SubmitOrderInput, _coi: int) -> Optional[str]:
            raise OrderNotSentError("ws not ready")

        with pytest.raises(OrderNotSentError):
            await create_order_until(
                send_create=_fail_not_sent,
                order_store=store,
                fetch_snapshot=_never_found,
                order_input=order_input,
                client_order_index=100,
                predicate=lambda o: True,
            )

        async def _send_ok(_inp: SubmitOrderInput, _coi: int) -> Optional[str]:
            return "0xdeadbeef"

        async def _tx_21738(tx_hash: str) -> Optional[ApiError]:
            assert tx_hash == "0xdeadbeef"
            return ApiError("invalid reduce only direction", code=21738)

        with pytest.raises(ApiError) as exc_info:
            await create_order_until(
                send_create=_send_ok,
                order_store=store,
                fetch_snapshot=_never_found,
                order_input=order_input,
                client_order_index=101,
                predicate=lambda o: True,
                check_tx_error_by_hash=_tx_21738,
            )
        assert exc_info.value.code == 21738

    asyncio.run(_run())


def test_cancel_retries_after_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    import examples.strategies.order_lifecycle as ol

    monkeypatch.setattr(ol, "CANCEL_RESEND_DELAYS_MS", [10, 10])

    async def _run() -> None:
        store = FakeOrderStore()
        attempts = 0

        async def _send_cancel(_req: CancelInput) -> Optional[str]:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("transient send error")
            store.push(
                OrderSnapshot(
                    order_id="1",
                    client_order_index=200,
                    market_index=0,
                    status="canceled",
                    price=2000.0,
                    trigger_price=0.0,
                    initial_base_amount=1.0,
                    filled_base_amount=0.0,
                    filled_quote_amount=0.0,
                )
            )
            return "0xcancel"

        async def _fetch(coi: int) -> Optional[OrderSnapshot]:
            return store.get_order_by_client_index(coi)

        res = await cancel_order_until_terminal_state(
            send_cancel=_send_cancel,
            order_store=store,
            fetch_snapshot=_fetch,
            request=CancelInput(
                account_index=1,
                market_id=0,
                order_id="1",
                client_order_index=200,
            ),
        )
        assert res.status == "canceled"
        assert attempts == 2

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# LimitChaseEngine tests (swarm fix: reduce-only unrounded total_size)
# ---------------------------------------------------------------------------


def test_limit_chase_floors_total_size_and_never_submits_zero_dust() -> None:
    async def _run() -> None:
        md = _live_market_data(bid=2000.0, ask=2001.0, index=2000.5)
        clock = FakeClock()
        submitted: List[SubmitOrderInput] = []

        class FakeClient:
            async def submit_order(self, order_input: SubmitOrderInput) -> SubmitResult:
                submitted.append(order_input)
                assert order_input.base_amount > 0, "Must never submit size-0 reduce-only order!"
                return SubmitResult(
                    order=OrderSnapshot(
                        order_id="1",
                        client_order_index=1,
                        market_index=0,
                        status="filled",
                        price=order_input.price / 100.0,
                        trigger_price=0.0,
                        initial_base_amount=order_input.base_amount / 100.0,
                        filled_base_amount=order_input.base_amount / 100.0,
                        filled_quote_amount=(order_input.base_amount / 100.0) * (order_input.price / 100.0),
                    )
                )

            async def modify_order(self, order_input: ModifyOrderInput) -> ModifyResult:
                raise AssertionError("not expected")

            async def cancel_order(self, order_input: CancelInput) -> CancelResult:
                raise AssertionError("not expected")

        events: List[EngineEvent] = []
        engine = LimitChaseEngine(
            config=LimitChaseConfig(
                account_index=1,
                market_id=0,
                is_ask=1,
                total_size=1.004,
                reduce_only=True,
                max_distance_percent=0.0,
                resting_chunk_base_amount=1.00,
                reprice_interval_ms=1000,
            ),
            deps=LimitChaseDeps(market_data=md, order_client=FakeClient(), clock=clock),
            listener=events.append,
        )
        engine.start()
        await asyncio.sleep(0)
        await engine.wait_tasks()

        prog = engine.get_progress()
        assert prog.status == "completed"
        assert prog.total_base_amount == pytest.approx(1.00)
        assert prog.filled_base_amount == pytest.approx(1.00)
        assert len(submitted) == 1
        assert submitted[0].base_amount == 100

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# IcebergEngine tests (swarm fix: no double-count during reprice)
# ---------------------------------------------------------------------------


def test_iceberg_reprice_does_not_double_count_order_that_filled_mid_loop() -> None:
    async def _run() -> None:
        md = _live_market_data(bid=2000.0, ask=2001.0, index=2000.5)
        clock = FakeClock()
        engine_holder: Dict[str, IcebergEngine] = {}
        modify_calls: List[str] = []

        order_a = OrderSnapshot(
            order_id="A",
            client_order_index=10,
            market_index=0,
            status="open",
            price=1990.0,
            trigger_price=0.0,
            initial_base_amount=0.50,
            filled_base_amount=0.0,
            filled_quote_amount=0.0,
        )
        order_b = OrderSnapshot(
            order_id="B",
            client_order_index=11,
            market_index=0,
            status="open",
            price=1990.0,
            trigger_price=0.0,
            initial_base_amount=0.50,
            filled_base_amount=0.0,
            filled_quote_amount=0.0,
        )

        class FakeClient:
            async def submit_order(self, order_input: SubmitOrderInput) -> SubmitResult:
                return SubmitResult(
                    order=OrderSnapshot(
                        order_id="C",
                        client_order_index=12,
                        market_index=0,
                        status="open",
                        price=order_input.price / 100.0,
                        trigger_price=0.0,
                        initial_base_amount=order_input.base_amount / 100.0,
                        filled_base_amount=0.0,
                        filled_quote_amount=0.0,
                    )
                )

            async def modify_order(self, order_input: ModifyOrderInput) -> ModifyResult:
                modify_calls.append(order_input.order_id)
                if order_input.order_id == "A":
                    engine_holder["e"].on_fill_update(
                        FillUpdate(
                            resting_order=OrderSnapshot(
                                order_id="B",
                                client_order_index=11,
                                market_index=0,
                                status="filled",
                                price=1990.0,
                                trigger_price=0.0,
                                initial_base_amount=0.50,
                                filled_base_amount=0.50,
                                filled_quote_amount=995.0,
                            )
                        )
                    )
                    return ModifyResult(
                        order=OrderSnapshot(
                            order_id="A",
                            client_order_index=10,
                            market_index=0,
                            status="open",
                            price=order_input.price / 100.0,
                            trigger_price=0.0,
                            initial_base_amount=0.50,
                            filled_base_amount=0.0,
                            filled_quote_amount=0.0,
                        )
                    )
                raise AssertionError("Order B already filled and should NOT be modified!")

            async def cancel_order(self, order_input: CancelInput) -> CancelResult:
                return CancelResult(
                    order=OrderSnapshot(
                        order_id=order_input.order_id,
                        client_order_index=order_input.client_order_index,
                        market_index=0,
                        status="canceled",
                        price=1990.0,
                        trigger_price=0.0,
                        initial_base_amount=0.50,
                        filled_base_amount=0.0,
                        filled_quote_amount=0.0,
                    )
                )

        from examples.strategies.types import IcebergResumeState

        engine = IcebergEngine(
            config=IcebergConfig(
                account_index=1,
                market_id=0,
                is_ask=0,
                total_size=2.0,
                reduce_only=False,
                post_only=True,
                resting_chunk_base_amount=1.0,
                reprice_interval_ms=1000,
                limit_price=2000.0,
                max_resting_orders=2,
            ),
            deps=IcebergDeps(market_data=md, order_client=FakeClient(), clock=clock),
            listener=lambda _e: None,
            resume=IcebergResumeState(working_orders={"A": order_a, "B": order_b}),
        )
        engine_holder["e"] = engine
        engine.start()
        await asyncio.sleep(0)
        await engine.wait_tasks()

        assert modify_calls == ["A"]
        assert engine.get_progress().filled_base_amount == pytest.approx(0.50)

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# AdvancedTwapEngine tests (schedule sum, aggressive tick floor, non-blocking abort)
# ---------------------------------------------------------------------------


def test_twap_non_blocking_aborts_immediately_on_21738() -> None:
    async def _run() -> None:
        md = _live_market_data(bid=2000.0, ask=2001.0, index=2000.5)
        clock = FakeClock()
        calls = 0

        class FakeClient:
            async def submit_order(self, order_input: SubmitOrderInput) -> SubmitResult:
                nonlocal calls
                calls += 1
                raise ApiError("invalid reduce only direction", code=21738)

            async def modify_order(self, order_input: ModifyOrderInput) -> ModifyResult:
                raise AssertionError("not expected")

            async def cancel_order(self, order_input: CancelInput) -> CancelResult:
                raise AssertionError("not expected")

        engine = AdvancedTwapEngine(
            config=AdvancedTwapConfig(
                account_index=1,
                market_id=0,
                is_ask=1,
                total_size=1.0,
                slice_count=5,
                base_interval_ms=5_000,
                interval_jitter=0.2,
                size_jitter=0.2,
                reduce_only=True,
                max_slippage_pct=3.0,
                execution_style="aggressive",
                schedule_tolerance=0.0,
                stale_slice_window_ms=3_000,
                non_blocking=True,
            ),
            deps=TwapDeps(market_data=md, order_client=FakeClient(), clock=clock, created_at=clock.now()),
            listener=lambda _e: None,
        )
        engine.start()
        await asyncio.sleep(0)
        await engine.wait_tasks()

        assert calls == 1
        prog = engine.get_progress()
        assert prog.status == "aborted"
        assert prog.reason is not None and "21738" in prog.reason

    asyncio.run(_run())
