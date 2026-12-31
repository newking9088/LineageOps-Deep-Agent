import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from lineageops.budget import Budget, OverBudget
from lineageops.claims import Reading, Unsupported, accept, states
from lineageops.domain import Message, OrderLine
from lineageops.extract import Extractor
from lineageops.generate import generate
from lineageops.wording import TEMPLATES

DUE = date(2027, 6, 1)
ORDER = OrderLine("PO-1", "X", "S01", 8, DUE, date(2027, 1, 1))


def message(text: str) -> Message:
    return Message("MSG-1", "S01", "PO-1", text, date(2027, 5, 1))


def reading(kind: str, evidence: str, **values) -> Reading:
    fields = dict.fromkeys(("date", "precision", "first_date", "first_quantity"))
    return Reading(kind=kind, evidence=evidence, **(fields | values))


class SupportTests(unittest.TestCase):
    def test_supported_claim_keeps_its_source_and_meaning(self):
        text = "PO-1 will not land until June 20."
        claim = accept(
            reading("new_date", text, date="2027-06-20", precision="day"),
            message(text),
            ORDER,
        )
        self.assertEqual((claim.date, claim.part_number), (date(2027, 6, 20), "X"))
        self.assertEqual((claim.evidence, claim.precision), (text, "day"))
        self.assertEqual(claim.known_on, date(2027, 5, 1))
        self.assertIn("arrival", claim.date_meaning)

    def test_date_the_text_does_not_state_is_rejected(self):
        text = "PO-1 will not land until June 20."
        with self.assertRaises(Unsupported):
            accept(reading("new_date", text, date="2027-06-02"), message(text), ORDER)

    def test_evidence_must_be_in_the_message(self):
        with self.assertRaises(Unsupported):
            accept(
                reading("new_date", "arrives June 20", date="2027-06-20"),
                message("PO-1 is fine."),
                ORDER,
            )

    def test_quantity_must_be_stated(self):
        text = "Shipping 3 to land June 1. Remainder lands June 20."
        values = dict(date="2027-06-20", first_date="2027-06-01")
        claim = accept(
            reading("split_delivery", text, first_quantity=3, **values),
            message(text),
            ORDER,
        )
        self.assertEqual(claim.first_quantity, 3)
        with self.assertRaises(Unsupported):
            accept(
                reading("split_delivery", text, first_quantity=5, **values),
                message(text),
                ORDER,
            )

    def test_date_on_an_undated_kind_is_dropped(self):
        text = "PO-1 is unchanged."
        claim = accept(
            reading("on_schedule", text, date="2027-06-01"), message(text), ORDER
        )
        self.assertIsNone(claim.date)

    def test_negated_and_empty_quotes_are_rejected(self):
        cases = [
            ("on_schedule", "PO-1 is no longer on schedule.", "on schedule", {}),
            ("on_schedule", "Hello.", "e", {}),
            ("on_schedule", "PO-1 is on schedule.", "e", {}),
            ("possible_delay", "PO-1 will not slip.", "slip", {}),
            (
                "new_date",
                "We cannot ship PO-1 by June 6.",
                "June 6",
                {"date": "2027-06-06"},
            ),
            (
                "new_date",
                "Do not expect delivery on June 6.",
                "Do not expect delivery on June 6.",
                {"date": "2027-06-06"},
            ),
        ]
        for kind, text, quote, values in cases:
            with self.subTest(text=text, quote=quote), self.assertRaises(Unsupported):
                accept(reading(kind, quote, **values), message(text), ORDER)

    def test_a_negation_that_still_states_the_date_is_accepted(self):
        for text in (
            "PO-1 will not land until June 6.",
            "Realistically you will not see it before June 6.",
            "Not May 30, now June 6.",
        ):
            with self.subTest(text=text):
                claim = accept(
                    reading("new_date", text, date="2027-06-06"), message(text), ORDER
                )
                self.assertEqual(claim.date, date(2027, 6, 6))

    def test_every_generated_wording_is_still_accepted(self):
        for split, kinds in TEMPLATES.items():
            for kind in ("on_schedule", "retraction", "possible_delay"):
                for template in kinds[kind]:
                    text = template.format(order="PO-1")
                    asked = "possible_delay" if kind == "possible_delay" else None
                    with self.subTest(split=split, text=text):
                        accept(
                            reading(asked or "on_schedule", text), message(text), ORDER
                        )

    def test_ways_of_writing_a_date(self):
        day = date(2027, 6, 7)
        for text in ("2027-06-07", "June 7", "7 Jun", "6/7", "6 days after the PO"):
            self.assertTrue(states(text, day, "day", DUE), text)
        for text in ("June 17", "16/7", "ticket 6/70", "16 days after"):
            self.assertFalse(states(text, day, "day", DUE), text)
        self.assertTrue(states("the week of June 7", date(2027, 6, 9), "week", DUE))

    def test_every_generated_date_passes_the_check(self):
        for split in ("dev", "held_out"):
            scenario = generate(1, split)
            orders = {o.order_id: o for o in scenario.records.orders}
            texts = {m.message_id: m.text for m in scenario.records.messages}
            for truth in scenario.message_truth:
                order = orders[truth.order_id]
                for day, precision in (
                    (truth.date, truth.precision),
                    (truth.first_date, None),
                ):
                    if day:
                        text = texts[truth.message_id]
                        self.assertTrue(
                            states(text, day, precision, order.contract_date), text
                        )


class FakeModel:
    def __init__(self, answer: Reading):
        self.answer = answer
        self.calls = 0

    def invoke(self, _messages, config=None):
        self.calls += 1
        usage = {"input_tokens": 1000, "output_tokens": 200}
        return {"parsed": self.answer, "raw": SimpleNamespace(usage_metadata=usage)}


class BudgetTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def extractor(self, limit: float, model: FakeModel) -> Extractor:
        budget = Budget(self.folder / "spend.sqlite3", limit, "gpt-6-luna")
        return Extractor(model, budget, self.folder / "cache")

    def test_cap_stops_the_call_before_it_is_made(self):
        model = FakeModel(reading("none", ""))
        with self.assertRaises(OverBudget):
            self.extractor(0.0001, model).read(message("hello"), ORDER)
        self.assertEqual(model.calls, 0)

    def test_spending_is_kept_and_answers_are_not_paid_for_twice(self):
        model = FakeModel(reading("none", ""))
        self.extractor(1.0, model).read(message("hello"), ORDER)
        again = self.extractor(1.0, model)
        again.read(message("hello"), ORDER)
        self.assertEqual(model.calls, 1)
        self.assertAlmostEqual(again.budget.spent, 0.000225)

    def test_calls_from_several_threads_are_all_counted(self):
        budget = Budget(self.folder / "spend.sqlite3", 1.0, "gpt-6-luna")

        def spend(_):
            token = budget.reserve(1000, 200, f"call {_}")
            budget.settle(token, 1000, 200)

        with ThreadPoolExecutor(8) as pool:
            list(pool.map(spend, range(200)))
        self.assertAlmostEqual(budget.spent, 200 * 0.000225)

    def test_cost_of_saved_answers_is_added_up_across_threads(self):
        model = FakeModel(reading("none", ""))
        first = self.extractor(1.0, model)
        texts = [message(f"hello {n}") for n in range(100)]
        for text in texts:
            first.read(text, ORDER)
        again = self.extractor(1.0, model)
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda m: again.read(m, ORDER), texts))
        self.assertAlmostEqual(again.cost_usd, first.cost_usd)

    def test_unknown_price_is_refused(self):
        with self.assertRaises(ValueError):
            Budget(self.folder / "spend.sqlite3", 1.0, "some-other-model")


if __name__ == "__main__":
    unittest.main()
