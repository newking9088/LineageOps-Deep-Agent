"""Hand-worked cases. Each expected value was worked out on paper, not by the code.

The line has one operation on day 0 and one on day 5. Unit 1 starts June 1 and
unit 2 starts June 8. So the four needs are June 1, 6, 8 and 13.
"""

import unittest
from datetime import date

from lineageops.domain import (
    Alternate,
    BomLine,
    Commitment,
    HoldRelease,
    InspectionHold,
    Operation,
    OrderLine,
    OrderTruth,
    Receipt,
    Records,
    Reservation,
    Stock,
    Unit,
)
from lineageops.generate import generate
from lineageops.planning import (
    Supply,
    actual_supply,
    approved_alternates,
    changed_lines,
    plan,
    planned_supply,
)


def june(day: int) -> date:
    return date(2027, 6, day)


MAY = date(2027, 5, 1)


def line(operations=("OP-1",), **extra) -> Records:
    """Two units that each need one part X at each operation."""
    records = Records(
        operations=[Operation("OP-1", "a", 0), Operation("OP-2", "b", 5)],
        units=[Unit(1, june(1)), Unit(2, june(8))],
        bom=[BomLine(o, "X", 1, 1, 2) for o in operations],
    )
    for name, value in extra.items():
        setattr(records, name, value)
    return records


def order(order_id: str, quantity: int, due: date = MAY, revision="A") -> OrderLine:
    return OrderLine(order_id, "X", "S01", quantity, due, MAY, revision)


def short(result) -> list[tuple[int, str, int]]:
    return [(x.unit, x.operation_id, x.short_quantity) for x in result.shortages()]


class HandWorkedTests(unittest.TestCase):
    def test_on_time_supply_stops_nothing(self):
        records = line(orders=[order("A", 2)])
        self.assertIsNone(plan(records, [Supply("A", 2, june(1))]).first_stop())

    def test_late_supply_stops_the_first_unit(self):
        records = line(orders=[order("A", 2)])
        result = plan(records, [Supply("A", 2, june(4))])
        first = result.first_stop()
        self.assertEqual(
            (first.unit, first.need_date, first.ready_on), (1, june(1), june(4))
        )
        self.assertEqual(first.order_ids, ("A",))
        self.assertEqual(short(result), [(1, "OP-1", 1)])

    def test_stock_covers_a_late_order(self):
        records = line(orders=[order("A", 1)], stock=[Stock("X", 1)])
        self.assertEqual(short(plan(records, [Supply("A", 1, june(8))])), [])

    def test_shared_part_goes_to_the_earliest_operation(self):
        records = line(("OP-1", "OP-2"), orders=[order("A", 4)], stock=[Stock("X", 1)])
        result = plan(records, [Supply("A", 3, june(20))])
        self.assertEqual(
            short(result), [(1, "OP-2", 1), (2, "OP-1", 1), (2, "OP-2", 1)]
        )

    def test_reserved_stock_is_kept_for_its_unit(self):
        records = line(
            orders=[order("A", 1)],
            stock=[Stock("X", 1)],
            reservations=[Reservation("X", 2, "OP-1", 1)],
        )
        self.assertEqual(
            short(plan(records, [Supply("A", 1, june(3))])), [(1, "OP-1", 1)]
        )

    def test_a_late_lot_moves_the_shortage_to_a_later_unit(self):
        records = line(orders=[order("A", 1), order("B", 1)])
        on_time = [Supply("A", 1, june(1)), Supply("B", 1, june(8))]
        a_is_late = [Supply("A", 1, june(20)), Supply("B", 1, june(1))]
        before, after = plan(records, on_time), plan(records, a_is_late)
        # Unit 1 takes the lot meant for unit 2, so unit 2 is the one stopped.
        self.assertEqual(short(after), [(2, "OP-1", 1)])
        self.assertEqual([new.unit for _, new in changed_lines(before, after)], [2])

    def test_partial_quantity_is_reported(self):
        records = line(orders=[order("A", 5)])
        records.bom = [BomLine("OP-1", "X", 5, 1, 1)]
        supply = [Supply("A", 2, june(1)), Supply("A", 3, june(9))]
        first = plan(records, supply).first_stop()
        self.assertEqual((first.short_quantity, first.ready_on), (3, june(9)))

    def test_old_revision_cannot_cover_the_new_one(self):
        records = line(orders=[order("A", 1, revision="A")])
        records.bom = [BomLine("OP-1", "X", 1, 2, 2, revision="B")]
        first = plan(records, [Supply("A", 1, june(1))]).first_stop()
        self.assertEqual((first.unit, first.revision, first.ready_on), (2, "B", None))

    def test_held_stock_is_unusable_until_released(self):
        records = line(
            orders=[order("A", 2, june(1))],
            commitments=[Commitment("A", june(1), MAY)],
            receipts=[Receipt("A", 2, june(1), june(1))],
            holds=[InspectionHold("A", 2, june(1), june(1))],
            releases=[HoldRelease("A", june(10), june(10))],
        )
        waiting = plan(records, planned_supply(records, june(2)))
        self.assertEqual(short(waiting), [(1, "OP-1", 1), (2, "OP-1", 1)])
        released = plan(records, planned_supply(records, june(10)))
        self.assertEqual(short(released), [(1, "OP-1", 1), (2, "OP-1", 1)])
        self.assertEqual({x.ready_on for x in released.shortages()}, {june(10)})

    def test_planned_supply_sees_only_what_was_known(self):
        records = line(
            orders=[order("A", 2, june(1))],
            commitments=[
                Commitment("A", june(1), MAY),
                Commitment("A", june(15), june(3)),
            ],
        )
        self.assertEqual(planned_supply(records, MAY)[0].available_on, june(1))
        # Overdue and not yet updated: it cannot arrive before the next day.
        self.assertEqual(planned_supply(records, june(2))[0].available_on, june(3))
        self.assertEqual(planned_supply(records, june(3))[0].available_on, june(15))

    def test_alternate_is_offered_only_for_approved_units(self):
        records = line(
            orders=[order("A", 2)],
            alternates=[Alternate("X", "Y", 2, 2)],
            stock=[Stock("Y", 1)],
        )
        first, second = plan(records, [Supply("A", 2, june(30))]).shortages()
        self.assertEqual(approved_alternates(records, first), [])
        self.assertEqual(approved_alternates(records, second), ["Y"])


class GeneratedScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scenario = generate(1)

    def test_nothing_stops_when_every_order_keeps_its_contract_date(self):
        records = self.scenario.records
        on_time = [
            OrderTruth(o.order_id, "on_time", ((o.contract_date, o.quantity),))
            for o in records.orders
        ]
        self.assertEqual(plan(records, actual_supply(on_time)).shortages(), [])

    def test_the_answer_key_has_stops_but_not_one_for_every_late_order(self):
        records = self.scenario.records
        result = plan(records, actual_supply(self.scenario.truth))
        due = {o.order_id: o.contract_date for o in records.orders}
        late = [t for t in self.scenario.truth if t.deliveries[-1][0] > due[t.order_id]]
        self.assertGreater(len(result.shortages()), 0)
        stopping = {o for x in result.shortages() for o in x.order_ids}
        self.assertTrue({t.order_id for t in late} - stopping)

    def test_the_planning_view_changes_as_news_arrives(self):
        records = self.scenario.records
        start = records.units[0].start_date
        later = records.units[12].start_date
        early = plan(records, planned_supply(records, start))
        updated = plan(records, planned_supply(records, later))
        self.assertLess(len(early.shortages(later)), len(updated.shortages(later)))


if __name__ == "__main__":
    unittest.main()
