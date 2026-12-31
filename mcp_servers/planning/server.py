"""Tools of the planning server. None of them changes a record."""

from collections.abc import Callable
from datetime import date

from lineageops.desk import PlanningDesk
from mcp_servers.common import answer

READER = PlanningDesk


def tools(desk: PlanningDesk) -> list[Callable]:
    def list_shortages(days_ahead: int = 60, limit: int = 10) -> dict:
        """List short parts, overdue and upcoming, earliest need first, with today."""
        return answer(lambda: desk.shortages(days_ahead, limit))

    def operation_shortages(unit: int, operation_id: str) -> dict:
        """Show every short part for one operation on one unit, and the orders."""
        return answer(lambda: desk.operation(unit, operation_id))

    def order_status(order_id: str) -> dict:
        """Show an order's dates, receipts, held quantity, forecast, and messages."""
        return answer(lambda: desk.order_status(order_id))

    def what_if_arrival(order_id: str, arrival: date) -> dict:
        """Show which operations change if an open order arrives on another day.

        Nothing is saved.
        """
        return answer(lambda: desk.what_if(order_id, arrival))

    return [list_shortages, operation_shortages, order_status, what_if_arrival]
