from types import SimpleNamespace

import pandas as pd
import pytest
from bs4 import BeautifulSoup

import firebase_master_test as app


def pick(*changes):
    base = dict(secCode="12340", edinetCode="E12345", docTypeCode="180",
                docID="other", xbrlFlag="1", filerName="issuer", date="2026-12-01",
                docDescription="臨時報告書")
    report = dict(base, secCode=None, docTypeCode="160", docID="report",
                  docDescription="半期報告書－第10期")
    searcher = app.EdinetSearcher()
    searcher.df_docs = pd.DataFrame([base, report, *(dict(base, **c) for c in changes)])
    return searcher.find_best_bs_doc("1234")[0]


def test_issuer_bridge():
    assert pick() == "report"
    assert pick(dict(secCode="56780")) is None
    assert pick(dict(edinetCode="E00001")) is None
    assert pick(dict(docTypeCode="120", docID="existing")) == "existing"


@pytest.mark.parametrize("tag,category,section", [
    ("SecurityDepositsIOA", "投資_差入保証金", "NonCurrentAssets"),
    ("LongTermLoansReceivableIOA", "投資_長期貸付金", "NonCurrentAssets"),
    ("SecurityDepositsReceivedNCL", "固負_長期預り保証金", "NonCurrentLiabilities"),
])
def test_extension_needs_matching_gap(tag, category, section):
    summary = dict.fromkeys(app.DISPLAY_ORDER, 0)
    assert category in summary
    raw = {tag: 500_000_000}
    app.reconcile_semantic_unmapped_tags(summary, {section: 5_000_000_000}, raw)
    assert not summary[category]
    app.reconcile_semantic_unmapped_tags(summary, {section: 500_000_000}, raw)
    assert summary[category] == 500_000_000
    app.reconcile_semantic_unmapped_tags(summary, {section: 500_000_000}, raw)
    assert summary[category] == 500_000_000


PAGE = """企業【1234.N】 名証MN 552 前日比 +1
<li>時価総額 用語 2,241百万円(15:06)</li>
<li>発行済株式数 用語 4,060,360株(12/28)</li>"""


@pytest.mark.parametrize("old,new", [
    ("1234.N", "1234.T"), ("百万円", "億円"), ("552", "5520"),
    ("552", "552ドル"), ("4,060,360株", "---"), ("2,241", "0"),
])
def test_reject_bad_quote(old, new):
    soup = BeautifulSoup(PAGE.replace(old, new), "html.parser")
    assert app.yahoo_japan_quote(soup, "1234.N") is None


def test_regional_quote_after_timeout(monkeypatch):
    def get(url, **kwargs):
        if url.endswith(".T"):
            raise app.requests.Timeout()
        return SimpleNamespace(status_code=200, text=PAGE if url.endswith(".N") else "")
    monkeypatch.setattr(app.requests, "get", get)
    monkeypatch.setattr(app, "get_valid_ticker_and_price", lambda _: (None, 0))
    result = app.get_financial_data("1234")
    assert (result["株価"], result["時価総額_億"]) == (552, 22.41)


def test_explicit_total_pair_only():
    raw = dict(Assets=500, TotalLiabilitiesUSGAAP=300, TotalEquityUSGAAP=200)
    totals, sources = app.select_bs_totals(raw, [])
    assert totals["Liabilities"] == 300
    assert sources["NetAssets"]["tag"] == "TotalEquityUSGAAP"
    for override in (dict(Assets=501), dict(LiabilitiesUSGAAP=300),
                     dict(TotalEquityUSGAAP=0), dict(Liabilities=295)):
        totals, _ = app.select_bs_totals(dict(raw, **override), [])
        assert not totals.get("NetAssets")


@pytest.mark.parametrize("currency", ["EUR", "USD", None])
def test_reject_foreign_or_unknown_regional_prices(monkeypatch, currency):
    def ticker(symbol):
        if symbol.endswith(".T"):
            raise ValueError()
        return SimpleNamespace(info=dict(currency=currency, currentPrice=0.07))
    monkeypatch.setattr(app.yf, "Ticker", ticker)
    assert app.get_valid_ticker_and_price("1234") == (None, 0)


def test_main_market_price_and_cap():
    page = """企業【1234.T】 東証PRM 4,235 前日比 +33
    時価総額 用語 4,140,710百万円 発行済株式数 用語 977,735,616株"""
    assert app.yahoo_japan_quote(BeautifulSoup(page, "html.parser"), "1234.T") == (4235, 41407.1)


def test_fund_and_withdrawn_periodic_reports_are_excluded():
    searcher = app.EdinetSearcher()
    base = dict(secCode="12340", edinetCode="E12345", docTypeCode="180", filerName="issuer",
                withdrawalStatus="0", docID="other", xbrlFlag="1", docDescription="臨時報告書")
    report = dict(base, secCode="None", docTypeCode="120", docID="annual",
                  docDescription="有価証券報告書（内国投資信託受益証券）")
    searcher.df_docs = pd.DataFrame([
        base, report, dict(report, docDescription="有価証券報告書－第3期", withdrawalStatus="1")
    ])
    assert searcher.find_best_bs_doc("1234")[0] is None


def test_saved_replay_does_not_validate_quarantine_against_stale_totals():
    from compare_recovery import replay
    result = replay(app, "1234", {"B/S_検証状態": "quarantined", "★資産合計": 123})
    assert "limited_quality" not in result
    assert result["analysis"] is None


@pytest.mark.parametrize("symbol,price,cap,expected", [
    ("1234.N", 552, None, 22.4),
    ("1234.T", 552, None, 0),
    ("1234.N", 553, None, 0),
    ("1234.N", 552, 2_500_000_000, 25),
])
def test_ticker_cap_requires_same_quote(monkeypatch, symbol, price, cap, expected):
    ticker = SimpleNamespace(ticker="1234.N", info=dict(currency="JPY", marketCap=cap))
    monkeypatch.setattr(app, "get_valid_ticker_and_price", lambda _: (ticker, 552))
    monkeypatch.setattr(app, "scrape_yahoo_japan_dividend_yield", lambda _: None)

    def fallback(code):
        assert not cap
        return dict(price=price, mcap_oku=22.41, quote_symbol=symbol)

    monkeypatch.setattr(app, "scrape_fallback_data", fallback)
    result = app.get_financial_data("1234", include_history=False)
    assert result["時価総額_億"] == expected
