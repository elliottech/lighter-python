from decimal import Decimal
import logging
from typing import Any, Dict, Iterable, Optional

log = logging.getLogger(__name__)


class OrderBook:
    """In-memory L2 order book updated from subscribed/order_book + update/order_book."""

    def __init__(self) -> None:
        self.bids: Dict[Decimal, Decimal] = {}
        self.asks: Dict[Decimal, Decimal] = {}
        self.last_nonce: Optional[int] = None
        self.ready: bool = False

    def reset(self) -> None:
        self.bids.clear()
        self.asks.clear()
        self.last_nonce = None
        self.ready = False

    def apply_snapshot(self, data: Dict[str, Any]) -> None:
        self.bids.clear()
        self.asks.clear()
        self._apply_levels(self.bids, data.get("bids") or [])
        self._apply_levels(self.asks, data.get("asks") or [])
        nonce = data.get("nonce")
        self.last_nonce = int(nonce) if nonce is not None else None
        self.ready = True

    def apply_delta(self, data: Dict[str, Any]) -> bool:
        """Apply a price-level delta. Returns False if a nonce gap was detected."""
        if not self.ready:
            return False

        begin_nonce = data.get("begin_nonce")
        if begin_nonce is not None and self.last_nonce is not None:
            if int(begin_nonce) != self.last_nonce:
                log.warning(
                    "Order book nonce gap (expected begin_nonce=%s, got %s); resetting book",
                    self.last_nonce,
                    begin_nonce,
                )
                self.reset()
                return False

        self._apply_levels(self.bids, data.get("bids") or [])
        self._apply_levels(self.asks, data.get("asks") or [])
        nonce = data.get("nonce")
        if nonce is not None:
            self.last_nonce = int(nonce)
        return True

    def best_bid(
        self,
        own_price: Optional[Decimal] = None,
        own_size: Decimal = Decimal("0"),
    ) -> Optional[Decimal]:
        return self._best_level(self.bids, reverse=True, own_price=own_price, own_size=own_size)

    def best_ask(
        self,
        own_price: Optional[Decimal] = None,
        own_size: Decimal = Decimal("0"),
    ) -> Optional[Decimal]:
        return self._best_level(self.asks, reverse=False, own_price=own_price, own_size=own_size)

    @staticmethod
    def _apply_levels(side: Dict[Decimal, Decimal], levels: Iterable[Dict[str, Any]]) -> None:
        for level in levels:
            price = Decimal(str(level["price"]))
            size = Decimal(str(level["size"]))
            if size <= 0:
                side.pop(price, None)
            else:
                side[price] = size

    @staticmethod
    def _best_level(
        side: Dict[Decimal, Decimal],
        *,
        reverse: bool,
        own_price: Optional[Decimal],
        own_size: Decimal,
    ) -> Optional[Decimal]:
        for price in sorted(side.keys(), reverse=reverse):
            remaining = side[price]
            if own_price is not None and price == own_price:
                remaining -= own_size
            if remaining > 0:
                return price
        return None
