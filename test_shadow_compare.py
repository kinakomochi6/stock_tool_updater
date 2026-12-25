"""shadow並行比較の集計（run_shadow_comparison）の単体テスト。

ネットワーク・認証情報は使わない。インメモリZIPに横並び様式の
その他有価証券表を入れて、shadow側の構造一致ヒットと金額換算を確認する。
"""
import io
import sys
import types
import unittest
import zipfile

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


def sample_table_html():
    # 前期・当期が横並びの標準表（百万円）。超える小計 230,933 /
    # 超えない小計 -454 / 合計 230,479。
    head = (
        '<table><tr><th rowspan="2">種類</th>'
        '<th colspan="3">前連結会計年度(2025年3月31日)</th>'
        '<th colspan="3">当連結会計年度(2026年3月31日)</th></tr><tr>'
        + "".join(
            f"<th>{k}(百万円)</th>"
            for k in ("連結貸借対照表計上額", "取得原価", "差額") * 2
        )
        + "</tr>"
    )
    rows = ""
    for title, nums in [
        ("取得原価を超えるもの小計", (313505, 82571, 230933)),
        ("取得原価を超えないもの小計", (5909, 6363, -454)),
        ("合計", (319414, 88935, 230479)),
    ]:
        cells = "".join(f"<td>{n:,}</td>" for n in (1, 2, 3) + nums)
        rows += f"<tr><td>{title}</td>{cells}</tr>"
    return head + rows + "</table>"


def sample_zip_bytes():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("XBRL/PublicDoc/sample.htm", sample_table_html())
    return buf.getvalue()


class RunShadowComparisonTest(unittest.TestCase):
    def test_aggregates_shadow_hit(self):
        sec_diag = {}
        result = m.run_shadow_comparison(
            sample_zip_bytes(), "2026-03-31", sec_diag
        )
        self.assertTrue(result["available"])
        self.assertIs(sec_diag.get("shadow"), result)
        hits = result["group"]["hits"]
        self.assertEqual(len(hits), 1)
        # 230,933百万円 = 2,309.33億円
        self.assertEqual(hits[0]["gross_oku"], 2309.33)
        self.assertEqual(hits[0]["loss_oku"], -4.54)
        self.assertEqual(hits[0]["net_oku"], 2304.79)
        self.assertEqual(hits[0]["unit"], 1000000)

    def test_period_unknown(self):
        result = m.run_shadow_comparison(sample_zip_bytes(), None, {})
        self.assertFalse(result["available"])
        self.assertEqual(result["reason"], "period_unknown")


if __name__ == "__main__":
    unittest.main()
