"""有価証券含み益の異常値ガードの単体テスト。

firebase_master_test は import 時に firebase_admin / yfinance を要求するため、
テストではスタブを差し込んでから読み込む（ネットワーク・認証情報は使わない）。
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


NORMAL = """
<table>
<tr><td colspan="4">（単位：百万円）</td></tr>
<tr><td>区分</td><td>取得原価</td><td>貸借対照表計上額</td><td>差額</td></tr>
<tr><td>取得原価を超えるもの</td><td>80,000</td><td>100,000</td><td>20,000</td></tr>
<tr><td>取得原価を超えないもの</td><td>50,000</td><td>45,000</td><td>△5,000</td></tr>
</table>
"""

# 差額セルに日付・株数などが連結した異常ケース（旧実装は巨大数値化し得た）
CONCATENATED = """
<table>
<tr><td colspan="4">（単位：百万円）</td></tr>
<tr><td>区分</td><td>取得原価</td><td>貸借対照表計上額</td><td>差額</td></tr>
<tr><td>取得原価を超えるもの</td><td>80,000</td><td>100,000</td><td>2024年3月31日現在1,570,000株</td></tr>
</table>
"""

# 桁数が異常な差額（多摩川HD型の 10^30 億円級）
HUGE = """
<table>
<tr><td colspan="4">（単位：百万円）</td></tr>
<tr><td>区分</td><td>取得原価</td><td>貸借対照表計上額</td><td>差額</td></tr>
<tr><td>取得原価を超えるもの</td><td>80,000</td><td>100,000</td><td>157,000,000,000,000,000,000,000,000,000</td></tr>
</table>
"""


class ParseSecuritiesNumberTest(unittest.TestCase):
    def test_normal_values(self):
        self.assertEqual(m.parse_securities_number("1,234"), 1234)
        self.assertEqual(m.parse_securities_number("△5,000"), -5000)
        self.assertEqual(m.parse_securities_number("(1,234)"), -1234)
        self.assertEqual(m.parse_securities_number("20,000※1"), 20000)

    def test_rejects_concatenated_and_huge(self):
        self.assertIsNone(m.parse_securities_number("2024年3月31日"))
        self.assertIsNone(m.parse_securities_number("1,570,000株"))
        self.assertIsNone(
            m.parse_securities_number("1570000000000000000000000000000")
        )
        self.assertIsNone(m.parse_securities_number("－"))
        self.assertIsNone(m.parse_securities_number(None))


class AnalyzeSecuritiesTableTest(unittest.TestCase):
    def test_normal_table(self):
        # 20,000百万円 = 200億円
        self.assertEqual(
            m.analyze_securities_table(table(NORMAL), "有価証券"), 20_000_000_000
        )

    def test_concatenated_cell_is_rejected(self):
        self.assertEqual(
            m.analyze_securities_table(table(CONCATENATED), "有価証券"), 0
        )

    def test_huge_gain_is_rejected(self):
        self.assertEqual(m.analyze_securities_table(table(HUGE), "有価証券"), 0)


if __name__ == "__main__":
    unittest.main()
