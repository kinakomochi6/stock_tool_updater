from io import BytesIO
from zipfile import ZipFile
from unittest.mock import MagicMock
import pytest
import ten_year as t


def reports(n=10):
    return [dict(edinetCode="E", docID=str(y), periodStart=f"{y}-01-01",
                 periodEnd=f"{y}-12-31") for y in range(2025, 2025-n, -1)]


def package(doc, tags=(), basis="Japan GAAP"):
    xml = f'<xbrl xmlns:d="x/jpdei/x"><d:AccountingStandardsDEI>{basis}</d:AccountingStandardsDEI><d:WhetherConsolidatedFinancialStatementsArePreparedDEI>true</d:WhetherConsolidatedFinancialStatementsArePreparedDEI>'
    for i in range(5):
        y = int(doc)-i
        ctx = f"Prior{i}YearDuration" if i else "CurrentYearDuration"
        xml += f'<context id="{ctx}"><period><startDate>{y}-01-01</startDate><endDate>{y}-12-31</endDate></period></context>'
        for taxonomy, tag, unit, values in tags:
            if i < len(values):
                xml += f'<p:{tag} xmlns:p="x/{taxonomy}/x" contextRef="{ctx}" unitRef="{unit}">{values[i]}</p:{tag}>'
    data = BytesIO()
    with ZipFile(data, "w") as z:
        z.writestr("XBRL/PublicDoc/a.xbrl", xml+"</xbrl>")
    return data.getvalue()


def test_chain_and_versions():
    fetch = MagicMock(side_effect=package)
    rows = t.collect(reports()[::-1], fetch, lambda *_: {})
    assert [c.args[0] for c in fetch.call_args_list] == ["2025", "2020"]
    batch = MagicMock()
    t.stage_periods(batch, MagicMock(), rows)
    assert batch.set.call_count == 20
    assert len(t.periods(reports()[:2]+reports()[3:])[0]) == 2
    with pytest.raises(ValueError):
        t.periods(reports()+[dict(reports()[0], docID="other")])


@pytest.mark.parametrize("basis,label", [("Japan GAAP", "経常利益"), ("IFRS", "税引前利益(IFRS)")])
def test_earnings(basis, label):
    tags = [(*v[:3], values) for v, values in zip(t.summary(basis, "group").values(),
            [[0, -1], [-200000000], ["1.25", 0]])]
    rows = t.collect(reports(3), lambda d: package(d, tags, basis), t.summary)
    out = t.earnings(rows)
    assert out["10年赤字率_pct"] == 50 and out["10年赤字率_pct_年数"] == 2
    assert out["10年最低経常利益_億"] == -2 and out["10年最低経常利益_基準"] == label
    assert rows[0]["facts"]["eps"]["value"] == "1.25"
    from history_v5 import partition
    assert partition(out)["ten_year"] == out


def test_comparatives():
    def fetch(doc):
        return package(doc, [
            ("jppfs", "OperatingRevenue", "JPY", [100, 200]),
            ("jppfs", "PurchaseOfTreasuryStockFinCF", "JPY",
             [0 if doc == "2020" else -100000000, -100000000]),
            ("jppfs", "CashDividendsPaidFinCF", "JPY", [-300000000])])
    download = MagicMock(side_effect=fetch)
    rows = t.annual_series(reports(), download)
    assert download.call_count == 6
    assert rows[5]["issues"]["buy"] == "conflicting reports"
    out = t.operations(rows)
    assert out["10年最低営業利益_億"] is None
    assert out["10年平均自社株買い_億_年数"] == 9
    assert out["10年平均総還元額_億_年数"] == 5
    assert out["10年平均総還元額_億"] == 4
    assert out["10年自社株買い比率_pct"] == 25


def test_prices():
    rows = t.periods(reports(2))[0]
    for row, eps in zip(rows, [2, -1]):
        row["facts"] = dict(eps=dict(value=eps), buy=dict(value=-10), dividend=dict(value=-20))
    market = dict(close={"2024-12-01": 10, "2025-01-01": 30}, shares=10, splits=[])
    out = t.market_metrics(rows, market)
    assert out["10年平均PER_赤字除"] == 15
    assert out["10年平均PER_赤字除_年数"] == 1
    assert out["10年自社株買い利回り_pct"] == 5
    assert out["10年平均還元利回り_pct"] == 15
    out = t.market_metrics(rows, dict(market, shares=0, splits=["2025-01-02"]))
    assert out["10年平均PER_赤字除"] is None
    assert out["10年平均還元利回り_pct"] is None
