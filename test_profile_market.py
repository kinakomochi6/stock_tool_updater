import io
import sys
import zipfile
from unittest.mock import MagicMock, Mock

import pandas as pd
import pytest

import firebase_master_test as app
import ten_backfill as backfill


def test_code_list_name(monkeypatch):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        csv = "metadata\n" + ",".join(map(str, range(12))) + "\nE00201,,,,,,名工建設株式会社,,,,,18690\n"
        archive.writestr("Edinetcode.csv", csv.encode("cp932"))
    get = Mock(return_value=Mock(content=buf.getvalue()))
    monkeypatch.setattr(app.requests, "get", get)
    mapping = app.load_edinet_code_map()
    assert mapping["1869"] == {"E00201"}
    for searcher in (None, Mock(df_docs=pd.DataFrame())):
        assert app.resolve_placeholder_company_name(
            "1869", "名称不明(指定銘柄)", searcher, mapping.filer_names) == "名工建設"
    get.assert_called_once()


def test_financial_only_merge(monkeypatch):
    db = MagicMock()
    companies = MagicMock()
    db.collection.side_effect = lambda name: companies if name == "companies" else MagicMock()
    monkeypatch.setattr(app, "initialize_firebase", lambda: db)
    monkeypatch.setattr(app, "get_all_listed_codes", lambda: [])
    monkeypatch.setattr(app, "load_edinet_code_map", lambda: {})
    monkeypatch.setattr(app.requests, "get", Mock(return_value=Mock(status_code=403)))
    monkeypatch.setattr(app, "get_financial_data", lambda *a, **kw: app.empty_financial_data())
    monkeypatch.setattr(app.time, "sleep", lambda _: None)
    monkeypatch.setattr(sys, "argv", ["app", "--financial-only", "--codes", "1869"])
    app.main()
    companies.document.assert_called_with("1869")
    write = companies.document.return_value.set
    write.assert_called_once()
    assert write.call_args.kwargs["merge"]
    assert not {"★企業名", "★市場区分", "★業種"}.intersection(write.call_args.args[0])


def test_partial_profile():
    assert app.resolved_profile_fields("名称不明(指定銘柄)", "不明", "建設業") == {"★業種": "建設業"}
    assert app.resolved_profile_fields("名工建設", "その他市場", "その他") == {"★企業名": "名工建設"}


def test_minkabu_headers(monkeypatch):
    get = Mock(return_value=Mock(status_code=200, text="<title>企業 (1234)</title>"))
    monkeypatch.setattr(app.requests, "get", get)
    assert app.resolve_company_profile("1234", "名称不明", "", "建設業", None)[0] == "企業"
    headers = get.call_args.kwargs["headers"]
    assert "Chrome/" in headers["User-Agent"]
    assert headers["Accept-Language"].startswith("ja")


@pytest.mark.parametrize("last", ["JPY", "USD"])
def test_market_order_and_currency(last, monkeypatch):
    fallback = Mock(return_value=None)
    monkeypatch.setattr(backfill, "yahoo_japan_snapshot", fallback)

    def ticker(currency):
        obj = Mock(info={"currency": currency}, history_metadata={})
        obj.history.return_value = pd.DataFrame(
            {"Close": [101], "Adj Close": [100]}, index=pd.to_datetime(["2025-01-01"]))
        return obj

    empty = ticker("JPY")
    empty.history.return_value = pd.DataFrame()
    factory = Mock(side_effect=[ticker("USD"), empty, ticker(None), ticker(last)])
    market = backfill.backfill_market("1234", "2025-01-02", factory)
    assert [c.args[0] for c in factory.call_args_list] == ["1234.T", "1234.N", "1234.S", "1234.F"]
    if last == "JPY":
        fallback.assert_not_called()
        assert market["close"] == {"2025-01-01": 100}
        assert "1234.F" in market["source"] and "yfinance" in market["source"]
    else:
        assert market["status"] == "empty"


def test_first_jpy_history_stops_search():
    ticker = Mock(info={}, history_metadata={"currency": "JPY"})
    ticker.history.return_value = pd.DataFrame(
        {"Close": [101], "Adj Close": [100]}, index=pd.to_datetime(["2025-01-01"]))
    factory = Mock(side_effect=[OSError(), ticker])
    market = backfill.backfill_market("1234", "2025-01-02", factory)
    assert factory.call_count == 2
    assert "1234.N" in market["source"]


@pytest.mark.parametrize("label, expected", [
    ("<span>123A</span>&nbsp;名証メイン", "名証メイン"),
    ("123A 福証Q-Board", "福証Q-Board"),
    ("123A 名証メイン追加", None),
    ("123A 未知市場", None),
    ("123B 東証プライム", None),
])
def test_market_only(monkeypatch, label, expected):
    html = f'<header><div class="stock_label">{label}</div></header><p>123A 東証グロース</p>'
    monkeypatch.setattr(app.requests, "get", Mock(return_value=Mock(status_code=200, text=html)))
    profile = app.resolve_company_profile("123A", "企業", "不明", "建設業", None, fill_name=False)
    assert app.resolved_profile_fields(*profile).get("★市場区分") == expected
