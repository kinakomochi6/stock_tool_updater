"""差分キュー計算（delta_plan）のテスト。

台帳の署名は registry.py の関数で作り、delta_plan 側の判定と
一致することを確認する（署名の不整合は差分化の要）。
"""
import datetime as dt
import unittest

import delta_plan
import registry as reg

NOW = dt.datetime(2026, 12, 26, 12, 0, tzinfo=dt.timezone.utc)
VERSIONS = {"bs": "1.0", "note": "guard-v6"}
CODE = "1234"


def selection(bs_doc="B1", bs_end="2026-03-31", note_doc="N1"):
    return {
        "bs": delta_plan.bs_evidence(bs_doc, bs_end),
        "note": delta_plan.note_evidence(note_doc),
    }


def ledger(bs_doc="B1", bs_end="2026-03-31", note_doc="N1",
           bs_state="verified", note_state="verified"):
    bs = {
        "selected": bs_doc,
        "applied": reg.bs_signature(CODE, reg.bs_evidence(bs_doc, bs_end), VERSIONS["bs"]),
        "state": bs_state,
    }
    note = {
        "selected": note_doc,
        "applied": reg.note_signature(CODE, reg.note_evidence(note_doc), VERSIONS["note"]),
        "state": note_state,
    }
    return {CODE: {"bs": bs, "note": note}}


def run_queue(sel, led, parts=("bs", "note")):
    return delta_plan.compute_delta_queue(
        [CODE], {CODE: sel}, led, VERSIONS, NOW, parts=parts
    )


class DeltaQueueTest(unittest.TestCase):
    def test_no_change_empty_queue(self):
        queue, deferred = run_queue(selection(), ledger())
        self.assertEqual(queue, {})
        self.assertEqual(deferred, {})

    def test_bs_doc_change_queues_with_regate(self):
        queue, _ = run_queue(selection(bs_doc="B2"), ledger())
        self.assertIn(CODE, queue)
        self.assertEqual(list(queue[CODE]["tasks"]), ["bs"])
        self.assertTrue(queue[CODE]["regate"])

    def test_note_doc_change_queues_note_only(self):
        queue, _ = run_queue(selection(note_doc="N2"), ledger())
        self.assertEqual(list(queue[CODE]["tasks"]), ["note"])

    def test_new_company_queues_both(self):
        queue, _ = run_queue(selection(), {})
        self.assertEqual(set(queue[CODE]["tasks"]), {"bs", "note"})

    def test_absence_confirmed_stays_empty(self):
        sel = {"bs": None, "note": None}
        led = {CODE: {
            "bs": {"selected": None,
                   "applied": reg.bs_signature(CODE, None, VERSIONS["bs"]),
                   "state": "confirmed_absent"},
            "note": {"selected": None,
                     "applied": reg.note_signature(CODE, None, VERSIONS["note"]),
                     "state": "confirmed_absent"},
        }}
        queue, _ = run_queue(sel, led)
        self.assertEqual(queue, {})

    def test_absence_unconfirmed_queues_review(self):
        sel = {"bs": None, "note": None}
        queue, _ = run_queue(sel, {})
        self.assertEqual(
            queue[CODE]["tasks"]["bs"]["action"], "review_absence"
        )

    def test_retry_defers(self):
        led = ledger(bs_state="partial")
        sig = reg.bs_signature(CODE, reg.bs_evidence("B1", "2026-03-31"), VERSIONS["bs"])
        led[CODE]["bs"] = {
            "selected": "B1", "attempted": sig, "state": "partial",
            "retry_at": (NOW + dt.timedelta(days=1)).isoformat(),
        }
        del led[CODE]["note"]
        queue, deferred = run_queue(
            {"bs": selection()["bs"], "note": None}, led
        )
        self.assertNotIn("bs", queue.get(CODE, {}).get("tasks", {}))
        self.assertIn(CODE, deferred)

    def test_version_bump_queues(self):
        queue, _ = delta_plan.compute_delta_queue(
            [CODE], {CODE: selection()}, ledger(),
            {"bs": "2.0", "note": "guard-v6"}, NOW,
        )
        self.assertIn("bs", queue[CODE]["tasks"])

    def test_bs_only_ignores_note_change(self):
        queue, _ = run_queue(
            selection(note_doc="N2"), ledger(), parts=("bs",)
        )
        self.assertEqual(queue, {})


if __name__ == "__main__":
    unittest.main()
