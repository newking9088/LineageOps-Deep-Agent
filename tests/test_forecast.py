import unittest
from datetime import date, timedelta

from lineageops.domain import OrderLine, PastDelivery
from lineageops.forecast import MIN_HISTORY, fit, predict, quantile
from lineageops.generate import generate
from lineageops.score_forecast import cases, summarize

DUE = date(2027, 6, 30)


def past(supplier: str, *slips: int) -> list[PastDelivery]:
    contract = date(2026, 1, 1)
    return [
        PastDelivery(supplier, contract, contract + timedelta(days=s)) for s in slips
    ]


def order(supplier: str) -> OrderLine:
    return OrderLine("A", "X", supplier, 1, DUE, date(2026, 10, 1))


def june(day: int) -> date:
    return date(2027, 6, day)


class ForecastTests(unittest.TestCase):
    def test_quantile_is_the_smallest_value_reaching_the_share(self):
        values = list(range(1, 11))
        self.assertEqual(
            [quantile(values, s) for s in (0.1, 0.5, 0.9)],
            [1, 5, 9],
        )

    def test_range_comes_from_the_suppliers_own_deliveries(self):
        # Fifteen deliveries on the date and five that were 20 days late.
        model = fit(past("S1", *[0] * 15, *[20] * 5) + past("S2", *[-2] * 80))
        result = predict(model, order("S1"), DUE, june(1))
        self.assertEqual((result.low, result.expected), (DUE, DUE))
        self.assertEqual(result.high, DUE + timedelta(days=20))
        self.assertEqual(result.late_probability, 0.25)
        self.assertEqual((result.basis, result.sample_size), ("supplier", 20))

    def test_little_history_falls_back_to_all_suppliers(self):
        model = fit(past("S1", 40) + past("S2", *[0] * MIN_HISTORY))
        result = predict(model, order("S1"), DUE, june(1))
        self.assertEqual(result.basis, "all suppliers")
        self.assertEqual(result.expected, DUE)

    def test_an_overdue_order_cannot_arrive_in_the_past(self):
        model = fit(past("S1", *[0] * 18, 10, 30))
        result = predict(model, order("S1"), DUE, DUE)
        self.assertEqual(result.low, DUE + timedelta(days=10))
        self.assertEqual(result.late_probability, 1.0)

    def test_later_than_anything_seen_is_labeled(self):
        model = fit(past("S1", *[0] * 20))
        day = DUE + timedelta(days=5)
        result = predict(model, order("S1"), DUE, day)
        self.assertEqual((result.expected, result.basis), (day + timedelta(1), "none"))

    def test_history_is_earlier_than_every_order_it_forecasts(self):
        records = generate(1).records
        newest = max(h.received_date for h in records.history)
        self.assertLess(newest, min(o.known_on for o in records.orders))

    def test_supplier_history_beats_the_pooled_late_estimate(self):
        results = []
        for seed in range(1, 6):
            results += cases(generate(seed, "held_out"))
        summary = summarize(results)
        self.assertGreaterEqual(summary["coverage"], 0.8)
        self.assertLess(summary["brier"], summary["brier_pooled"])

    def test_overdue_orders_can_be_scored(self):
        summary = summarize(cases(generate(1), lead_days=-2))
        self.assertEqual(summary["late_share"], 1.0)


if __name__ == "__main__":
    unittest.main()
