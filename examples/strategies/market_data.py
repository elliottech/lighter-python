"""Live market metadata and price cache for strategy engines.

1:1 Python port of `worker/WorkerMarketData.ts` plus trigger evaluation from `worker/strategyTrigger.ts`.
"""

from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Set

import lighter

from .types import MarketMeta, PriceTrigger

MARKET_METAS_RETRY_DELAYS_S = [0.0, 2.0, 4.0, 8.0, 16.0]
VALID_TRIGGER_SOURCES = {"index", "mark", "mid", "best-bid", "best-ask"}
VALID_TRIGGER_OPERATORS = {"above", "below"}


def positive_price(value: Any) -> Optional[float]:
    """Return finite positive float, or None for empty/zero/invalid values."""
    if value is None or value == "":
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) and num > 0.0 else None


@dataclass
class PriceSnapshot:
    market_id: int
    index_price: Optional[float] = None
    mark_price: Optional[float] = None
    mid_price: Optional[float] = None
    best_bid_price: Optional[float] = None
    best_ask_price: Optional[float] = None


class WorkerMarketData:
    """In-memory MarketDataSource fed by REST order_book_details and WS market_stats."""

    def __init__(self, is_price_feed_live: Callable[[], bool] = lambda: True) -> None:
        self._is_price_feed_live = is_price_feed_live
        self._markets: Dict[int, MarketMeta] = {}
        self._prices: Dict[int, PriceSnapshot] = {}
        self._price_listeners: Dict[int, Set[Callable[[], None]]] = {}

    async def initialize_market_metas(self, api_client: lighter.ApiClient) -> None:
        last_error: Optional[Exception] = None
        for delay_s in MARKET_METAS_RETRY_DELAYS_S:
            if delay_s > 0:
                await asyncio.sleep(delay_s)
            try:
                await self._load_market_metas(api_client)
                return
            except Exception as exc:
                last_error = exc
        if last_error is not None:
            raise last_error

    async def _load_market_metas(self, api_client: lighter.ApiClient) -> None:
        details = await lighter.OrderApi(api_client).order_book_details()
        for detail in details.order_book_details or []:
            self.set_market(
                MarketMeta(
                    market_id=int(detail.market_id),
                    size_decimals=int(detail.size_decimals),
                    price_decimals=int(detail.price_decimals),
                    min_base_amount=float(detail.min_base_amount),
                    min_quote_amount=float(detail.min_quote_amount),
                    is_spot=False,
                )
            )
        for spot_detail in details.spot_order_book_details or []:
            self.set_market(
                MarketMeta(
                    market_id=int(spot_detail.market_id),
                    size_decimals=int(spot_detail.size_decimals),
                    price_decimals=int(spot_detail.price_decimals),
                    min_base_amount=float(spot_detail.min_base_amount),
                    min_quote_amount=float(spot_detail.min_quote_amount),
                    is_spot=True,
                )
            )

    def set_market(self, market: MarketMeta) -> None:
        self._markets[market.market_id] = market

    def has_market(self, market_id: int) -> bool:
        return market_id in self._markets

    def apply_price(self, snapshot: PriceSnapshot) -> None:
        self._prices[snapshot.market_id] = PriceSnapshot(
            market_id=snapshot.market_id,
            index_price=positive_price(snapshot.index_price),
            mark_price=positive_price(snapshot.mark_price),
            mid_price=positive_price(snapshot.mid_price),
            best_bid_price=positive_price(snapshot.best_bid_price),
            best_ask_price=positive_price(snapshot.best_ask_price),
        )
        self._notify_listeners(snapshot.market_id)

    def apply_market_stats_patch(self, market_id: int, stats: Dict[str, Any]) -> None:
        """Apply a full or partial WS market_stats / spot_market_stats payload."""
        current = self._prices.get(market_id) or PriceSnapshot(market_id=market_id)
        if "index_price" in stats:
            current.index_price = positive_price(stats["index_price"])
        if "mark_price" in stats:
            current.mark_price = positive_price(stats["mark_price"])
        if "mid_price" in stats:
            current.mid_price = positive_price(stats["mid_price"])
        if "best_bid_price" in stats:
            current.best_bid_price = positive_price(stats["best_bid_price"])
        if "best_ask_price" in stats:
            current.best_ask_price = positive_price(stats["best_ask_price"])
        self._prices[market_id] = current
        self._notify_listeners(market_id)

    def _notify_listeners(self, market_id: int) -> None:
        listeners = self._price_listeners.get(market_id)
        if listeners:
            for listener in list(listeners):
                listener()

    def recheck_prices(self) -> None:
        for listeners in list(self._price_listeners.values()):
            for listener in list(listeners):
                listener()

    def clear_prices(self) -> None:
        self._prices.clear()

    def clear_price(self, market_id: int) -> None:
        self._prices.pop(market_id, None)

    def _live_price(self, market_id: int) -> Optional[PriceSnapshot]:
        if not self._is_price_feed_live():
            return None
        return self._prices.get(market_id)

    def has_price(self, market_id: int) -> bool:
        price = self._live_price(market_id)
        if price is None:
            return False
        return (
            price.index_price is not None
            or price.mark_price is not None
            or price.mid_price is not None
            or (price.best_bid_price is not None and price.best_ask_price is not None)
        )

    async def wait_for_price(self, market_id: int, timeout_s: Optional[float] = 15.0) -> None:
        if self.has_price(market_id):
            return
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[None] = loop.create_future()

        def _listener() -> None:
            if not fut.done() and self.has_price(market_id):
                fut.set_result(None)

        listeners = self._price_listeners.setdefault(market_id, set())
        listeners.add(_listener)
        try:
            if self.has_price(market_id):
                return
            if timeout_s is None:
                await fut
            else:
                await asyncio.wait_for(fut, timeout=timeout_s)
        finally:
            listeners.discard(_listener)
            if not listeners:
                self._price_listeners.pop(market_id, None)

    def _read_trigger_source(self, trigger: PriceTrigger) -> Optional[float]:
        mid = trigger.market_id
        if trigger.source == "index":
            return self.get_index_price(mid)
        if trigger.source == "mark":
            return self.get_mark_price(mid)
        if trigger.source == "mid":
            return self.get_mid_price(mid)
        if trigger.source == "best-bid":
            return self.get_best_bid_price(mid)
        if trigger.source == "best-ask":
            return self.get_best_ask_price(mid)
        return None

    async def wait_for_trigger(self, trigger: PriceTrigger) -> float:
        """Armed state: wait until trigger.source on trigger.market_id crosses threshold."""
        if trigger.source not in VALID_TRIGGER_SOURCES:
            raise ValueError(f"Invalid trigger source: {trigger.source!r}")
        if trigger.operator not in VALID_TRIGGER_OPERATORS:
            raise ValueError(f"Invalid trigger operator: {trigger.operator!r}")
        if not math.isfinite(trigger.threshold) or trigger.threshold <= 0:
            raise ValueError(f"Invalid trigger threshold: {trigger.threshold!r}")

        def _check() -> Optional[float]:
            val = self._read_trigger_source(trigger)
            if val is None:
                return None
            if trigger.operator == "above" and val >= trigger.threshold:
                return val
            if trigger.operator == "below" and val <= trigger.threshold:
                return val
            return None

        hit = _check()
        if hit is not None:
            return hit

        loop = asyncio.get_running_loop()
        fut: asyncio.Future[float] = loop.create_future()

        def _listener() -> None:
            if fut.done():
                return
            val = _check()
            if val is not None:
                fut.set_result(val)

        listeners = self._price_listeners.setdefault(trigger.market_id, set())
        listeners.add(_listener)
        try:
            hit = _check()
            if hit is not None:
                return hit
            return await fut
        finally:
            listeners.discard(_listener)
            if not listeners:
                self._price_listeners.pop(trigger.market_id, None)

    def get_market(self, market_id: int) -> Optional[MarketMeta]:
        return self._markets.get(market_id)

    def get_index_price(self, market_id: int) -> Optional[float]:
        price = self._live_price(market_id)
        return price.index_price if price is not None else None

    def get_mark_price(self, market_id: int) -> Optional[float]:
        price = self._live_price(market_id)
        return price.mark_price if price is not None else None

    def get_mid_price(self, market_id: int) -> Optional[float]:
        price = self._live_price(market_id)
        if price is None:
            return None
        if price.mid_price is not None:
            return price.mid_price
        if price.best_bid_price is not None and price.best_ask_price is not None:
            return (price.best_bid_price + price.best_ask_price) / 2.0
        return None

    def get_best_bid_price(self, market_id: int) -> Optional[float]:
        price = self._live_price(market_id)
        return price.best_bid_price if price is not None else None

    def get_best_ask_price(self, market_id: int) -> Optional[float]:
        price = self._live_price(market_id)
        return price.best_ask_price if price is not None else None
