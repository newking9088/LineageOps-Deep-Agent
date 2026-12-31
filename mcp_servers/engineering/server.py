"""Tools of the engineering server. None of them changes a record."""

from collections.abc import Callable

from lineageops.desk import EngineeringDesk
from mcp_servers.common import answer

READER = EngineeringDesk


def tools(desk: EngineeringDesk) -> list[Callable]:
    def find_alternates(unit: int, operation_id: str, part_number: str) -> dict:
        """List substitutes approved for this unit with spare stock for the shortage."""
        return answer(lambda: desk.alternates(unit, operation_id, part_number))

    return [find_alternates]
