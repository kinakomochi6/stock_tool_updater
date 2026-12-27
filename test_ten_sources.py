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
