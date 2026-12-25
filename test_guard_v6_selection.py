"""guard_v6 による採用値決定（PR2）のテスト。

最大値採用を置き換えるのは、期間・スコープ・単位・検算が揃った
候補が一意に定まる場合だけ。それ以外は従来値を維持する。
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

import firebase_master_test as m


def table(**overrides):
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


FALLBACK = 999_000_000  # 従来（最大値）方式の値に相当するダミー


class TestGuardSelection(unittest.TestCase):
    def select(self, tables):
        return m.select_securities_value_with_end(
            "2026-03-31", "DOC1", "1812", tables, FALLBACK
        )

    def test_adopts_verified_period_candidate(self):
        out = self.select([table()])
        self.assertEqual(out["source"], "guard_v6")
        self.assertEqual(out["yen"], 230933 * 1000000)

    def test_prior_only_adopts_zero(self):
        # 当期分がなく、前期分だけが日付つきで存在する場合は0を採用
        # （三菱倉庫で前期分を誤採用した事例の一般化）
        out = self.select([table(
            period_header_text="当連結会計年度（2025年3月31日）"
        )])
        self.assertEqual(out["source"], "guard_v6")
        self.assertEqual(out["yen"], 0)

    def test_current_wins_over_prior(self):
        out = self.select([
            table(table_index=40,
                  period_header_text="当連結会計年度（2025年3月31日）",
                  subtotal_value=101164, subtotal_book=115599,
                  subtotal_cost=14435),
            table(),
        ])
        self.assertEqual(out["source"], "guard_v6")
        self.assertEqual(out["yen"], 230933 * 1000000)

    def test_implicit_unit_falls_back(self):
        out = self.select([table(unit_explicit=False)])
        self.assertEqual(out["source"], "fallback")
        self.assertEqual(out["yen"], FALLBACK)

    def test_no_candidates_falls_back(self):
        out = self.select([])
        self.assertEqual(out["source"], "fallback")
        self.assertEqual(out["reason"], "no_candidates")

    def test_scope_unknown_falls_back(self):
        out = self.select([table(
            table_text="種類貸借対照表計上額取得原価差額株式小計",
            prev_text="",
        )])
        self.assertEqual(out["source"], "fallback")
        self.assertEqual(out["reason"], "scope_unknown")

    def test_conflicting_current_groups_fall_back(self):
        out = self.select([
            table(),
            table(table_index=52, subtotal_value=100000,
                  subtotal_book=150000, subtotal_cost=50000),
        ])
        self.assertEqual(out["source"], "fallback")
        self.assertEqual(out["yen"], FALLBACK)

    def test_period_unknown_falls_back(self):
        out = m.select_securities_value_with_end(
            None, "DOC1", "1812", [table()], FALLBACK
        )
        self.assertEqual(out["source"], "fallback")
        self.assertEqual(out["reason"], "period_unknown")


if __name__ == "__main__":
    unittest.main()
