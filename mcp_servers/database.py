"""One local database that stands in for the company's systems.

`GRANTS` plays the part of the database's own permissions. A server's connection can
read only the tables and columns named there, and can write nothing. SQLite has no
accounts, so this process sets the limits itself. That shows the design and catches
mistakes. It does not stop someone who controls this computer.
"""

import os
import sqlite3
import tempfile
from contextlib import closing
from dataclasses import astuple, fields
from datetime import date
from hashlib import sha256
from pathlib import Path
from typing import get_type_hints

from lineageops import domain, generate, wording
from lineageops.desk import MessageRef

PLANNING_TABLES = {
    "operations": domain.Operation,
    "bom": domain.BomLine,
    "units": domain.Unit,
    "stock": domain.Stock,
    "reservations": domain.Reservation,
    "orders": domain.OrderLine,
    "commitments": domain.Commitment,
    "receipts": domain.Receipt,
    "holds": domain.InspectionHold,
    "releases": domain.HoldRelease,
}

# Each table comes with the kind of row to read. Its fields are the granted columns.
GRANTS: dict[str, dict[str, type]] = {
    "planning": PLANNING_TABLES
    | {"history": domain.PastDelivery, "messages": MessageRef},
    "engineering": PLANNING_TABLES | {"alternates": domain.Alternate},
    "messages": {"orders": domain.OrderLine, "messages": domain.Message},
}


def columns(row: type) -> list[str]:
    return [field.name for field in fields(row)]


def create(path: Path, records: domain.Records) -> None:
    """Write every table. The answer key is not part of `records`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    os.close(handle)
    try:
        with closing(sqlite3.connect(name)) as db:
            for field in fields(records):
                [row] = field.type.__args__
                names = columns(row)
                db.execute(f"CREATE TABLE {field.name} ({', '.join(names)})")
                db.executemany(
                    f"INSERT INTO {field.name} VALUES ({', '.join('?' * len(names))})",
                    [
                        [v.isoformat() if isinstance(v, date) else v for v in values]
                        for values in map(astuple, getattr(records, field.name))
                    ],
                )
            db.commit()
        # Only a finished file gets the real name, so nobody reads half of one.
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def scenario(seed: int, folder: Path = Path("data/company")) -> Path:
    """The database for one invented scenario. It is written on first use."""
    made_by = b"".join(
        Path(module.__file__).read_bytes() for module in (domain, generate, wording)
    )
    path = folder / f"seed-{seed}-{sha256(made_by).hexdigest()[:12]}.sqlite3"
    if not path.exists():
        create(path, generate.generate(seed, "dev").records)
    return path


def connect(path: Path, server: str) -> sqlite3.Connection:
    """Open the database with one server's permissions."""
    db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    granted = {table: {*columns(row), "ROWID"} for table, row in GRANTS[server].items()}

    def allow(action, table, column, *_) -> int:
        if action == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ and column in granted.get(table, ()):
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    db.set_authorizer(allow)
    return db


def read(path: Path, server: str) -> dict[str, list]:
    """Load what one server may see, in the order it was written."""
    found = {}
    with closing(connect(path, server)) as db:
        for table, row in GRANTS[server].items():
            hints = get_type_hints(row)
            # A date column may also be empty.
            dates = [hints[name] in (date, date | None) for name in columns(row)]
            query = f"SELECT {', '.join(columns(row))} FROM {table} ORDER BY rowid"
            found[table] = [
                row(
                    *(
                        date.fromisoformat(v) if is_date and v is not None else v
                        for v, is_date in zip(values, dates, strict=True)
                    )
                )
                for values in db.execute(query)
            ]
    return found
