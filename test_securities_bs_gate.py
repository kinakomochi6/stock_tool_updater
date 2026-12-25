"""有価証券含み益のB/S照合ゲートの単体テスト。

その他有価証券はB/Sに時価計上されるため、含み益は有価証券残高以下、
かつ総資産以下でなければならない。単位誤読で膨らんだ値（残高・総資産を
超える値）を公開せず隔離し、正当な大口保有（銀行・保険・郵政）を
落とさないことを固定する。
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


class GateSecuritiesGainTests(unittest.TestCase):
    def test_zero_gain_is_verified(self):
        result = m.gate_securities_gain(0, 1000, 500, True)
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["published_gain_oku"], 0)

    def test_gain_within_balance_is_verified(self):
        # みずほ型: 含み益2.4兆円 < 有価証券残高
        result = m.gate_securities_gain(24062, 3_900_000, 800_000, True)
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["published_gain_oku"], 24062)

    def test_gain_equal_to_balance_is_verified(self):
        result = m.gate_securities_gain(500, 1000, 500, True)
        self.assertEqual(result["status"], "verified")

    def test_gain_above_balance_but_below_assets_is_quarantined(self):
        # 日本プリメックス型: 含み益92.9万億円 >> 残高、ただし総資産以下に収まる想定
        result = m.gate_securities_gain(928963, 2_000_000, 300, True)
        self.assertEqual(result["status"], "quarantined")
        self.assertEqual(result["published_gain_oku"], 0.0)
        self.assertTrue(result["reasons"])

    def test_gain_above_total_assets_is_quarantined(self):
        # 武田型: 含み益26.4兆円 > 総資産15兆円
        result = m.gate_securities_gain(263685, 150_000, 60_000, True)
        self.assertEqual(result["status"], "quarantined")
        self.assertEqual(result["published_gain_oku"], 0.0)
        self.assertIn("総資産", result["reasons"][0])

    def test_unverified_bs_is_partial_and_published(self):
        # B/S未検証では照合できないため公開はするが状態を記録する
        result = m.gate_securities_gain(999999, None, None, False)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["published_gain_oku"], 999999)

    def test_missing_total_assets_is_partial(self):
        result = m.gate_securities_gain(100, None, 500, True)
        self.assertEqual(result["status"], "partial")

    def test_missing_balance_publishes_as_partial_below_total_assets(self):
        # 残高を特定できない会社（三菱UFJ型）では総資産以下なら照合保留で公開
        result = m.gate_securities_gain(73639, 252943, None, True)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["published_gain_oku"], 73639)

    def test_missing_balance_above_total_assets_is_quarantined(self):
        result = m.gate_securities_gain(2_000_000, 252943, None, True)
        self.assertEqual(result["status"], "quarantined")
        self.assertEqual(result["published_gain_oku"], 0.0)
        self.assertIn("総資産", result["reasons"][0])


class SecuritiesBalanceFromSummaryTests(unittest.TestCase):
    def test_sums_securities_categories_in_oku(self):
        summary = {
            "投資_投資有価証券": 500_000_000_000,  # 5,000億円
            "流動_有価証券": 100_000_000_000,  # 1,000億円
            "投資_銀行業有価証券": 0,
            "現金預金": 999_000_000_000,
        }
        self.assertAlmostEqual(m.securities_balance_from_summary(summary), 6000.0)

    def test_none_summary_returns_none(self):
        self.assertIsNone(m.securities_balance_from_summary(None))

    def test_no_securities_categories_returns_none(self):
        # 特定できない残高を0とみなすと正当な値を誤って隔離するため None
        self.assertIsNone(m.securities_balance_from_summary({"現金預金": 100}))

    def test_all_zero_securities_returns_none(self):
        summary = {"投資_投資有価証券": 0, "現金預金": 100}
        self.assertIsNone(m.securities_balance_from_summary(summary))


if __name__ == "__main__":
    unittest.main()
