import unittest
from dataclasses import replace
from datetime import date, timedelta

from lineageops.claims import Claim
from lineageops.compare import key_claims
from lineageops.domain import (
    BomLine,
    Commitment,
    Operation,
    OrderLine,
    PastDelivery,
    Records,
    Unit,
)
from lineageops.forecast import fit
from lineageops.generate import generate
from lineageops.metrics import Run, measure, threshold_for
from lineageops.replay import apply_claims, scores

PLACED = date(2027, 1, 1)
DUE = date(2027, 6, 1)
NEED = date(2027, 6, 11)
TODAY = date(2027, 5, 1)


def records() -> Records:
    """One operation that needs eight of one part, on one order."""
    slips = [0] * 95 + [30] * 5
    return Records(
        operations=[Operation("OP", "fan", 0)],
        bom=[BomLine("OP", "X", 8, 1, 1)],
        units=[Unit(1, NEED)],
        orders=[OrderLine("PO-1", "X", "S01", 8, DUE, PLACED)],
        commitments=[Commitment("PO-1", DUE, PLACED)],
        history=[PastDelivery("S01", DUE, DUE + timedelta(days=s)) for s in slips],
    )


def later_delay(claims: list[Claim]) -> list[Claim]:
    warning = claim("possible_delay", TODAY + timedelta(days=1))
    return [*claims, replace(warning, message_id="MSG-2")]


class VagueDelayTests(unittest.TestCase):
    def test_a_vague_delay_keeps_the_last_stated_date(self):
        late = NEED + timedelta(days=30)
        said = later_delay([claim("new_date", day=late)])
        changed, _, doubted = apply_claims(records(), said, TODAY + timedelta(days=2))
        self.assertEqual(changed.commitments[-1].promised_date, late)
        self.assertEqual(doubted, {"PO-1"})


def claim(kind, known_on=TODAY, day=None, first=None, quantity=None) -> Claim:
    return Claim(
        "MSG-1", "PO-1", "X", known_on, kind, day, "day", first, quantity, "text"
    )


def risk(claims, day=TODAY, data=None) -> float:
    data = data or records()
    return scores(data, fit(data.history), claims, day, 60)[1, "OP"][1]


class ReplayTests(unittest.TestCase):
    def test_on_time_order_is_low_risk(self):
        self.assertLess(risk([]), 0.1)

    def test_later_date_in_a_message_raises_the_risk_to_certain(self):
        self.assertEqual(risk([claim("new_date", day=NEED + timedelta(9))]), 1.0)

    def test_message_not_yet_received_is_not_used(self):
        later = claim("new_date", TODAY + timedelta(1), NEED + timedelta(9))
        self.assertEqual(risk([later]), risk([]))

    def test_newer_date_in_the_system_replaces_the_claim(self):
        data = records()
        data.commitments.append(Commitment("PO-1", DUE, TODAY))
        old = claim("new_date", TODAY - timedelta(3), NEED + timedelta(9))
        self.assertEqual(risk([old], data=data), risk([], data=data))

    def test_week_that_holds_the_system_date_changes_nothing(self):
        data = records()
        data.commitments.append(
            Commitment("PO-1", date(2027, 6, 17), TODAY - timedelta(1))
        )
        week = replace(claim("new_date", day=date(2027, 6, 14)), precision="week")
        changed, _, _ = apply_claims(data, [week], TODAY)
        self.assertEqual(changed.commitments, data.commitments)

    def test_other_week_is_taken_as_its_last_day(self):
        week = replace(claim("new_date", day=date(2027, 6, 14)), precision="week")
        changed, _, _ = apply_claims(records(), [week], TODAY)
        self.assertEqual(changed.commitments[-1].promised_date, date(2027, 6, 20))

    def test_system_date_recorded_the_same_day_is_kept(self):
        data = records()
        data.commitments.append(Commitment("PO-1", DUE, TODAY))
        same_day = claim("new_date", day=NEED + timedelta(9))
        self.assertEqual(risk([same_day], data=data), risk([], data=data))

    def test_revised_date_is_not_delayed_again(self):
        # A usual delay on top of June 9 would miss the June 11 need.
        self.assertEqual(risk([claim("new_date", day=date(2027, 6, 9))]), 0.0)

    def test_vague_warning_raises_the_risk_without_making_it_certain(self):
        warned = risk([claim("possible_delay")])
        self.assertGreater(warned, risk([]))
        self.assertGreaterEqual(warned, 0.5)

    def test_split_delivery_divides_the_open_quantity(self):
        rest = NEED + timedelta(9)
        split = claim("split_delivery", day=rest, first=DUE, quantity=3)
        _, supply, _ = apply_claims(records(), [split], TODAY)
        self.assertEqual(
            [(s.quantity, s.available_on) for s in supply], [(3, DUE), (5, rest)]
        )


class MetricTests(unittest.TestCase):
    def test_alerts_stops_and_lead_time_by_hand(self):
        need = date(2027, 6, 30)
        first, second = date(2027, 6, 2), date(2027, 6, 9)
        daily = {
            first: {(1, "A"): (need, 0.5), (1, "B"): (need, 0.0)},
            second: {(1, "A"): (need, 1.0), (1, "B"): (need, 0.2)},
        }
        runs = [Run(daily, {(1, "A"): need})]
        self.assertEqual(threshold_for(runs, 0.0), 1.0)
        found = measure(runs, 1.0)
        self.assertEqual((found["missed_share"], found["lead_days"]), (0.0, 21))
        self.assertEqual(found["false_alert_rate"], 0.0)
        self.assertEqual(found["top_priority"], 0.5)
        self.assertEqual(measure(runs, 0.1)["false_alert_rate"], 1.0)


class ScenarioTests(unittest.TestCase):
    def test_messages_change_risk_in_a_generated_scenario(self):
        scenario = generate(1, "dev")
        model = fit(scenario.records.history)
        day = date(2027, 5, 1)
        plain = scores(scenario.records, model, [], day, 60)
        read = scores(scenario.records, model, key_claims(scenario), day, 60)
        self.assertEqual(plain.keys(), read.keys())
        self.assertNotEqual(plain, read)


if __name__ == "__main__":
    unittest.main()
