"""Read the actions that people approved. `approvals` writes them; this only reads."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

PATH = Path("data/actions.sqlite3")


def recorded_actions(path: Path | None, scenario: str) -> list[dict]:
    """The recorded actions for one scenario, without who approved them."""
    if path is None or not path.exists():
        return []
    address = f"{path.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(address, uri=True, timeout=10)) as db:
        rows = db.execute(
            "SELECT action FROM actions WHERE scenario=? ORDER BY rowid", (scenario,)
        )
        return [json.loads(action) for (action,) in rows]
