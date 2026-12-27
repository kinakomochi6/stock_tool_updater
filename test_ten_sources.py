import pytest

import ten_year as t
from test_ten_year import package, reports


@pytest.mark.parametrize("basis,taxonomy,name", [
    ("Japan GAAP", "jpcrp", "OperatingRevenue1SummaryOfBusinessResults"),
    ("Japan GAAP", "jpcrp", "OperatingRevenue2SummaryOfBusinessResults"),
    ("Japan GAAP", "jpcrp", "GrossOperatingRevenueSummaryOfBusinessResults"),
    ("Japan GAAP", "jpcrp", "RevenueKeyFinancialData"),
    ("Japan GAAP", "jppfs", "NetSales"),
    ("IFRS", "jpigp", "RevenueIFRS"),
])
def test_sales_sources(basis, taxonomy, name):
    tags = [(taxonomy, name, "JPY", [100]*3)]
    rows = t.annual_series(reports(3), lambda d: package(d, tags if d == "2025" else [], basis))
    assert rows[1]["facts"]["sales"]["tag"] == name
    assert ("sales" in rows[2]["facts"]) == (taxonomy == "jpcrp")


def test_sales_conflict():
    tags = [("jpcrp", "NetSalesSummaryOfBusinessResults", "JPY", [10, 10]),
            ("jppfs", "NetSales", "JPY", [11, 10])]
    first, second = t.annual_series(reports(2), lambda d: package(d, tags))
    assert "sales" in first["issues"]
    assert "sales" not in t.effective_values(first)
    assert second["facts"]["sales"]["source"] == "summary"


ASR = "jpcrp/030000/asr/001/E12345-000"


def series(n, tags):
    docs = [dict(r, edinetCode="E12345") for r in reports(n)]
    return t.annual_series(docs, lambda d: package(d, tags(d), "IFRS"))


def test_extension_filters_and_prior_year():
    tags = [(ASR, "OperatingProfitIFRSKeyFinancialData", "JPY", [12]*5),
            (ASR, "RevenuesIFRSSummaryOfBusinessResults", "JPY", [40]*5),
            (ASR, "OperatingIncomeKeyFinancialData", "pure", [90]*5),
            (ASR.replace("12345", "54321"), "RevenueIFRSKeyFinancialData", "JPY", [90]*5)]
    for stem in ("CostOfRevenue", "IntersegmentRevenue", "CoreOperatingIncome", "BusinessProfit"):
        tags.append((ASR, stem+"IFRSKeyFinancialData", "JPY", [90]*5))
    row = series(5, lambda d: tags if d == "2025" else [])[-1]
    assert t.effective_values(row) == {"sales": 40, "operating": 12}
    assert row["facts"]["operating"]["source"] == "extension"


def test_extension_conflicts_and_priority():
    ext = (ASR, "OperatingProfitLossIFRSSummaryOfBusinessResults", "JPY", [10]*5)
    pl = ("jpigp", "OperatingProfitLossIFRS", "JPY", [10, 11])
    rows = series(4, lambda d: [pl, ext] if d == "2025" else [pl])
    assert rows[0]["facts"]["operating"]["source"] == "pl"
    assert rows[2]["facts"]["operating"]["source"] == "pl"
    assert rows[1]["issues"]["operating"] == "invalid or conflicting facts"
    assert rows[3]["issues"]["operating"] == "conflicting reports"
    assert t.operations(rows)["10年最低営業利益_億_年数"] == 2


@pytest.mark.parametrize("dps,expected", [(0, 0), (10, 10), ("10.01", None), (-1, None)])
def test_dividend_yield_guard_preserves_filing(dps, expected):
    row = t.periods(reports(1))[0][0]
    row["facts"] = {"dps": {"value": dps}, "payout": {"value": "2.1"}}
    values = t.display_values(row, {"splits": [], "unadjusted": {row["end"]: 100}})
    assert values.get("配当利回り_pct") == expected
    assert values["配当性向_開示値_pct"] == 210
    assert "配当性向_pct" not in values
    assert values["DPS"] == float(dps)


@pytest.mark.parametrize("eps,dps,expected", [
    (80, 20, 25), (0, 20, None), (-1, 20, None), (80, 0, None),
    (80, -1, None), (10, 20, 200), (10, "20.001", None),
])
def test_consolidated_payout(eps, dps, expected):
    row = t.periods(reports(1))[0][0]
    row.update(scope="group", facts={"eps": {"value": eps}, "dps": {"value": dps}})
    assert t.display_values(row, {"splits": []}).get("配当性向_pct") == expected
    assert t.consolidated_payout(row, {"splits": None}) is None
    assert t.consolidated_payout(dict(row, scope="solo"), {"splits": []}) is None


def test_payout_split_basis():
    row = t.periods(reports(1))[0][0]
    row.update(scope="group", facts={"eps": {"value": 40}, "dps": {"value": 20}},
               eps_sources=[dict(value=40, end="2026-12-31", filed="2027-03-01")])
    def market(day):
        return dict(splits=[day], split_ratios={day: 2})
    assert t.consolidated_payout(row, market("2025-06-01")) is None
    assert t.consolidated_payout(row, market("2026-06-01")) == 25
    row["eps_sources"].append(dict(value=80, end=row["end"], filed="2026-03-01"))
    row["issues"]["eps"] = "conflicting reports"
    assert t.consolidated_payout(row, market("2026-06-01")) == 25
    assert t.consolidated_payout(row, market("2026-02-01")) is None
