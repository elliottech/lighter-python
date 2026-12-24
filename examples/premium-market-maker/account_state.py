from dataclasses import dataclass
from decimal import Decimal
import logging
from typing import Any, Dict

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
    """Exchange-confirmed own orders and position from account_market/<market>/<account>."""

    def __init__(self) -> None:
        self.orders: Dict[int, ServerOrder] = {}
        self.position: Decimal = Decimal("0")
        self.total_filled: Decimal = Decimal("0")
        self.ready: bool = False

    def reset(self) -> None:
        self.orders.clear()
        self.position = Decimal("0")
        self.ready = False

    def apply_snapshot(self, message: Dict[str, Any]) -> None:
        self.orders.clear()
        self._update_position(message.get("position"))
        for raw in message.get("orders") or []:
            srv = parse_server_order(raw)
            if srv.status == "open":
                self.orders[srv.client_order_index] = srv
        self.ready = True

    def apply_update(self, message: Dict[str, Any]) -> None:
        self._update_position(message.get("position"))
        for raw in message.get("orders") or []:
            srv = parse_server_order(raw)
            prev = self.orders.get(srv.client_order_index)

            # Track fills strictly from filled_base_amount, never (initial - remaining),
            # because canceled orders report remaining_base_amount == 0.
            prev_filled = prev.filled_size if prev is not None else Decimal("0")
            if srv.filled_size > prev_filled:
                self.total_filled += srv.filled_size - prev_filled

            if is_terminal_status(srv.status):
                self.orders.pop(srv.client_order_index, None)
            elif srv.status in ("pending", "in-progress"):
                continue
            elif srv.status == "open":
                self.orders[srv.client_order_index] = srv
            else:
                log.warning("Unexpected order status %r for coi=%s", srv.status, srv.client_order_index)

    def _update_position(self, raw_pos: Any) -> None:
        if not isinstance(raw_pos, dict):
            return
        pos_str = raw_pos.get("position")
        if pos_str is None:
            return
        sign = int(raw_pos.get("sign", 1))
        self.position = Decimal(sign) * Decimal(str(pos_str))
