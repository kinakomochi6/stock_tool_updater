"""不動産ロールフォワード照合（PR3）のテスト。

期首 + 増減 = 期末 の検算と、期末残高と採用簿価の一致を確認する。
単位が明記されていない表は推定で補わない。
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

ROLLFORWARD_HTML = """
<table>
<tr><th></th><th>賃貸等不動産（百万円）</th></tr>
<tr><td>期首残高</td><td>50,000</td></tr>
<tr><td>期中増減額</td><td>△1,500</td></tr>
<tr><td>期末残高</td><td>48,500</td></tr>
<tr><td>期末時価</td><td>120,000</td></tr>
</table>
"""


def soup_of(html):
    return BeautifulSoup(html, "lxml").find("table")


COLUMN_LAYOUT_HTML = """
<table>
  <tr><th></th><th colspan="3">連結貸借対照表計上額</th>
    <th>連結決算日における時価</th></tr>
  <tr><th></th><th>期首残高</th><th>増減額</th><th>期末残高</th><th>時価</th></tr>
  <tr><th>賃貸等不動産</th><td>115,304</td><td>964</td><td>116,268</td><td>234,116</td></tr>
</table>
"""


class TestCaptureRollforward(unittest.TestCase):
    def test_captures_row_label_layout(self):
        tbl = soup_of(ROLLFORWARD_HTML)
        text = m.normalize_str(tbl.get_text())
        rfs = m.capture_re_rollforwards(tbl, text, "賃貸等不動産関係")
        self.assertEqual(len(rfs), 1)
        rf = rfs[0]
        self.assertEqual(rf["opening"], 50000)
        self.assertEqual(rf["change"], -1500)
        self.assertEqual(rf["closing"], 48500)
        self.assertEqual(rf["multiplier"], 1000000)

    def test_captures_column_header_layout(self):
        tbl = soup_of(COLUMN_LAYOUT_HTML)
        text = m.normalize_str(tbl.get_text())
        rfs = m.capture_re_rollforwards(
            tbl, text, "当連結会計年度（単位：百万円）賃貸等不動産"
        )
        self.assertEqual(len(rfs), 1)
        rf = rfs[0]
        self.assertEqual(rf["opening"], 115304)
        self.assertEqual(rf["change"], 964)
        self.assertEqual(rf["closing"], 116268)

    def test_captures_malei_zandaka_period_rows_layout(self):
        # 三井不動産の実様式: 期末ではなく「連結会計年度末残高」が
        # 列見出しで、期間が2行（前期・当期）並ぶ。当期行を取ること。
        html = """
        <table>
          <tr><th>（単位：百万円）</th><th colspan="3">連結貸借対照表計上額</th>
            <th>連結会計年度末の時価</th></tr>
          <tr><th></th><th>連結会計年度期首残高</th><th>連結会計年度増減額</th>
            <th>連結会計年度末残高</th><th></th></tr>
          <tr><th></th><td>3,592,735</td><td>214,520</td>
            <td>3,807,255</td><td>7,492,787</td></tr>
          <tr><th></th><td>3,807,255</td><td>△77,714</td>
            <td>3,729,540</td><td>7,714,645</td></tr>
        </table>
        """
        tbl = soup_of(html)
        text = m.normalize_str(tbl.get_text())
        rfs = m.capture_re_rollforwards(tbl, text, "賃貸等不動産関係")
        self.assertEqual(len(rfs), 1)
        self.assertEqual(rfs[0]["opening"], 3807255)
        self.assertEqual(rfs[0]["change"], -77714)
        self.assertEqual(rfs[0]["closing"], 3729540)

    def test_captures_period_columns_layout(self):
        # 項目が行ラベル・期間が列（前期/当期の横並び）の様式では
        # 当期列だけを取ること
        html = """
        <table>
          <tr><th>（百万円）</th><th>前連結会計年度</th><th>当連結会計年度</th></tr>
          <tr><td>期首残高</td><td>48,000</td><td>50,000</td></tr>
          <tr><td>期中増減額</td><td>2,000</td><td>△1,500</td></tr>
          <tr><td>期末残高</td><td>50,000</td><td>48,500</td></tr>
        </table>
        """
        tbl = soup_of(html)
        text = m.normalize_str(tbl.get_text())
        rfs = m.capture_re_rollforwards(tbl, text, "賃貸等不動産関係")
        self.assertEqual(len(rfs), 1)
        self.assertEqual(rfs[0]["opening"], 50000)
        self.assertEqual(rfs[0]["change"], -1500)
        self.assertEqual(rfs[0]["closing"], 48500)

    def test_captures_two_category_blocks_summed(self):
        # 三菱地所の実様式: 見出し行に期間列、カテゴリが2ブロック
        # 連結されている表では、当期列の合計ロールフォワードを作る
        html = """
        <table>
          <tr><th>(単位:百万円)</th></tr>
          <tr><th></th><th>前連結会計年度(自2024年4月1日至2025年3月31日)</th>
            <th>当連結会計年度(自2025年4月1日至2026年3月31日)</th></tr>
          <tr><td>賃貸等不動産</td><td></td><td></td></tr>
          <tr><td>期首残高</td><td>3,960,946</td><td>4,258,795</td></tr>
          <tr><td>期中増減額</td><td>297,849</td><td>225,219</td></tr>
          <tr><td>期末残高</td><td>4,258,795</td><td>4,484,015</td></tr>
          <tr><td>期末時価</td><td>8,873,849</td><td>9,494,335</td></tr>
          <tr><td>賃貸等不動産として使用される部分を含む不動産</td><td></td><td></td></tr>
          <tr><td>期首残高</td><td>480,000</td><td>500,000</td></tr>
          <tr><td>期中増減額</td><td>20,000</td><td>24,904</td></tr>
          <tr><td>期末残高</td><td>500,000</td><td>524,904</td></tr>
          <tr><td>期末時価</td><td>1,100,000</td><td>1,200,000</td></tr>
        </table>
        """
        tbl = soup_of(html)
        text = m.normalize_str(tbl.get_text())
        rfs = m.capture_re_rollforwards(tbl, text, "賃貸等不動産関係")
        self.assertEqual(len(rfs), 1)
        rf = rfs[0]
        self.assertEqual(rf["blocks"], 2)
        self.assertEqual(rf["opening"], 4258795 + 500000)
        self.assertEqual(rf["change"], 225219 + 24904)
        self.assertEqual(rf["closing"], 4484015 + 524904)

    def test_captures_two_label_columns_layout(self):
        # 三菱地所の実格子: ラベル列が2列（カテゴリ+項目）で、
        # 期間見出し行と値列の位置がずれる様式
        html = """
        <table>
          <tr><th></th><th></th><th></th><th>(単位:百万円)</th></tr>
          <tr><th></th><th>前連結会計年度(自2024年4月1日至2025年3月31日)</th>
            <th>当連結会計年度(自2025年4月1日至2026年3月31日)</th></tr>
          <tr><td>賃貸等不動産</td><td></td><td></td></tr>
          <tr><td>連結貸借対照表計上額</td><td></td><td></td></tr>
          <tr><td></td><td>期首残高</td><td>3,960,946</td><td>4,258,795</td></tr>
          <tr><td></td><td>期中増減額</td><td>297,849</td><td>225,219</td></tr>
          <tr><td></td><td>期末残高</td><td>4,258,795</td><td>4,484,015</td></tr>
          <tr><td>期末時価</td><td>8,873,849</td><td>9,494,335</td></tr>
          <tr><td>賃貸等不動産として使用される部分を含む不動産</td><td></td><td></td></tr>
          <tr><td>連結貸借対照表計上額</td><td></td><td></td></tr>
          <tr><td></td><td>期首残高</td><td>532,279</td><td>529,120</td></tr>
          <tr><td></td><td>期中増減額</td><td>△3,158</td><td>△4,215</td></tr>
          <tr><td></td><td>期末残高</td><td>529,120</td><td>524,904</td></tr>
          <tr><td>期末時価</td><td>959,688</td><td>1,072,024</td></tr>
        </table>
        """
        tbl = soup_of(html)
        text = m.normalize_str(tbl.get_text())
        rfs = m.capture_re_rollforwards(tbl, text, "賃貸等不動産関係")
        self.assertEqual(len(rfs), 1)
        rf = rfs[0]
        self.assertEqual(rf["blocks"], 2)
        self.assertEqual(rf["opening"], 4258795 + 529120)
        self.assertEqual(rf["change"], 225219 - 4215)
        self.assertEqual(rf["closing"], 4484015 + 524904)

    def test_captures_shifted_value_columns(self):
        # 鹿島・住友不動産・東京建物の実格子: 行ごとに値列の位置が
        # ずれ、カテゴリと項目が同じ行に詰まっている様式
        html = """
        <table>
          <tr><th></th><th></th><th>(単位:百万円)</th></tr>
          <tr><th></th><th>前連結会計年度(自2024年4月1日至2025年3月31日)</th>
            <th>当連結会計年度(自2025年4月1日至2026年3月31日)</th></tr>
          <tr><td>賃貸等不動産</td><td>連結貸借対照表計上額</td><td>期首残高</td><td>4,099,184</td><td>4,152,188</td></tr>
          <tr><td>期中増減額</td><td>53,004</td><td>32,921</td></tr>
          <tr><td>期末残高</td><td>4,152,188</td><td>4,185,109</td></tr>
          <tr><td>期末時価</td><td>7,953,589</td><td>8,223,265</td></tr>
        </table>
        """
        tbl = soup_of(html)
        text = m.normalize_str(tbl.get_text())
        rfs = m.capture_re_rollforwards(tbl, text, "賃貸等不動産関係")
        self.assertEqual(len(rfs), 1)
        self.assertEqual(rfs[0]["opening"], 4152188)
        self.assertEqual(rfs[0]["change"], 32921)
        self.assertEqual(rfs[0]["closing"], 4185109)

    def test_unit_required(self):
        html = ROLLFORWARD_HTML.replace("（百万円）", "")
        tbl = soup_of(html)
        text = m.normalize_str(tbl.get_text())
        self.assertEqual(m.capture_re_rollforwards(tbl, text, "賃貸等不動産"), [])

    def test_missing_change_returns_empty(self):
        html = ROLLFORWARD_HTML.replace(
            "<tr><td>期中増減額</td><td>△1,500</td></tr>", ""
        )
        tbl = soup_of(html)
        text = m.normalize_str(tbl.get_text())
        self.assertEqual(m.capture_re_rollforwards(tbl, text, "賃貸等不動産"), [])


class TestEvaluateRollforward(unittest.TestCase):
    def rf(self, heading, opening, change, closing):
        return {
            "opening": opening, "change": change, "closing": closing,
            "multiplier": 1000000, "period_heading": heading,
            "file": "f.htm", "table_index": 1,
        }

    def test_arithmetic_and_book_match(self):
        rfs = [self.rf("当連結会計年度（2026年3月31日）", 50000, -1500, 48500)]
        out = m.evaluate_re_rollforward(rfs, "2026-03-31", 48500 * 1000000)
        self.assertTrue(out["current_arithmetic_ok"])
        self.assertTrue(out["closing_matches_book"])

    def test_book_mismatch_detected(self):
        rfs = [self.rf("当連結会計年度（2026年3月31日）", 50000, -1500, 48500)]
        out = m.evaluate_re_rollforward(rfs, "2026-03-31", 60000 * 1000000)
        self.assertTrue(out["current_arithmetic_ok"])
        self.assertFalse(out["closing_matches_book"])

    def test_arithmetic_break_detected(self):
        rfs = [self.rf("当連結会計年度（2026年3月31日）", 50000, -1500, 40000)]
        out = m.evaluate_re_rollforward(rfs, "2026-03-31", 40000 * 1000000)
        self.assertFalse(out["current_arithmetic_ok"])

    def test_prior_link(self):
        rfs = [
            self.rf("当連結会計年度（2025年3月31日）", 48000, 2000, 50000),
            self.rf("当連結会計年度（2026年3月31日）", 50000, -1500, 48500),
        ]
        out = m.evaluate_re_rollforward(rfs, "2026-03-31", 48500 * 1000000)
        self.assertTrue(out["opening_matches_prior_closing"])


if __name__ == "__main__":
    unittest.main()
