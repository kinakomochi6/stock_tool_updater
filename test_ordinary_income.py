import io
import zipfile

import pytest

import firebase_master_test as app


def report(values, standard="Japan GAAP", consolidated="true", standalone=-90, pretax=()):
    def fact(context, value):
        return (f'<p:OrdinaryIncomeLossSummaryOfBusinessResults contextRef="{context}" '
                f'unitRef="JPY">{value * 100000000}</p:OrdinaryIncomeLossSummaryOfBusinessResults>')

    facts = fact("CurrentYearDuration_NonConsolidatedMember", standalone)
    for i, value in enumerate(values):
        if value is not None:
            facts += fact(f"Prior{i}YearDuration" if i else "CurrentYearDuration", value)
    for i, value in enumerate(pretax):
        context = f"Prior{i}YearDuration" if i else "CurrentYearDuration"
        facts += (f'<p:ProfitLossBeforeTaxIFRSSummaryOfBusinessResults contextRef="{context}" '
                  f'unitRef="JPY">{value * 100000000}</p:ProfitLossBeforeTaxIFRSSummaryOfBusinessResults>')
    xml = f"""<xbrl xmlns:p="http://disclosure.edinet-fsa.go.jp/taxonomy/jpcrp/2025/jpcrp_cor"
                   xmlns:d="http://disclosure.edinet-fsa.go.jp/taxonomy/jpdei/2025/jpdei_cor">
        <d:AccountingStandardsDEI>{standard}</d:AccountingStandardsDEI>
        <d:WhetherConsolidatedFinancialStatementsArePreparedDEI>{consolidated}</d:WhetherConsolidatedFinancialStatementsArePreparedDEI>
        {facts}</xbrl>"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("XBRL/PublicDoc/report.xbrl", xml)
    return buf.getvalue()


@pytest.mark.parametrize("payload, expected, count", [
    (report([5, 4, -2, 1, -70]), -2, 4),
    (report([5, None, 3, None, -70]), 3, 2),
    (report([5, 0]), 0, 2),
    (report([]), 0, 0),
    (report([8, 4], standard="IFRS"), 0, 0),
    (report([], consolidated="false"), -90, 1),
])
def test_annual_minimum(payload, expected, count):
    data = app.empty_financial_data()
    meta = {"ok": True}
    app.apply_ordinary_income(data, meta, "A", {"4年最低経常利益_億": -999}, payload)
    assert data["4年最低経常利益_億"] == expected
    assert len(data[app.ORDINARY_CACHE_FIELD]["yen"]) == count
    assert meta["ok"] == (count == 4)


def test_cache_is_bound_to_report(monkeypatch):
    saved = {}
    app.apply_ordinary_income(saved, {}, "A", None, report([7]))
    monkeypatch.setattr(app, "download_edinet_zip", lambda _: pytest.fail("cache miss"))
    data = {}
    app.apply_ordinary_income(data, {}, "A", saved, None)
    assert data["4年最低経常利益_億"] == 7
    app.apply_ordinary_income(data, {}, "B", saved, report([2]))
    assert data["4年最低経常利益_億"] == 2
    failed = {}
    app.apply_ordinary_income(failed, {}, "B", saved, b"broken")
    assert failed == {"4年最低経常利益_億": 0, "4年最低経常利益_基準": "欠測"}


@pytest.fixture
def ticker_data(monkeypatch):
    from types import SimpleNamespace
    import pandas as pd

    def fetch(rows):
        ticker = SimpleNamespace(
            info={"currentPrice": 100}, history=lambda **kwargs: pd.DataFrame(),
            dividends=pd.Series(dtype=float), cashflow=pd.DataFrame(),
            financials=pd.DataFrame(rows, index=pd.to_datetime(["2025-03-31", "2024-03-31"])).T,
        )
        monkeypatch.setattr(app, "get_valid_ticker_and_price", lambda _: (ticker, 100))
        monkeypatch.setattr(app, "scrape_yahoo_japan_dividend_yield", lambda _: None)
        return app.get_financial_data("0000")
    return fetch


def test_pretax_is_never_ordinary_income(ticker_data):
    data = ticker_data({"Pretax Income": [1e8, 2e8], "Income Before Tax": [3e8, 4e8],
                        "Operating Income": [5e8, 6e8]})
    assert data["4年最低営業利益_億"] == 5
    assert data["4年最低経常利益_億"] == 0


def test_operating_revenue_never_fills_missing_profit(ticker_data):
    rows = {"Operating Revenue": [1e8, 2e8]}
    assert ticker_data(rows)["4年最低営業利益_億"] == 0
    rows["Operating Income"] = [None, 5e8]
    assert ticker_data(rows)["4年最低営業利益_億"] == 5


@pytest.mark.parametrize("standard, ordinary, pretax, minimum, basis", [
    ("IFRS", [-80], [7, 4, -3, 2, -99], -3, "税引前利益(IFRS)"),
    ("Japan GAAP", [5, 0], [-10], 0, "経常利益"),
    ("Japan GAAP", [], [7], 0, "欠測"),
    ("IFRS", [], [], 0, "欠測"),
])
def test_income_basis(standard, ordinary, pretax, minimum, basis, monkeypatch):
    old = {app.ORDINARY_CACHE_FIELD: {"doc_id": "A", "yen": []}}
    data = {}
    app.apply_ordinary_income(data, {}, "A", old, report(ordinary, standard, pretax=pretax))
    assert data["4年最低経常利益_億"] == minimum
    assert data["4年最低経常利益_基準"] == basis
    assert data[app.ORDINARY_CACHE_FIELD]["basis"] == basis

    monkeypatch.setattr(app, "download_edinet_zip", lambda _: pytest.fail("cache miss"))
    reused = {}
    app.apply_ordinary_income(reused, {}, "A", data, None)
    assert reused["4年最低経常利益_億"] == minimum
    assert reused["4年最低経常利益_基準"] == basis
