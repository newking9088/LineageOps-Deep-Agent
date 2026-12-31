"""A spending cap on model calls, kept across runs.

The total is an estimate from token counts and list prices. The provider's bill is
the authority.
"""

import json
import threading
import time
from pathlib import Path

# US dollars per million tokens: input, output. Read from OpenAI's pricing page on
# December 30, 2026. Input uses the cache write price, the higher input price.
PRICES = {"gpt-6-luna": (0.125, 0.50)}


class OverBudget(RuntimeError):
    pass


class Budget:
    def __init__(self, path: Path, limit: float, model: str):
        if model not in PRICES:
            raise ValueError(f"no price for {model!r}, so the cap cannot be applied")
        self.path = path
        self.limit = limit
        # Windows cannot replace a file that another thread has open.
        self.lock = threading.RLock()
        self.input_price, self.output_price = PRICES[model]

    @property
    def spent(self) -> float:
        with self.lock:
            if not self.path.exists():
                return 0.0
            return json.loads(self.path.read_text(encoding="utf-8"))["spent_usd"]

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        total = input_tokens * self.input_price + output_tokens * self.output_price
        return total / 1_000_000

    def check(self, input_tokens: int, output_tokens: int) -> None:
        """Refuse a call whose largest possible cost would pass the cap."""
        worst = self.cost(input_tokens, output_tokens)
        if self.spent + worst > self.limit:
            raise OverBudget(
                f"${self.spent:.4f} spent of ${self.limit:.2f}; "
                f"the next call could cost ${worst:.4f}"
            )

    def add(self, input_tokens: int, output_tokens: int) -> float:
        cost = self.cost(input_tokens, output_tokens)
        with self.lock:
            total = self.spent + cost
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # Replaced in one step, so a reader never sees a half-written file.
            part = self.path.with_suffix(".tmp")
            part.write_text(json.dumps({"spent_usd": total}), encoding="utf-8")
            for attempt in range(10):
                try:
                    part.replace(self.path)
                    break
                except PermissionError:
                    # Another program, such as a virus scanner, has the file open.
                    if attempt == 9:
                        raise
                    time.sleep(0.1)
        return cost
