import json
import unittest

from lineageops.grounding import Answer, Finding, merge, render

EVIDENCE = [
    json.dumps(
        {
            "result": {
                "today": "2027-04-26",
                "shown": [
                    {
                        "part_number": "LO-1",
                        "needed_on": "2027-05-01",
                        "order_ids": ["PO-1"],
                        "short_quantity": 2,
                    },
                    {
                        "part_number": "LO-2",
                        "needed_on": "2027-06-01",
                        "order_ids": ["PO-2"],
                        "short_quantity": 5,
                    },
                ],
            }
        }
    ),
    json.dumps(
        {
            "message_id": "MSG-1",
            "result": {
                "supported": True,
                "message_id": "MSG-1",
                "order_id": "PO-1",
                "date": "2027-05-09",
                "quote": "will not land until May 9",
            },
        }
    ),
]


def answer(*findings: Finding, recommendation: str = "Chase it.") -> str:
    found = Answer(findings=list(findings), recommendation=recommendation)
    return render(found, EVIDENCE, "What should I chase?")


class GroundingTests(unittest.TestCase):
    def test_a_finding_that_a_tool_shows_is_written_out(self):
        text = answer(
            Finding(
                kind="may_stop",
                order_id="PO-1",
                part_number="LO-1",
                needed_on="2027-05-01",
                short_quantity=2,
            ),
            Finding(
                kind="supplier_said",
                message_id="MSG-1",
                quote="until May 9",
                supplier_date="2027-05-09",
            ),
        )
        self.assertIn("order PO-1, part LO-1, needed 2027-05-01, short 2", text)
        self.assertIn('message MSG-1, "until May 9", supplier says 2027-05-09', text)
        self.assertNotIn("Left out", text)

    def test_what_no_tool_returned_is_left_out(self):
        invented = [
            Finding(kind="may_stop", order_id="PO-9"),
            Finding(kind="may_stop", part_number="LO-1", short_quantity=7),
            Finding(kind="may_stop", needed_on="2027-07-01"),
            Finding(kind="supplier_said", quote="will arrive tomorrow"),
            # Each value is real, but they belong to different orders.
            Finding(kind="may_stop", order_id="PO-1", needed_on="2027-06-01"),
            # The planning system never showed the supplier's date as its own.
            Finding(kind="calculated", order_id="PO-1", ready_on="2027-05-09"),
        ]
        text = answer(*invented)
        self.assertIn("No finding could be checked", text)
        self.assertEqual(text.split("together\n")[1].count("\n- "), 5)

    def test_names_in_the_models_words_that_no_tool_returned_are_listed(self):
        text = answer(recommendation="Chase PO-1 and PO-77 before 2027-08-01.")
        self.assertIn("in no tool result: PO-77, 2027-08-01", text)

    def test_a_subagents_copy_of_the_evidence_is_not_counted_twice(self):
        self.assertEqual(merge(["a"], ["a", "b"]), ["a", "b"])


if __name__ == "__main__":
    unittest.main()
