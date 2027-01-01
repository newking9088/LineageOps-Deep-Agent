"""Tools of the messages server. None of them changes a record."""

from collections.abc import Callable
from typing import Literal

from lineageops.claims import Kind, Reading
from lineageops.desk import MessageDesk
from mcp_servers.common import answer

READER = MessageDesk


def tools(desk: MessageDesk) -> list[Callable]:
    def read_messages(order_id: str) -> dict:
        """Read the supplier messages about one order."""
        return answer(lambda: desk.order_messages(order_id))

    def check_claim(
        message_id: str,
        kind: Kind,
        quote: str,
        stated_date: str | None = None,
        precision: Literal["day", "week"] | None = None,
        first_date: str | None = None,
        first_quantity: int | None = None,
    ) -> dict:
        """Check that a message's exact words support a claim about supply.

        Dates are ISO dates. For a week, give its Monday and precision `week`.
        `first_date` and `first_quantity` are for the first part of a split delivery.
        """
        reading = Reading(
            kind=kind,
            date=stated_date,
            precision=precision,
            first_date=first_date,
            first_quantity=first_quantity,
            evidence=quote,
        )
        return answer(lambda: desk.check_claim(message_id, reading))

    def list_messages() -> dict:
        """List every supplier message received by today, with its order."""
        return answer(desk.all_messages)

    return [read_messages, check_claim, list_messages]
