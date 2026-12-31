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

    def what_if_arrival(
        order_id: str,
        arrival: date,
        first_arrival: date | None = None,
        first_quantity: int | None = None,
        week: bool = False,
        offset: int = 0,
    ) -> dict:
        """Show which operations change if an open order arrives on another day.

        For a split delivery, `arrival` is when the rest comes, and `first_arrival`
        and `first_quantity` describe the first part. Set `week` when only a week
        is known. `offset` pages through `changed`, 20 at a time. Nothing is saved.
        """
        return answer(
            lambda: desk.what_if(
                order_id, arrival, first_arrival, first_quantity, week, offset
            )
        )

    return [list_shortages, operation_shortages, order_status, what_if_arrival]
