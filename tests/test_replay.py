"""Hand-calculated warning times and evidence precedence."""

import unittest
from dataclasses import replace
from datetime import date

from lineageops.claims import Claim
from lineageops.domain import (
    BomLine,
    Commitment,
    Message,
    Operation,
    OrderLine,
    OrderTruth,
    Receipt,
    Records,
    Unit,
)
from lineageops.evidence import evidence_supply
from lineageops.generate import Scenario
from lineageops.replay import replay


def day(n):
    return date(2027, 6, n)


def fixture():
    records = Records(
        operations=[Operation("OP", "m", 0)],
        units=[Unit(1, day(10)), Unit(2, day(20))],
        bom=[BomLine("OP", "X", 1, 1, 2)],
        orders=[OrderLine("P", "X", "S", 2, day(5), day(1))],
        commitments=[Commitment("P", day(5), day(1)), Commitment("P", day(15), day(8))],
        messages=[Message("M", "S", "P", "Arrival June 15.", day(3))],
        receipts=[Receipt("P", 2, day(15), day(15))],
    )
    truth = OrderTruth("P", "late_with_notice", ((day(15), 2),))
    claim = Claim(
        "M",
        "P",
        "X",
        day(3),
        "new_date",
        day(15),
        "day",
        None,
        None,
        "Arrival June 15.",
    )
    return Scenario(records, [truth], []), claim


class ReplayTests(unittest.TestCase):
    def test_message_buys_warning_time_without_future_receipt_leak(self):
        scenario, claim = fixture()
        calls = []

        def extract(message, order):
            calls.append((message.message_id, order.order_id))
            return claim

        report = replay(scenario, extract, horizon_days=7)
        self.assertEqual(calls, [("M", "P")])
        self.assertEqual(
            report["baselines"]["structured"]["summary"]["mean_warning_days"], 2
        )
        self.assertEqual(
            report["baselines"]["extraction"]["summary"]["mean_warning_days"], 7
        )
        self.assertEqual(
            report["baselines"]["extraction"]["summary"]["false_alert_rate"], 0
        )

    def test_repeated_structured_information_adds_no_benefit(self):
        scenario, claim = fixture()
        scenario.records.messages = [
            replace(scenario.records.messages[0], known_on=day(8))
        ]
        claim = replace(claim, known_on=day(8))
        report = replay(scenario, lambda *_: claim, horizon_days=7)
        self.assertEqual(
            report["baselines"]["structured"], report["baselines"]["extraction"]
        )

    def test_newer_commitment_wins_and_future_claim_is_hidden(self):
        scenario, claim = fixture()
        self.assertEqual(
            evidence_supply(scenario.records, day(2), [claim])[0].available_on, day(5)
        )
        stale = replace(claim, date=day(25))
        self.assertEqual(
            evidence_supply(scenario.records, day(8), [stale])[0].available_on, day(15)
        )

    def test_split_keeps_received_quantity_and_retraction_restores_contract(self):
        scenario, claim = fixture()
        scenario.records.receipts = [Receipt("P", 1, day(4), day(4))]
        split = replace(
            claim, kind="split_delivery", first_date=day(4), first_quantity=1
        )
        supply = evidence_supply(scenario.records, day(4), [split])
        self.assertEqual(
            [(s.quantity, s.available_on) for s in supply], [(1, day(4)), (1, day(15))]
        )
        retract = replace(
            claim,
            message_id="M2",
            known_on=day(4),
            kind="on_schedule",
            date=None,
            precision=None,
        )
        supply = evidence_supply(scenario.records, day(4), [split, retract])
        self.assertEqual(supply[-1].available_on, day(5))

    def test_week_uses_end_of_week_and_unknown_cache_fails(self):
        scenario, claim = fixture()
        weekly = replace(claim, date=day(14), precision="week")
        self.assertEqual(
            evidence_supply(scenario.records, day(3), [weekly])[0].available_on, day(20)
        )

        def missing(*_):
            raise FileNotFoundError("missing cache")

        with self.assertRaises(FileNotFoundError):
            replay(scenario, missing, horizon_days=7)
