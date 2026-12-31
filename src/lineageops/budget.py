"""Transactional estimated charges. Unknown outcomes retain their reservation.

This is an application budget, not a guarantee about a provider invoice.
"""

import json
import math
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path

PRICES = {"gpt-6-luna": (0.125, 0.50)}
PRICE_VERSION = "2026-12-30"
SCALE = 1_000_000_000


class OverBudget(RuntimeError):
    pass


class UnresolvedRequest(RuntimeError):
    pass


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
                "(id TEXT PRIMARY KEY, request_key TEXT UNIQUE, "
                "amount INTEGER NOT NULL, settled INTEGER NOT NULL)"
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
                        "INSERT INTO charges VALUES (?, NULL, ?, 1)",
                        ("legacy", math.ceil(value * SCALE)),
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
        amount = math.ceil(self.cost(input_tokens, output_tokens) * SCALE)
        with self._transaction() as db:
            if db.execute(
                "SELECT 1 FROM charges WHERE request_key=?", (request_key,)
            ).fetchone():
                raise UnresolvedRequest(
                    "request already charged or in flight; "
                    "restore its cache or reconcile ledger"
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
                "INSERT INTO charges VALUES (?, ?, ?, 0)", (token, request_key, amount)
            )
        return token

    def settle(self, token: str, input_tokens: int, output_tokens: int) -> float:
        cost = self.cost(input_tokens, output_tokens)
        amount = math.ceil(cost * SCALE)
        with self._transaction() as db:
            row = db.execute(
                "SELECT amount, settled FROM charges WHERE id=?", (token,)
            ).fetchone()
            if row is None or row[1]:
                raise ValueError("unknown or already settled reservation")
            db.execute(
                "UPDATE charges SET amount=?, settled=1 WHERE id=?", (amount, token)
            )
        if amount > row[0]:
            raise OverBudget(
                "actual usage exceeded reservation; charge recorded, stopping"
            )
        return cost
