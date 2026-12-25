"""guard_v6 並行比較の接続テスト。

現行抽出の候補表から guard_v6.Candidate を組み立てる際の原則を確認する:
- 期間は書類一覧の生 periodEnd を正とする
- スコープは表・節の根拠がある場合だけ設定する（推測しない）
- 単位は明記された場合だけ倍率を渡す（既定の仮定は渡さない）
- B/S は円整数がないため bs=None で判定する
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

import pandas as pd

import firebase_master_test as m


class FakeSearcher:
    def __init__(self, period_end):
        self.df_docs = pd.DataFrame(
            [{"docID": "DOC1", "periodEnd": period_end}]
        )


def candidate_table(**overrides):
    t = {
        "stage": "candidate_gain",
        "file": "XBRL/PublicDoc/honbun.htm",
        "table_index": 51,
        "subtotal_value": 230933,
        "subtotal_book": 300000,
        "subtotal_cost": 69067,
        "unit_multiplier": 1000000,
        "unit_explicit": True,
        "reject_reason": None,
        "period_restricted": True,
        "period_header_text": "当連結会計年度（2026年3月31日）",
        "table_text": "種類連結貸借対照表計上額取得原価差額株式小計",
        "prev_text": "有価証券関係",
    }
    t.update(overrides)
    return t


class TestGuardV6Comparison(unittest.TestCase):
    def test_current_candidate_becomes_bs_missing(self):
        sec_diag = {"tables": [candidate_table()]}
        res = m.run_guard_v6_comparison(
            FakeSearcher("2026-03-31"), "DOC1", "1812", sec_diag
        )
        self.assertTrue(res["available"])
        self.assertEqual(res["decision"]["status"], "candidate")
        self.assertEqual(res["decision"]["reason"], "bs_missing")
        self.assertEqual(res["candidates"][0]["gross"], 230933)
        self.assertEqual(res["candidates"][0]["evidence"], "dated_group")

    def test_prior_period_candidate_is_not_found(self):
        sec_diag = {"tables": [candidate_table(
            period_header_text="当連結会計年度（2025年3月31日）"
        )]}
        res = m.run_guard_v6_comparison(
            FakeSearcher("2026-03-31"), "DOC1", "1812", sec_diag
        )
        self.assertTrue(res["available"])
        self.assertEqual(res["decision"]["status"], "not_found")

    def test_scope_unknown_blocks_decision(self):
        sec_diag = {"tables": [candidate_table(
            table_text="種類貸借対照表計上額取得原価差額株式小計",
            prev_text="",
        )]}
        res = m.run_guard_v6_comparison(
            FakeSearcher("2026-03-31"), "DOC1", "1812", sec_diag
        )
        self.assertFalse(res["available"])
        self.assertEqual(res["reason"], "scope_unknown")

    def test_implicit_unit_is_not_passed(self):
        sec_diag = {"tables": [candidate_table(unit_explicit=False)]}
        res = m.run_guard_v6_comparison(
            FakeSearcher("2026-03-31"), "DOC1", "1812", sec_diag
        )
        self.assertTrue(res["available"])
        self.assertIsNone(res["candidates"][0]["multiplier"])
        self.assertFalse(res["candidates"][0]["checked"])
        self.assertEqual(res["decision"]["status"], "review")

    def test_stacked_table_with_halfwidth_paren_caption(self):
        # 縦並び様式: 表内見出しに半角括弧で当期日付がある場合に
        # unique_local_date として取り出せること（実測の様式）
        sec_diag = {"tables": [candidate_table(
            period_restricted=False,
            period_header_text=None,
            table_text=(
                "区分当連結会計年度(2026年3月31日)"
                "連結貸借対照表計上額(百万円)取得原価(百万円)差額(百万円)"
                "株式300,00069,067230,933小計300,00069,067230,933"
            ),
        )]}
        res = m.run_guard_v6_comparison(
            FakeSearcher("2026-03-31"), "DOC1", "9301", sec_diag
        )
        self.assertTrue(res["available"])
        self.assertEqual(res["candidates"][0]["end"], "2026-03-31")
        self.assertEqual(res["candidates"][0]["evidence"], "unique_local_date")
        self.assertEqual(res["decision"]["status"], "candidate")

    def test_local_period_heading_from_full_prev_text(self):
        # 前置きが長い様式: 日付は記録用テキストの範囲外にあるが、
        # ウォーカーが全文から拾った見出しで期間が定まること
        sec_diag = {"tables": [candidate_table(
            period_restricted=False,
            period_header_text=None,
            table_text="種類連結貸借対照表計上額取得原価差額株式小計",
            prev_text="有価証券関係",
            local_period_heading="当連結会計年度(自2025年4月1日至2026年3月31日)",
        )]}
        res = m.run_guard_v6_comparison(
            FakeSearcher("2026-03-31"), "DOC1", "6178", sec_diag
        )
        self.assertTrue(res["available"])
        self.assertEqual(res["candidates"][0]["end"], "2026-03-31")
        self.assertEqual(res["candidates"][0]["evidence"], "unique_local_date")
        self.assertEqual(res["decision"]["status"], "candidate")

    def test_no_candidates_reason(self):
        res = m.run_guard_v6_comparison(
            FakeSearcher("2026-03-31"), "DOC1", "3402", {"tables": []}
        )
        self.assertFalse(res["available"])
        self.assertEqual(res["reason"], "no_candidates")

    def test_detail_sum_candidate_is_skipped(self):
        sec_diag = {"tables": [candidate_table(subtotal_value=None)]}
        res = m.run_guard_v6_comparison(
            FakeSearcher("2026-03-31"), "DOC1", "1812", sec_diag
        )
        self.assertEqual(res["skipped_candidates"][0]["reason"],
                         "detail_sum_not_supported")


if __name__ == "__main__":
    unittest.main()
