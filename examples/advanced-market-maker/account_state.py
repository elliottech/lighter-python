from dataclasses import dataclass
from decimal import Decimal
import logging
import time
from typing import Any, Dict, List, Optional

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ServerOrder:
    order_index: int
    client_order_index: int
    is_ask: bool
    price: Decimal
    initial_size: Decimal
    remaining_size: Decimal
    filled_size: Decimal
    order_version: int
    status: str


@dataclass
class TrackedOrder:
    client_order_index: int
    is_ask: bool
    server: Optional[ServerOrder] = None
    in_flight: bool = False
    in_flight_kind: Optional[str] = None  # "create" | "modify" | "cancel"
    wanted_order_version: Optional[int] = None
    sent_at: float = 0.0


def parse_server_order(raw: Dict[str, Any]) -> ServerOrder:
    return ServerOrder(
        order_index=int(raw["order_index"]),
        client_order_index=int(raw["client_order_index"]),
        is_ask=bool(raw["is_ask"]),
        price=Decimal(str(raw["price"])),
        initial_size=Decimal(str(raw["initial_base_amount"])),
        remaining_size=Decimal(str(raw["remaining_base_amount"])),
        filled_size=Decimal(str(raw.get("filled_base_amount", "0"))),
        order_version=int(raw.get("order_version", 0)),
        status=str(raw.get("status", "")),
    )


def is_terminal_status(status: str) -> bool:
    return status == "filled" or status.startswith("canceled")


class AccountState:
    """In-memory own orders and position updated from account_market/<market>/<account>."""

    def __init__(self) -> None:
        self.orders: Dict[int, TrackedOrder] = {}
        self.position: Decimal = Decimal("0")
        self.total_filled: Decimal = Decimal("0")
        self.ready: bool = False

    def reset(self) -> None:
        self.orders.clear()
        self.position = Decimal("0")
        self.ready = False

    def own_order(self, is_ask: bool) -> Optional[TrackedOrder]:
        for order in self.orders.values():
            if order.is_ask == is_ask:
                return order
        return None

    def has_in_flight(self) -> bool:
        return any(order.in_flight for order in self.orders.values())

    def mark_creating(
        self,
        client_order_index: int,
        is_ask: bool,
        now: Optional[float] = None,
    ) -> TrackedOrder:
        order = TrackedOrder(
            client_order_index=client_order_index,
            is_ask=is_ask,
            server=None,
            in_flight=True,
            in_flight_kind="create",
            sent_at=time.monotonic() if now is None else now,
        )
        self.orders[client_order_index] = order
        return order

    def mark_modifying(
        self,
        client_order_index: int,
        order_version: int,
        now: Optional[float] = None,
    ) -> None:
        order = self.orders[client_order_index]
        order.in_flight = True
        order.in_flight_kind = "modify"
        order.wanted_order_version = order_version
        order.sent_at = time.monotonic() if now is None else now

    def on_tx_failed(self, client_order_index: int) -> None:
        """Clear in-flight state and fall back to what the exchange last reported."""
        order = self.orders.get(client_order_index)
        if order is None:
            return
        order.in_flight = False
        order.in_flight_kind = None
        order.wanted_order_version = None
        if order.server is None:
            self.orders.pop(client_order_index, None)

    def expire_timed_out(self, timeout_s: float = 10.0, now: Optional[float] = None) -> List[int]:
        ts = time.monotonic() if now is None else now
        expired = [
            coi
            for coi, order in list(self.orders.items())
            if order.in_flight and (ts - order.sent_at) >= timeout_s
        ]
        for coi in expired:
            log.warning("Order %s timed out waiting for account_market update; rolling back", coi)
            self.on_tx_failed(coi)
        return expired

    def apply_snapshot(self, message: Dict[str, Any]) -> List[ServerOrder]:
        self.orders.clear()
        self._update_position(message.get("position"))
        extras: List[ServerOrder] = []
        for raw in message.get("orders") or []:
            srv = parse_server_order(raw)
            if srv.status != "open":
                continue
            if self.own_order(srv.is_ask) is None:
                self.orders[srv.client_order_index] = TrackedOrder(
                    client_order_index=srv.client_order_index,
                    is_ask=srv.is_ask,
                    server=srv,
                    in_flight=False,
                )
            else:
                extras.append(srv)
        self.ready = True
        return extras

    def apply_update(self, message: Dict[str, Any]) -> List[ServerOrder]:
        self._update_position(message.get("position"))
        extras: List[ServerOrder] = []
        for raw in message.get("orders") or []:
            srv = parse_server_order(raw)
            order = self.orders.get(srv.client_order_index)

            # Track fills strictly from filled_base_amount, never (initial - remaining),
            # because canceled orders report remaining_base_amount == 0.
            prev_filled = order.server.filled_size if (order and order.server) else Decimal("0")
            if srv.filled_size > prev_filled:
                self.total_filled += srv.filled_size - prev_filled

            if is_terminal_status(srv.status):
                self.orders.pop(srv.client_order_index, None)
                continue

            if srv.status in ("pending", "in-progress"):
                continue

            if srv.status != "open":
                log.warning("Unexpected order status %r for coi=%s", srv.status, srv.client_order_index)
                continue

            if order is not None:
                order.server = srv
                if order.in_flight_kind == "create":
                    order.in_flight = False
                    order.in_flight_kind = None
                elif (
                    order.in_flight_kind == "modify"
                    and order.wanted_order_version == srv.order_version
                ):
                    order.in_flight = False
                    order.in_flight_kind = None
                    order.wanted_order_version = None
            elif self.own_order(srv.is_ask) is None:
                self.orders[srv.client_order_index] = TrackedOrder(
                    client_order_index=srv.client_order_index,
                    is_ask=srv.is_ask,
                    server=srv,
                    in_flight=False,
                )
            else:
                extras.append(srv)
        return extras

    def _update_position(self, raw_pos: Any) -> None:
        if not isinstance(raw_pos, dict):
            return
        pos_str = raw_pos.get("position")
        if pos_str is None:
            return
        sign = int(raw_pos.get("sign", 1))
        self.position = Decimal(sign) * Decimal(str(pos_str))
