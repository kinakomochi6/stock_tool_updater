"""会社台帳（registry.py）のテスト。Firestore はフェイクで置き換える。"""
import datetime as dt
import unittest

import registry as reg

NOW = "2026-12-26T00:00:00+00:00"


class FakeSnap:
    def __init__(self, data):
        self._data = data

    def to_dict(self):
        return self._data


class FakeRef:
    def __init__(self, db, key):
        self.db = db
        self.key = key

    def get(self, transaction=None):
        return FakeSnap(self.db.store.get(self.key))

    def set(self, data, merge=False):
        if merge and isinstance(self.db.store.get(self.key), dict):
            self.db.store[self.key] = {**self.db.store[self.key], **data}
        else:
            self.db.store[self.key] = data

    def collection(self, name):
        return FakeCollection(self.db, f"{self.key}/{name}")


class FakeCollection:
    def __init__(self, db, path):
        self.db = db
        self.path = path

    def document(self, name):
        return FakeRef(self.db, f"{self.path}/{name}")


class FakeTxn:
    def __init__(self, db):
        self.db = db
        self.writes = []

    def set(self, ref, data, merge=False):
        self.writes.append((ref.key, data))
        self.db.store[ref.key] = data


class FakeDb:
    def __init__(self):
        self.store = {}

    def collection(self, name):
        return FakeCollection(self, name)

    def transaction(self):
        return FakeTxn(self)


def make_record(bs_state="verified", bs_applied=True):
    bs = reg.build_part(
        selected="DOC1", signature=reg.bs_signature("1234", reg.bs_evidence("DOC1", "2026-03-31"), "1.0"),
        state=bs_state, applied=bs_applied, now=NOW,
    )
    return reg.build_company_record(run_id="r", bs_part=bs, now=NOW)


class SignatureTest(unittest.TestCase):
    def test_bs_signature_inputs(self):
        base = reg.bs_signature("1234", reg.bs_evidence("DOC1", "2026-03-31"), "1.0")
        self.assertEqual(base, reg.bs_signature("1234", reg.bs_evidence("DOC1", "2026-03-31"), "1.0"))
        self.assertNotEqual(base, reg.bs_signature("1234", reg.bs_evidence("DOC2", "2026-03-31"), "1.0"))
        self.assertNotEqual(base, reg.bs_signature("1234", reg.bs_evidence("DOC1", "2026-09-30"), "1.0"))
        self.assertNotEqual(base, reg.bs_signature("1234", reg.bs_evidence("DOC1", "2026-03-31"), "2.0"))
        self.assertNotEqual(
            base, reg.bs_signature("1234", reg.bs_evidence("DOC1", "2026-03-31"), "1.0", events=[{"x": 1}])
        )

    def test_note_signature_inputs(self):
        base = reg.note_signature("1234", reg.note_evidence("DOC1"), "guard-v6")
        self.assertNotEqual(base, reg.note_signature("1234", reg.note_evidence("DOC2"), "guard-v6"))
        self.assertNotEqual(base, reg.note_signature("1234", reg.note_evidence("DOC1"), "guard-v7"))

    def test_build_part_applied_omitted(self):
        part = reg.build_part(
            selected="D", signature="s", state="quarantined",
            applied=False, now=NOW,
        )
        self.assertNotIn("applied", part)
        part2 = reg.build_part(
            selected="D", signature="s", state="verified",
            applied=True, now=NOW,
        )
        self.assertEqual(part2["applied"], "s")

    def test_retry_backoff(self):
        self.assertIsNone(reg.next_retry_delay(1))
        self.assertEqual(reg.next_retry_delay(2), dt.timedelta(days=1))
        self.assertEqual(reg.next_retry_delay(3), dt.timedelta(days=3))
        self.assertEqual(reg.next_retry_delay(4), dt.timedelta(days=7))
        self.assertEqual(reg.next_retry_delay(9), dt.timedelta(days=7))

    def test_build_part_attempts_and_retry_clearing(self):
        part = reg.build_part(
            selected="D", signature="s", state="verified",
            applied=True, now=NOW, attempts=0, retry_at=None,
        )
        self.assertEqual(part["attempts"], 0)
        self.assertIn("retry_at", part)
        self.assertIsNone(part["retry_at"])

    def test_history_flag(self):
        record = reg.build_company_record(
            run_id="r", history_applied=True, now=NOW
        )
        self.assertEqual(record["history"]["appliedAt"], NOW)
        record2 = reg.build_company_record(run_id="r", now=NOW)
        self.assertNotIn("history", record2)


class RecordCompanyTest(unittest.TestCase):
    def setUp(self):
        self.db = FakeDb()
        reg.touch_run_state(self.db, run_id="r", epoch=2, now=NOW)

    def test_commit_then_duplicate(self):
        record = make_record()
        result = reg.record_company(
            self.db, "1234", record, run_id="r", epoch=2, work_id="w1"
        )
        self.assertEqual(result, "committed")
        stored = self.db.store["private_registry/1234"]
        self.assertEqual(stored["revision"], 1)
        self.assertEqual(stored["bs"]["state"], "verified")
        self.assertIn("private_runs/r/issuers/1234", self.db.store)
        again = reg.record_company(
            self.db, "1234", record, run_id="r", epoch=2, work_id="w1"
        )
        self.assertEqual(again, "duplicate")
        self.assertEqual(self.db.store["private_registry/1234"]["revision"], 1)

    def test_nested_merge_preserves_other_part(self):
        reg.record_company(
            self.db, "1234", make_record(), run_id="r", epoch=2, work_id="w1"
        )
        note = reg.build_part(
            selected="DOC9",
            signature=reg.note_signature("1234", reg.note_evidence("DOC9"), "guard-v6"),
            state="verified", applied=True, now=NOW,
        )
        record2 = reg.build_company_record(run_id="r", note_part=note, now=NOW)
        reg.record_company(
            self.db, "1234", record2, run_id="r", epoch=2, work_id="w2"
        )
        stored = self.db.store["private_registry/1234"]
        self.assertEqual(stored["revision"], 2)
        self.assertIn("bs", stored)
        self.assertEqual(stored["note"]["selected"], "DOC9")

    def test_stale_worker_rejected(self):
        with self.assertRaises(RuntimeError):
            reg.record_company(
                self.db, "1234", make_record(), run_id="r", epoch=99,
                work_id="w9",
            )

    def test_revision_conflict_detected(self):
        reg.record_company(
            self.db, "1234", make_record(), run_id="r", epoch=2, work_id="w1"
        )
        refs = {
            "control": self.db.collection("private_state").document("edinet"),
            "receipt": self.db.collection("private_runs").document("r")
            .collection("receipts").document("9999"),
            "registry": self.db.collection("private_registry").document("1234"),
        }
        with self.assertRaises(RuntimeError):
            reg._apply_registry_txn(
                FakeTxn(self.db), refs, code="1234", record=make_record(),
                run_id="r", epoch=2, work_id="other", expected_revision=0,
            )

    def test_dry_run_writes_nothing(self):
        result = reg.record_company(
            None, "1234", make_record(), run_id="r", epoch=2,
            work_id="w1", dry_run=True,
        )
        self.assertEqual(result, "dry_run")


if __name__ == "__main__":
    unittest.main()
