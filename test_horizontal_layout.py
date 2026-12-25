"""前期・当期の横並び様式（期間列グループ）への対応テスト。

横並び様式では前期列と当期列が同じ表にあるため:
- 直前テキストの前期マーカーだけで表ごと除外すると当期分まで失う
- 列を制限しないと前期の差額列を当期分として誤採用する
会社固有の分岐ではなく、期間見出し行の構造だけで判定することを確認する。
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

from bs4 import BeautifulSoup

import firebase_master_test as m


def table(html):
    return BeautifulSoup(html, "lxml").find("table")


# 横並びのその他有価証券注記（百万円）。前期の超える小計は50,000、
# 当期の超える小計は225,000。当期分だけが採用されるべき。
HORIZONTAL_AFS = """
<table>
<tr><td colspan="7">(単位：百万円)</td></tr>
<tr><td>種類</td><td colspan="3">前連結会計年度（2025年3月31日）</td><td colspan="3">当連結会計年度（2026年3月31日）</td></tr>
<tr><td></td><td>連結貸借対照表計上額</td><td>取得原価</td><td>差額</td><td>連結貸借対照表計上額</td><td>取得原価</td><td>差額</td></tr>
<tr><td colspan="7">1 連結貸借対照表計上額が取得原価を超えるもの</td></tr>
<tr><td>株式</td><td>90,000</td><td>40,000</td><td>50,000</td><td>300,000</td><td>80,000</td><td>220,000</td></tr>
<tr><td>小計</td><td>90,000</td><td>40,000</td><td>50,000</td><td>310,000</td><td>85,000</td><td>225,000</td></tr>
<tr><td colspan="7">2 連結貸借対照表計上額が取得原価を超えないもの</td></tr>
<tr><td>株式</td><td>5,000</td><td>6,000</td><td>△1,000</td><td>9,000</td><td>9,400</td><td>△400</td></tr>
<tr><td>小計</td><td>5,000</td><td>6,000</td><td>△1,000</td><td>9,000</td><td>9,400</td><td>△400</td></tr>
<tr><td>合計</td><td>95,000</td><td>46,000</td><td>49,000</td><td>319,000</td><td>94,400</td><td>224,600</td></tr>
</table>
"""

# 横並びだが有価証券の注記ではない表（評価差額金の内訳）。取得原価の列が
# ないため、構造署名ゲートで却下されるべき。
HORIZONTAL_OCI = """
<table>
<tr><td colspan="3">(単位：百万円)</td></tr>
<tr><td></td><td>前連結会計年度（自2024年4月1日至2025年3月31日）</td><td>当連結会計年度（自2025年4月1日至2026年3月31日）</td></tr>
<tr><td>その他有価証券評価差額金当期発生額</td><td>11,171</td><td>77,479</td></tr>
<tr><td>組替調整額</td><td>△13,037</td><td>△36,469</td></tr>
<tr><td>税効果調整前</td><td>△1,865</td><td>41,009</td></tr>
</table>
"""


class TestHorizontalLayout(unittest.TestCase):
    def test_extracts_current_period_only(self):
        diag = {}
        gain = m.analyze_securities_table(
            table(HORIZONTAL_AFS), "その他有価証券", diag
        )
        # 当期の超える小計 225,000百万円（前期の50,000ではない）
        self.assertEqual(gain, 225_000 * 1_000_000)
        self.assertTrue(diag["period_restricted"])
        self.assertEqual(diag["subtotal_value"], 225_000)

    def test_oci_table_rejected_by_signature(self):
        gain = m.analyze_securities_table(
            table(HORIZONTAL_OCI), "その他の包括利益", {}
        )
        self.assertEqual(gain, 0)

    def test_skip_decision_allows_horizontal_table(self):
        tbl_text = m.normalize_str(table(HORIZONTAL_AFS).get_text())
        self.assertIsNone(
            m.sec_skip_decision("前連結会計年度（2025年3月31日）", tbl_text)
        )

    def test_skip_decision_still_excludes_stacked_prior(self):
        self.assertEqual(
            m.sec_skip_decision(
                "前連結会計年度（2025年3月31日）",
                "株式 取得原価 差額 50,000",
            ),
            "prior_period_context",
        )

    def test_skip_decision_stacked_prior_with_current_caption(self):
        # 期間ごとに表が分かれている様式では、前期分の表にも表内
        # 見出しとして「当連結会計年度（前期の日付）」と書かれる。
        # 当期マーカーだけでは横並びと判別できないことの回帰テスト
        # （実測: 三菱倉庫で前期分1,011.64億円を誤採用した）。
        tbl_text = (
            "区分当連結会計年度(2025年3月31日)"
            "連結貸借対照表計上額(百万円)取得原価(百万円)差額(百万円)"
            "株式115,59914,435101,164小計115,59914,435101,164"
        )
        self.assertEqual(
            m.sec_skip_decision("前連結会計年度", tbl_text),
            "prior_period_context",
        )

    def test_skip_decision_equity_and_clean(self):
        self.assertEqual(
            m.sec_skip_decision("株主資本等変動計算書", "株式"), "equity_context"
        )
        self.assertIsNone(m.sec_skip_decision("有価証券関係", "株式"))


if __name__ == "__main__":
    unittest.main()
