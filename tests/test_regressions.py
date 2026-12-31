"""Independent counterexamples from the v0.1 review."""

import unittest
from dataclasses import replace
from datetime import date

from lineageops.claims import Reading, Unsupported, accept, states
from lineageops.domain import (
    Alternate,
    BomLine,
    Commitment,
    HoldRelease,
    InspectionHold,
    Message,
    MessageTruth,
    Operation,
    OrderLine,
    OrderTruth,
    PastDelivery,
    Receipt,
    Records,
    Reservation,
    Stock,
    Unit,
)
from lineageops.extract import matches
from lineageops.forecast import fit, predict
from lineageops.generate import Scenario
from lineageops.planning import Line, approved_alternates, planned_supply
from lineageops.score_forecast import Case, cases, summarize


def day(n):
    return date(2027, 6, n)


ORDER = OrderLine("PO1", "X", "S1", 10, day(1), date(2027, 1, 1))


def claim(text, **changes):
    values = dict(
        kind="new_date",
        date="2027-06-20",
        precision="day",
        first_date=None,
        first_quantity=None,
        evidence=text,
    )
    return accept(
        Reading(**(values | changes)), Message("M1", "S1", "PO1", text, day(1)), ORDER
    )


class PlanningRegressions(unittest.TestCase):
    def test_lot_hold_partial_release_and_rehold(self):
        records = Records(
            orders=[ORDER],
            receipts=[
                Receipt("PO1", 6, day(1), day(1), "R1"),
                Receipt("PO1", 4, day(2), day(2), "R2"),
            ],
            holds=[
                InspectionHold("PO1", 4, day(2), day(2), "R2", "H1"),
                InspectionHold("PO1", 1, day(4), day(4), "R2", "H2"),
            ],
            releases=[HoldRelease("PO1", day(3), day(3), "H1", 2)],
        )
        supply = planned_supply(records, day(4))
        self.assertEqual(sum(s.quantity for s in supply if s.available_on), 7)
        self.assertEqual(sum(s.quantity for s in supply if s.available_on == day(1)), 6)
        records.releases.append(HoldRelease("PO1", day(5), day(5), "H1", 2))
        supply = planned_supply(records, day(5))
        self.assertEqual(sum(s.quantity for s in supply if s.available_on), 9)

    def usable(self, on, receipts, holds, releases=()):
        records = Records(
            orders=[ORDER],
            receipts=receipts,
            holds=holds,
            releases=list(releases),
        )
        supply = planned_supply(records, on)
        self.assertEqual(sum(s.quantity for s in supply), 10)
        return (
            sum(s.quantity for s in supply if s.available_on and s.available_on <= on),
            sum(s.quantity for s in supply if s.available_on is None),
        )

    def test_released_stock_can_be_held_again_the_same_day(self):
        found = self.usable(
            day(4),
            [Receipt("PO1", 10, day(1), day(1), "R1")],
            [
                InspectionHold("PO1", 10, day(1), day(1), "R1", "H1"),
                InspectionHold("PO1", 4, day(3), day(3), "R1", "H2"),
            ],
            [HoldRelease("PO1", day(3), day(3), "H1")],
        )
        self.assertEqual(found, (6, 4))

    def test_hold_and_release_on_one_day_leave_everything_usable(self):
        found = self.usable(
            day(2),
            [Receipt("PO1", 10, day(1), day(1))],
            [InspectionHold("PO1", 3, day(1), day(1))],
            [HoldRelease("PO1", day(1), day(1))],
        )
        self.assertEqual(found, (10, 0))

    def test_hold_recorded_before_its_receipt_is_not_promised(self):
        receipt = Receipt("PO1", 10, day(1), day(3), "R1")
        hold = InspectionHold("PO1", 2, day(1), day(2), "R1", "H1")
        self.assertEqual(self.usable(day(2), [receipt], [hold]), (0, 2))
        self.assertEqual(self.usable(day(3), [receipt], [hold]), (8, 2))

    def test_release_recorded_before_its_hold_changes_nothing_yet(self):
        found = self.usable(
            day(4),
            [Receipt("PO1", 10, day(1), day(1), "R1")],
            [InspectionHold("PO1", 2, day(1), day(5), "R1", "H1")],
            [HoldRelease("PO1", day(3), day(3), "H1")],
        )
        self.assertEqual(found, (10, 0))

    def test_ambiguous_lot_and_overrelease_are_rejected(self):
        records = Records(
            orders=[ORDER],
            receipts=[
                Receipt("PO1", 6, day(1), day(1), "R1"),
                Receipt("PO1", 4, day(2), day(2), "R2"),
            ],
            holds=[InspectionHold("PO1", 2, day(2), day(2))],
        )
        with self.assertRaises(ValueError):
            planned_supply(records, day(3))
        records.holds = [InspectionHold("PO1", 2, day(2), day(2), "R1", "H1")]
        records.releases = [HoldRelease("PO1", day(3), day(3), "H1", 3)]
        with self.assertRaises(ValueError):
            planned_supply(records, day(3))

    def test_base_demand_consumes_alternate_stock(self):
        records = Records(
            stock=[Stock("Y", 1)],
            alternates=[Alternate("X", "Y", 1, 2)],
            operations=[Operation("OP", "m", 0)],
            units=[Unit(2, day(3))],
            bom=[BomLine("OP", "Y", 1, 2, 2)],
        )
        line = Line(day(3), 1, "OP", "X", "A", 1, None, 1, ())
        self.assertEqual(approved_alternates(records, line), [])

    def test_missing_commitment_uses_contract_date(self):
        self.assertEqual(
            planned_supply(Records(orders=[ORDER]), date(2027, 5, 1))[0],
            __import__("lineageops.planning", fromlist=["Supply"]).Supply(
                "PO1", 10, day(1)
            ),
        )

    def test_invalid_input_is_rejected(self):
        invalid = [
            Records(orders=[ORDER, ORDER]),
            Records(stock=[Stock("X", -1)]),
            Records(receipts=[Receipt("missing", 1, day(1), day(1))]),
            Records(orders=[ORDER], receipts=[Receipt("PO1", 11, day(1), day(1))]),
        ]
        for records in invalid:
            with self.subTest(records=records), self.assertRaises(ValueError):
                records.validate()

    def test_partial_hold_leaves_unheld_quantity_usable(self):
        records = Records(
            orders=[ORDER],
            commitments=[Commitment("PO1", day(1), ORDER.known_on)],
            receipts=[Receipt("PO1", 10, day(1), day(1))],
            holds=[InspectionHold("PO1", 2, day(1), day(1))],
        )
        supply = planned_supply(records, day(2))
        self.assertEqual(sum(s.quantity for s in supply if s.available_on), 8)
        self.assertEqual(sum(s.quantity for s in supply), 10)

    def test_reserved_alternate_is_not_available(self):
        records = Records(
            stock=[Stock("Y", 1)],
            reservations=[Reservation("Y", 2, "OP", 1)],
            alternates=[Alternate("X", "Y", 1, 2)],
            operations=[Operation("OP", "m", 0)],
            units=[Unit(2, day(3))],
            bom=[BomLine("OP", "Y", 1, 2, 2)],
        )
        line = Line(day(3), 1, "OP", "X", "A", 1, None, 1, ())
        self.assertEqual(approved_alternates(records, line), [])

    def test_alternate_wrong_revision_is_not_available(self):
        records = Records(
            stock=[Stock("Y", 1, "B")], alternates=[Alternate("X", "Y", 1, 2)]
        )
        line = Line(day(3), 1, "OP", "X", "A", 1, None, 1, ())
        self.assertEqual(approved_alternates(records, line), [])


class ClaimRegressions(unittest.TestCase):
    def test_explicit_wrong_year_is_rejected(self):
        for text in (
            "Arrival June 20, 2028.",
            "Arrival 20 June 2028.",
            "Arrival 6/20/2028.",
        ):
            with self.subTest(text=text), self.assertRaises(Unsupported):
                claim(text)

    def test_quote_that_stops_before_another_year_is_rejected(self):
        for text, quote in (
            ("Arrival June 20, 2028.", "Arrival June 20"),
            ("Arrival June 20 (2028).", "June 20"),
            ("Arrival 6/20/28.", "6/20"),
        ):
            with self.subTest(text=text), self.assertRaises(Unsupported):
                claim(text, evidence=quote)

    def test_quote_may_leave_out_the_full_stop_after_a_short_month(self):
        found = claim("Dock arrival 20 Jun. Ref 2591.", evidence="Dock arrival 20 Jun")
        self.assertEqual(found.date, day(20))

    def test_another_year_after_a_full_stop_is_rejected(self):
        due = date(2027, 6, 1)
        self.assertFalse(states("due 1 Jun. 2028", due, "day", due))
        self.assertTrue(states("due 1 Jun. 2027", due, "day", due))

    def test_right_year_and_plain_numbers_are_accepted(self):
        for text, quote in (
            ("Arrival 6/20/27.", "6/20/27"),
            ("Arrival June 20, 2027.", "June 20"),
            ("On June 20 1200 units arrive.", "On June 20"),
        ):
            with self.subTest(text=text):
                self.assertEqual(claim(text, evidence=quote).date, day(20))

    def split(self, text, first, quantity):
        return claim(
            text, kind="split_delivery", first_date=first, first_quantity=quantity
        )

    def test_split_needs_two_different_dates(self):
        with self.assertRaises(Unsupported):
            self.split("3 arrive June 20, rest unknown.", "2027-06-20", 3)

    def test_day_of_the_month_is_not_a_quantity(self):
        with self.assertRaises(Unsupported):
            self.split("Some arrive June 6, balance June 20.", "2027-06-06", 6)
        kept = self.split("6 arrive June 6, balance June 20.", "2027-06-06", 6)
        self.assertEqual(kept.first_quantity, 6)

    def test_split_requires_both_deliveries(self):
        with self.assertRaises(Unsupported):
            claim("Rest arrives June 20.", kind="split_delivery")

    def test_split_quantity_must_fit_order(self):
        for q in (0, -1, 10, 11):
            with self.subTest(quantity=q), self.assertRaises(Unsupported):
                claim(
                    f"{q} arrive June 1; balance June 20.",
                    kind="split_delivery",
                    first_date="2027-06-01",
                    first_quantity=q,
                )

    def test_precision_is_scored(self):
        result = claim("Arrival June 20.")
        truth = MessageTruth("M1", "PO1", "new_date", day(20), "week")
        self.assertFalse(matches(result, truth))

    def test_week_is_canonical_monday(self):
        result = claim(
            "Arrival the week of June 14.", date="2027-06-16", precision="week"
        )
        self.assertEqual(result.date, day(14))

    def test_message_order_mismatch_is_rejected(self):
        reading = Reading(
            kind="none",
            date=None,
            precision=None,
            first_date=None,
            first_quantity=None,
            evidence="",
        )
        with self.assertRaises(Unsupported):
            accept(reading, Message("M", "S2", "PO2", "hello", day(1)), ORDER)


class ForecastRegressions(unittest.TestCase):
    def test_no_history_abstains_from_date(self):
        result = predict(fit([]), ORDER, day(1), day(2))
        self.assertIsNone(result.expected)
        self.assertIsNone(result.high)

    def test_revised_promise_is_not_shifted_by_contract_slip(self):
        model = fit([PastDelivery("S1", day(1), day(11))] * 20)
        result = predict(model, ORDER, day(20), day(2))
        self.assertIsNone(result.expected)
        self.assertEqual(result.basis, "revised promise: uncalibrated")

    def test_future_history_is_hidden(self):
        records = Records(history=[PastDelivery("S1", day(1), day(20))])
        self.assertEqual(records.as_of(day(2)).history, [])

    def test_partial_receipt_remains_in_evaluation(self):
        records = Records(
            orders=[ORDER],
            commitments=[Commitment("PO1", day(1), ORDER.known_on)],
            receipts=[Receipt("PO1", 2, day(1), day(1))],
            history=[PastDelivery("S1", date(2026, 1, 1), date(2026, 1, 20))],
        )
        truth = OrderTruth("PO1", "partial_shipment", ((day(1), 2), (day(20), 8)))
        self.assertEqual(len(cases(Scenario(records, [truth], []), -2)), 1)

    def test_errors_are_compared_on_the_same_orders(self):
        def case(error, promise_error):
            return Case(True, None, None, error, promise_error, 1.0, 1.0)

        found = summarize([case(4, 6), case(None, 0)])
        self.assertEqual((found["error_days"], found["promise_error_days"]), (4, 6))
        self.assertEqual(found["promise_error_without_forecast"], 0)

    def test_unknown_order_is_not_forecast(self):
        records = Records(
            orders=[replace(ORDER, known_on=day(2))],
            commitments=[Commitment("PO1", day(1), day(2))],
        )
        truth = OrderTruth("PO1", "on_time", ((day(1), 10),))
        self.assertEqual(cases(Scenario(records, [truth], []), 1), [])
