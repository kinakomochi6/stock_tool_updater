"""DELTA-SHADOW: 保存した日別一覧からの選択再現が実走査と一致すること。

差分化のシャドー実行では、書類選択を既存の find_best_bs_doc /
find_best_re_doc のまま、入力の供給元だけを保存済み一覧に替える。
ここでは同じ生データから作った実走査と影の選択が一致することと、
保存側に無い書類がある場合は不一致として検出されることを確認する。
"""
import sys
import types
import unittest

try:
    import firebase_admin  # noqa: F401
except ImportError:
    _stub = types.ModuleType("firebase_admin")
    _stub.credentials = types.SimpleNamespace()
    _stub.firestore = types.SimpleNamespace(SERVER_TIMESTAMP=object())
    sys.modules["firebase_admin"] = _stub
try:
    import yfinance  # noqa: F401
except ImportError:
    sys.modules["yfinance"] = types.ModuleType("yfinance")

import datetime
import json
import os
import tempfile
import unittest.mock

import pandas as pd

import edinet_delta as delta
import firebase_master_test as m

DAY1 = datetime.date(2026, 6, 2)
DAY2 = datetime.date(2026, 10, 2)
DAY3 = datetime.date(2027, 1, 15)


def raw_row(seq, doc_id, doc_type, period_end, submit):
    return {
        "seqNumber": seq, "docID": doc_id, "secCode": "12340",
        "edinetCode": "E00001", "filerName": "テスト株式会社",
        "docDescription": "有価証券報告書", "docTypeCode": doc_type,
        "xbrlFlag": "1", "periodEnd": period_end,
        "submitDateTime": submit, "withdrawalStatus": "",
    }


def payload(day, rows):
    return {
        "metadata": {
            "status": "200",
            "parameter": {"date": day.isoformat(), "type": "2"},
            "resultset": {"count": len(rows)},
        },
        "results": rows,
    }


def build_searcher(days):
    searcher = m.EdinetSearcher({})
    rows = list(delta.compatibility_rows(days, searcher))
    searcher.df_docs = pd.DataFrame(rows)
    return searcher


class DeltaShadowTest(unittest.TestCase):
    def setUp(self):
        self.rows1 = [raw_row(1, "A1", "120", "2026-03-31", "2026-06-02 09:00")]
        self.rows2 = [raw_row(1, "B1", "130", "2026-09-30", "2026-10-02 09:00")]
        self.days = {
            DAY1: delta.checked(DAY1, payload(DAY1, self.rows1)),
            DAY2: delta.checked(DAY2, payload(DAY2, self.rows2)),
        }
        self.tmp = tempfile.TemporaryDirectory()
        for day, rows in ((DAY1, self.rows1), (DAY2, self.rows2)):
            with open(
                os.path.join(self.tmp.name, f"{day.isoformat()}.json"),
                "w", encoding="utf-8",
            ) as fh:
                json.dump(payload(day, rows), fh, ensure_ascii=False)

    def tearDown(self):
        self.tmp.cleanup()

    def test_shadow_selection_matches_live(self):
        live = build_searcher(self.days)
        result = m.run_delta_shadow_comparison(live, self.tmp.name, ["1234"])
        self.assertTrue(result["all_match"])
        self.assertEqual(result["days_captured"], 2)
        entry = result["results"][0]
        self.assertEqual(entry["bs_live"], "B1")
        self.assertEqual(entry["bs_shadow"], "B1")
        # 注記側も期間末の新しい130（四半期）を選ぶのが現行仕様
        self.assertEqual(entry["re_live"], "B1")
        self.assertEqual(entry["re_shadow"], "B1")

    def test_missing_day_in_capture_is_detected(self):
        rows3 = [raw_row(1, "B2", "130", "2026-12-31", "2027-01-15 09:00")]
        days_live = dict(self.days)
        days_live[DAY3] = delta.checked(DAY3, payload(DAY3, rows3))
        live = build_searcher(days_live)
        result = m.run_delta_shadow_comparison(live, self.tmp.name, ["1234"])
        self.assertFalse(result["all_match"])
        self.assertEqual(result["bs_mismatch"], ["1234"])
        self.assertEqual(result["re_mismatch"], ["1234"])


class SnapshotBuilderTest(unittest.TestCase):
    def test_build_searcher_from_snapshot(self):
        rows1 = [raw_row(1, "A1", "120", "2026-03-31", "2026-06-02 09:00")]
        rows2 = [raw_row(1, "B1", "130", "2026-09-30", "2026-10-02 09:00")]
        with tempfile.TemporaryDirectory() as tmp:
            for day, rows in ((DAY1, rows1), (DAY2, rows2)):
                with open(
                    os.path.join(tmp, f"{day.isoformat()}.json"),
                    "w", encoding="utf-8",
                ) as fh:
                    json.dump(payload(day, rows), fh, ensure_ascii=False)
            searcher = m.build_searcher_from_snapshot(tmp, {})
            self.assertEqual(searcher.find_best_bs_doc("1234")[0], "B1")
            self.assertEqual(
                searcher.successful_fetch_dates,
                [DAY1.isoformat(), DAY2.isoformat()],
            )

    def test_snapshot_builder_rejects_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(RuntimeError):
                m.build_searcher_from_snapshot(tmp, {})


class ResolveCaptureDirTest(unittest.TestCase):
    def _args(self, shadow_delta=False):
        return types.SimpleNamespace(
            shadow_delta=shadow_delta, debug_dir="diag"
        )

    def test_flag_wins(self):
        with unittest.mock.patch.dict(os.environ, {"DELTA_CAPTURE_DIR": "envdir"}):
            self.assertEqual(
                m.resolve_delta_capture_dir(self._args(True)),
                os.path.join("diag", "delta_days"),
            )

    def test_env_used_without_flag(self):
        with unittest.mock.patch.dict(os.environ, {"DELTA_CAPTURE_DIR": "envdir"}):
            self.assertEqual(
                m.resolve_delta_capture_dir(self._args(False)), "envdir"
            )

    def test_disabled_by_default(self):
        with unittest.mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(m.resolve_delta_capture_dir(self._args(False)), "")


if __name__ == "__main__":
    unittest.main()
