"""Transactional estimated charges. Unknown outcomes retain their reservation.

This is an application budget, not a guarantee about a provider invoice.
"""

import json
import math
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

PRICES = {"gpt-6-luna": (0.125, 0.50)}
PRICE_VERSION = "2026-12-30"
SCALE = 1_000_000_000
# A call still open after this long belongs to a run that stopped. Calls time out
# after one minute.
OPEN_SECONDS = 600
OPEN, SETTLED, UNKNOWN = 0, 1, 2


class OverBudget(RuntimeError):
    pass


class UnresolvedRequest(RuntimeError):
    """Another run is making the same call now."""


class Budget:
    def __init__(
        self, path: Path, limit: float, model: str, legacy_path: Path | None = None
    ):
        if model not in PRICES:
            raise ValueError(f"no price for {model!r}, so the cap cannot be applied")
        if not math.isfinite(limit) or limit <= 0:
            raise ValueError("budget must be finite and positive")
        self.path, self.limit, self.model = path, limit, model
        self.input_price, self.output_price = PRICES[model]
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._transaction() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS charges "
                "(id TEXT PRIMARY KEY, request_key TEXT, amount INTEGER NOT NULL, "
                "state INTEGER NOT NULL, opened REAL NOT NULL)"
            )
            db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY)")
            if not db.execute("SELECT 1 FROM settings WHERE key='legacy'").fetchone():
                if legacy_path and legacy_path.exists():
                    value = json.loads(legacy_path.read_text(encoding="utf-8"))[
                        "spent_usd"
                    ]
                    if not math.isfinite(value) or value < 0:
                        raise ValueError("invalid legacy spend ledger")
                    db.execute(
                        "INSERT INTO charges VALUES (?, NULL, ?, ?, ?)",
                        ("legacy", math.ceil(value * SCALE), SETTLED, time.time()),
                    )
                db.execute("INSERT INTO settings VALUES ('legacy')")

    @contextmanager
    def _transaction(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @property
    def spent(self) -> float:
        """Settled estimated charges plus outstanding reservations."""
        with self._transaction() as db:
            total = db.execute(
                "SELECT COALESCE(SUM(amount),0) FROM charges"
            ).fetchone()[0]
            return total / SCALE

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        for count in (input_tokens, output_tokens):
            if type(count) is not int or count < 0:
                raise ValueError("token counts must be nonnegative integers")
        total = input_tokens * self.input_price + output_tokens * self.output_price
        return total / 1_000_000

    def reserve(self, input_tokens: int, output_tokens: int, request_key: str) -> str:
        """Set aside the most a call can cost, or refuse it.

        `request_key` stops two runs from paying for the same call at once. A call
        that has finished, whatever its outcome, can be made again.
        """
        amount = math.ceil(self.cost(input_tokens, output_tokens) * SCALE)
        with self._transaction() as db:
            if db.execute(
                "SELECT 1 FROM charges WHERE request_key=? AND state=? AND opened>?",
                (request_key, OPEN, time.time() - OPEN_SECONDS),
            ).fetchone():
                raise UnresolvedRequest(
                    "another run is making this call; try again in "
                    f"{OPEN_SECONDS // 60} minutes"
                )
            total = db.execute(
                "SELECT COALESCE(SUM(amount),0) FROM charges"
            ).fetchone()[0]
            if total + amount > math.floor(self.limit * SCALE):
                raise OverBudget(
                    "next estimated reservation exceeds the spending limit"
                )
            token = uuid.uuid4().hex
            db.execute(
                "INSERT INTO charges VALUES (?, ?, ?, ?, ?)",
                (token, request_key, amount, OPEN, time.time()),
            )
        return token

    def settle(self, token: str, input_tokens: int, output_tokens: int) -> float:
        cost = self.cost(input_tokens, output_tokens)
        amount = math.ceil(cost * SCALE)
        with self._transaction() as db:
            row = db.execute(
                "SELECT amount, state FROM charges WHERE id=?", (token,)
            ).fetchone()
            if row is None or row[1] != OPEN:
                raise ValueError("unknown or already settled reservation")
            db.execute(
                "UPDATE charges SET amount=?, state=? WHERE id=?",
                (amount, SETTLED, token),
            )
        if amount > row[0]:
            raise OverBudget(
                "actual usage exceeded reservation; charge recorded, stopping"
            )
        return cost

    def fail(self, token: str, *, charged: bool) -> None:
        """Close a call that failed.

        Pass `charged=False` only if the provider refused it. Otherwise the most it
        could have cost stays counted, because the provider may still bill it.
        """
        with self._transaction() as db:
            if charged:
                db.execute(
                    "UPDATE charges SET state=? WHERE id=? AND state=?",
                    (UNKNOWN, token, OPEN),
                )
            else:
                db.execute("DELETE FROM charges WHERE id=? AND state=?", (token, OPEN))
