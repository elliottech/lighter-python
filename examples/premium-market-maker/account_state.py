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
    order_version: int


def parse_server_order(raw: Dict[str, Any]) -> ServerOrder:
    return ServerOrder(
        order_index=int(raw["order_index"]),
        client_order_index=int(raw["client_order_index"]),
        is_ask=bool(raw["is_ask"]),
        price=Decimal(str(raw["price"])),
        initial_size=Decimal(str(raw["initial_base_amount"])),
        remaining_size=Decimal(str(raw["remaining_base_amount"])),
        order_version=int(raw.get("order_version", 0)),
    )


class AccountState:
    """Exchange-confirmed open orders from account_market/<market>/<account>."""

    def __init__(self) -> None:
        self.orders: Dict[int, ServerOrder] = {}
        self.ready: bool = False

    def reset(self) -> None:
        self.orders.clear()
        self.ready = False

    def apply_snapshot(self, message: Dict[str, Any]) -> None:
        self.orders.clear()
        for raw in message.get("orders") or []:
            if raw.get("status") == "open":
                srv = parse_server_order(raw)
                self.orders[srv.client_order_index] = srv
        self.ready = True

    def apply_update(self, message: Dict[str, Any]) -> None:
        for raw in message.get("orders") or []:
            status = str(raw.get("status", ""))
            coi = int(raw["client_order_index"])
            if status == "filled" or status.startswith("canceled"):
                self.orders.pop(coi, None)
            elif status in ("pending", "in-progress"):
                continue
            elif status == "open":
                self.orders[coi] = parse_server_order(raw)
            else:
                log.warning("Unexpected order status %r for coi=%s", status, coi)
