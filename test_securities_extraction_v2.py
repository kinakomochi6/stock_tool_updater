"""有価証券抽出の文脈ゲートと小計処理の単体テスト。

実測で確認された誤検出パターンを、会社固有の分岐ではなく一般的な表の
構造として再現する:
- 有形固定資産・無形資産の増減表（スケジュール表）の誤検出
- 金銭の信託の表の誤採用
- 売却した有価証券の表の誤採用
- 内訳行（うち〜）と小計行の二重計上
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


# 有形固定資産の増減表（千円）。行によっては A-B=C が偶然成り立ち、
# 旧実装では有価証券含み益として誤検出された。
PPE_SCHEDULE = """
<table>
<tr><td></td><td>建物</td><td>工具器具備品</td><td>合計</td></tr>
<tr><td>2024年1月1日</td><td>16,327</td><td>257,769</td><td>432,174</td></tr>
<tr><td>取得</td><td>-</td><td>1,190</td><td>66,455</td></tr>
<tr><td>売却又は処分</td><td>△12,739</td><td>△23,788</td><td>△271,821</td></tr>
<tr><td>2024年12月31日</td><td>5,470</td><td>53,433</td><td>262,449</td></tr>
</table>
"""
PPE_PREV = "9.有形固定資産 (1)増減表 有形固定資産の取得原価、減価償却累計額及び減損損失累計額の増減は以下のとおりです。（単位：千円）"

# 無形資産の増減表（百万円）。（取得原価）（償却累計額）ブロックを持つ。
INTANGIBLE_SCHEDULE = """
<table>
<tr><td colspan="5">（単位：百万円）</td></tr>
<tr><td></td><td>商標権</td><td>ソフトウェア</td><td>その他</td><td>合計</td></tr>
<tr><td>（取得原価）4月1日現在</td><td>18</td><td>21,532</td><td>178,763</td><td>230,680</td></tr>
<tr><td>取得</td><td>-</td><td>1,288</td><td>1,806</td><td>4,540</td></tr>
<tr><td>3月31日現在</td><td>204</td><td>24,683</td><td>203,290</td><td>262,620</td></tr>
<tr><td>（償却累計額及び減損損失累計額）4月1日現在</td><td>△182</td><td>△18,141</td><td>△141,744</td><td>△182,614</td></tr>
</table>
"""
INTANGIBLE_PREV = "無形資産の内訳は以下のとおりです。"

# その他の金銭の信託の表。A-B=C が成り立つが有価証券の注記ではない。
MONEY_TRUST = """
<table>
<tr><td>種類</td><td>連結貸借対照表計上額</td><td>取得原価</td><td>差額</td></tr>
<tr><td>その他の金銭の信託</td><td>10,190,074</td><td>6,391,335</td><td>3,798,738</td></tr>
</table>
"""
MONEY_TRUST_PREV = "金銭の信託関係 当連結会計年度（単位：百万円）"

# 売却したその他有価証券の表（売却額・売却益・売却損）。
SOLD = """
<table>
<tr><td>種類</td><td>売却額</td><td>売却益の合計額</td><td>売却損の合計額</td></tr>
<tr><td>株式</td><td>50,000</td><td>12,000</td><td>300</td></tr>
<tr><td>債券</td><td>30,000</td><td>2,000</td><td>100</td></tr>
</table>
"""
SOLD_PREV = "売却したその他有価証券 当連結会計年度（単位：百万円）"

# 標準的なその他有価証券の表（千円）。小計行つき。
# 超える小計の差額 2,783,692 が正本で、内訳行との二重計上をしない。
AFS_WITH_SUBTOTAL = """
<table>
<tr><td colspan="4">（単位：千円）</td></tr>
<tr><td>種類</td><td>貸借対照表計上額</td><td>取得原価</td><td>差額</td></tr>
<tr><td>貸借対照表計上額が取得原価を超えるもの</td><td></td><td></td><td></td></tr>
<tr><td>株式</td><td>3,000,000</td><td>867,947</td><td>2,132,053</td></tr>
<tr><td>債券</td><td>976,495</td><td>324,856</td><td>651,639</td></tr>
<tr><td>小計</td><td>3,976,495</td><td>1,192,803</td><td>2,783,692</td></tr>
<tr><td>貸借対照表計上額が取得原価を超えないもの</td><td></td><td></td><td></td></tr>
<tr><td>株式</td><td>200,000</td><td>211,462</td><td>△11,462</td></tr>
<tr><td>小計</td><td>206,554</td><td>241,524</td><td>△34,969</td></tr>
<tr><td>合計</td><td>4,183,050</td><td>1,434,327</td><td>2,748,722</td></tr>
</table>
"""
AFS_PREV = "有価証券関係 その他有価証券 当連結会計年度"

# 小計行のない表。内訳行（うち〜）は上位区分に含まれるため合算しない。
AFS_BREAKDOWN = """
<table>
<tr><td colspan="4">（単位：百万円）</td></tr>
<tr><td>種類</td><td>連結貸借対照表計上額</td><td>取得原価</td><td>差額</td></tr>
<tr><td>連結貸借対照表計上額が取得原価を超えるもの</td><td></td><td></td><td></td></tr>
<tr><td>株式</td><td>766,043</td><td>411,665</td><td>354,378</td></tr>
<tr><td>その他</td><td>72,119,183</td><td>66,444,986</td><td>5,674,197</td></tr>
<tr><td>うち外国債券</td><td>18,552,127</td><td>14,879,585</td><td>3,672,542</td></tr>
<tr><td>うち投資信託</td><td>53,566,046</td><td>51,564,399</td><td>2,001,646</td></tr>
</table>
"""

# 小計も内訳行もない、内訳行のみの表（従来どおり合算される）。
AFS_DETAILS_ONLY = """
<table>
<tr><td colspan="4">（単位：百万円）</td></tr>
<tr><td>区分</td><td>取得原価</td><td>貸借対照表計上額</td><td>差額</td></tr>
<tr><td>取得原価を超えるもの 株式</td><td>40,000</td><td>55,000</td><td>15,000</td></tr>
<tr><td>取得原価を超えるもの 債券</td><td>30,000</td><td>35,000</td><td>5,000</td></tr>
</table>
"""


class ContextGateTest(unittest.TestCase):
    def test_ppe_schedule_rejected(self):
        diag = {}
        got = m.analyze_securities_table(table(PPE_SCHEDULE), PPE_PREV, diag)
        self.assertEqual(got, 0)
        self.assertEqual(diag.get("reject_reason"), "asset_schedule")

    def test_intangible_schedule_rejected(self):
        diag = {}
        got = m.analyze_securities_table(
            table(INTANGIBLE_SCHEDULE), INTANGIBLE_PREV, diag
        )
        self.assertEqual(got, 0)
        self.assertEqual(diag.get("reject_reason"), "asset_schedule")

    def test_money_trust_rejected(self):
        diag = {}
        got = m.analyze_securities_table(table(MONEY_TRUST), MONEY_TRUST_PREV, diag)
        self.assertEqual(got, 0)
        self.assertEqual(diag.get("reject_reason"), "money_trust")

    def test_afs_accepted_by_table_signature(self):
        # 見出しが表から離れていて直前テキストにも表内にも「有価証券」が
        # ない場合でも、取得原価・計上額・超える/超えない区分という
        # 表自体の署名で採用される（実測で必要性を確認したパターン）。
        got = m.analyze_securities_table(
            table(AFS_WITH_SUBTOTAL), "当連結会計年度（2026年3月31日）"
        )
        self.assertEqual(got, 2_783_692 * 1000)

    def test_fair_value_table_rejected(self):
        # 金融商品の時価表: その他有価証券の行はあるが取得原価の列がない。
        fv = """
        <table>
        <tr><td colspan="4">（単位：百万円）</td></tr>
        <tr><td></td><td>連結貸借対照表計上額</td><td>時価</td><td>差額</td></tr>
        <tr><td>有価証券 満期保有目的の債券</td><td>83,161</td><td>74,287</td><td>△8,873</td></tr>
        <tr><td>関係会社株式</td><td>603,087</td><td>912,931</td><td>309,843</td></tr>
        <tr><td>その他有価証券</td><td>100,050</td><td>100,050</td><td>―</td></tr>
        </table>
        """
        diag = {}
        got = m.analyze_securities_table(table(fv), "金融商品の時価等に関する事項", diag)
        self.assertEqual(got, 0)
        self.assertEqual(diag.get("reject_reason"), "no_securities_context")

    def test_sold_securities_rejected(self):
        diag = {}
        got = m.analyze_securities_table(table(SOLD), SOLD_PREV, diag)
        self.assertEqual(got, 0)
        self.assertEqual(diag.get("reject_reason"), "sold_securities")


class SubtotalTest(unittest.TestCase):
    def test_subtotal_is_authoritative(self):
        # 2,783,692千円 = 27.83692億円。内訳 (2,132,053+651,639) と
        # 小計が一致する形で、二重計上されれば約2倍になる。
        got = m.analyze_securities_table(table(AFS_WITH_SUBTOTAL), AFS_PREV)
        self.assertEqual(got, 2_783_692 * 1000)

    def test_breakdown_rows_not_summed(self):
        # 小計なし: 株式 354,378 + その他 5,674,197 のみ。
        # うち〜行 (3,672,542 / 2,001,646) を足すと二重計上になる。
        got = m.analyze_securities_table(table(AFS_BREAKDOWN), AFS_PREV)
        self.assertEqual(got, (354_378 + 5_674_197) * 1_000_000)

    def test_details_only_still_sums(self):
        got = m.analyze_securities_table(table(AFS_DETAILS_ONLY), "その他有価証券")
        self.assertEqual(got, (15_000 + 5_000) * 1_000_000)


if __name__ == "__main__":
    unittest.main()
