import json
import tempfile
import unittest
from collections import Counter
from dataclasses import fields
from pathlib import Path

from lineageops.domain import Records
from lineageops.generate import DEV_FAMILIES, HELD_OUT_FAMILIES, generate, write


class GenerateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dev = generate(1)
        cls.held_out = generate(1, split="held_out")

    def test_same_seed_gives_the_same_scenario(self):
        self.assertEqual(generate(1), self.dev)
        self.assertNotEqual(generate(2), self.dev)

    def test_size_is_within_the_planned_range(self):
        self.assertTrue(200 <= len(self.dev.records.parts) <= 500)
        self.assertGreaterEqual(len(self.dev.records.units), 24)

    def test_references_resolve(self):
        records = self.dev.records
        parts = {p.number for p in records.parts}
        orders = {o.order_id for o in records.orders}
        operations = {o.operation_id for o in records.operations}
        for line in records.bom:
            self.assertIn(line.part_number, parts)
            self.assertIn(line.operation_id, operations)
        for order in records.orders:
            self.assertIn(order.part_number, parts)
        for rows in (records.commitments, records.receipts, records.messages):
            self.assertTrue({r.order_id for r in rows} <= orders)
        self.assertEqual({t.order_id for t in self.dev.truth}, orders)

    def test_ordered_quantity_matches_demand(self):
        records = self.dev.records
        demand = Counter()
        for line in records.bom:
            demand[line.part_number] += line.quantity * (
                line.last_unit - line.first_unit + 1
            )
        ordered = Counter()
        for order in records.orders:
            ordered[order.part_number] += order.quantity
        self.assertEqual(ordered, demand)

    def test_every_family_appears_and_some_only_when_held_out(self):
        dev = {t.family for t in self.dev.truth}
        held_out = {t.family for t in self.held_out.truth}
        self.assertEqual(dev, set(DEV_FAMILIES) | {"on_time"})
        self.assertEqual(held_out, set(HELD_OUT_FAMILIES) | {"on_time"})

    def test_held_out_wording_is_not_in_development(self):
        opening = "Heads up on"
        self.assertTrue(
            any(m.text.startswith(opening) for m in self.held_out.records.messages)
        )
        self.assertFalse(
            any(m.text.startswith(opening) for m in self.dev.records.messages)
        )

    def test_receipts_are_learned_on_or_after_the_day_they_happen(self):
        lags = {(r.known_on - r.received_date).days for r in self.dev.records.receipts}
        self.assertEqual(lags, {0, 1, 2})

    def test_as_of_hides_what_was_not_yet_known(self):
        records = self.dev.records
        day = records.units[8].start_date
        seen = records.as_of(day)
        self.assertLess(len(seen.receipts), len(records.receipts))
        for item in fields(Records):
            for row in getattr(seen, item.name):
                self.assertLessEqual(getattr(row, "known_on", day), day)
        self.assertEqual(seen.bom, records.bom)

    def test_message_signal_changes_messages_and_nothing_else(self):
        silent = generate(1, message_signal=0.0)
        self.assertEqual(silent.truth, self.dev.truth)
        for item in fields(Records):
            if item.name != "messages":
                self.assertEqual(
                    getattr(silent.records, item.name),
                    getattr(self.dev.records, item.name),
                    item.name,
                )
        self.assertNotEqual(silent.records.messages, self.dev.records.messages)

    def test_without_signal_no_message_reveals_a_slip_early(self):
        records = generate(1, split="held_out", message_signal=0.0).records
        truth = {t.order_id: t for t in self.held_out.truth}
        shown = {(c.order_id, c.known_on) for c in records.commitments}
        for message in records.messages:
            if truth[message.order_id].family not in ("on_time", "hostile_message"):
                self.assertIn((message.order_id, message.known_on), shown)

    def test_records_folder_does_not_hold_the_answers(self):
        with tempfile.TemporaryDirectory() as folder:
            write(self.held_out, Path(folder))
            text = "".join(
                p.read_text(encoding="utf-8")
                for p in Path(folder, "records").glob("*.json")
            )
            truth = json.loads(Path(folder, "truth", "orders.json").read_text("utf-8"))
        self.assertEqual(len(truth), len(self.held_out.truth))
        for word in ("family", "deliveries", "held_until", *HELD_OUT_FAMILIES):
            self.assertNotIn(word, text)

    def test_bad_arguments_are_rejected(self):
        with self.assertRaises(ValueError):
            generate(1, split="test")
        with self.assertRaises(ValueError):
            generate(1, message_signal=1.5)


if __name__ == "__main__":
    unittest.main()
