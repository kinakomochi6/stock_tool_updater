import json
from pathlib import Path
from unittest.mock import MagicMock, Mock, call

import pytest
import requests

import ten_backfill as b
import ten_year as t


@pytest.mark.parametrize("html, expected", [
    (r'{\\\"jwtToken\\\":\\\"eyJabc.cd.ef\\\"}', "eyJabc.cd.ef"),
    (r'{\"jwtToken\":\"a-b.c_d.ef\"}', "a-b.c_d.ef"),
    ('{"jwtToken" : "ab.cd.ef"}', "ab.cd.ef"),
    ('{"jwtToken":"invalid"}', None),
    ('{"other":"ab.cd.ef"}', None),
])
def test_token(html, expected):
    assert b.yahoo_japan_token(html) == expected


@pytest.fixture
def session(monkeypatch):
    manager = MagicMock()
    monkeypatch.setattr(requests, "Session", Mock(return_value=manager))
    monkeypatch.setattr(b.time, "sleep", Mock())
    return manager.__enter__.return_value


def response(status):
    result = requests.Response()
    result.status_code = status
    return result


@pytest.mark.parametrize("failure", [response(500), response(503), response(429), requests.ConnectionError()])
def test_get_retries_transient_failure(session, failure):
    success = response(200)
    session.get.side_effect = [failure, success]
    assert b.yahoo_japan_get(session, "url") is success
    assert session.get.call_count == 2
    b.time.sleep.assert_called_once_with(1)


def test_get_fails_immediately_on_404(session):
    session.get.return_value = response(404)
    with pytest.raises(requests.HTTPError) as error:
        b.yahoo_japan_get(session, "url")
    assert error.value.response.status_code == 404
    session.get.assert_called_once_with("url", timeout=15)
    b.time.sleep.assert_not_called()


def test_get_exhausts_http_retries(session):
    failures = [response(500) for _ in range(3)]
    session.get.side_effect = failures
    with pytest.raises(requests.HTTPError) as error:
        b.yahoo_japan_get(session, "url")
    assert error.value.response is failures[-1]
    assert session.get.call_count == 3
    assert b.time.sleep.call_args_list == [call(1), call(2)]


def test_get_shared_retry_limit(session):
    failure = requests.ConnectionError()
    session.get.side_effect = [requests.Timeout(), response(502), failure]
    with pytest.raises(requests.ConnectionError) as error:
        b.yahoo_japan_get(session, "url")
    assert error.value is failure
    assert b.time.sleep.call_args_list == [call(1), call(2)]


def page(data):
    return Mock(status_code=200, json=Mock(return_value=data))


def history():
    return Mock(status_code=200, text='{"jwtToken":"a.b.c"}')


@pytest.fixture
def pages():
    return json.loads((Path(__file__).parent / "fixtures/yahoo_japan_history.json").read_text())


def test_history(session, pages):
    session.get.side_effect = [Mock(status_code=200, text=""), history(), requests.Timeout(), *map(page, pages),
                               requests.HTTPError()]
    ticker = Mock(side_effect=ValueError)
    market = b.backfill_market("1869", "2026-03-31", ticker)
    assert ticker.call_count == 4
    first, second, timeout, retry, last, quote = session.get.call_args_list
    assert first.args[0].endswith("/1869.T/history")
    assert second.args[0].endswith("/1869.N/history")
    assert quote.args[0] == "https://finance.yahoo.co.jp/quote/1869.N"
    assert timeout == retry
    assert retry.kwargs["headers"]["x-jwt-token"] == "a.b.c"
    params = retry.kwargs["params"]
    assert params["fromDate"] < "20160331"
    assert params == dict(code="1869.N", fromDate=params["fromDate"], toDate="20260331",
                          timeFrameId="d", page=1)
    assert last.kwargs["params"] == dict(params, page=2)
    assert b.time.sleep.call_args_list == [call(1), call(0.3)]
    prices = {"2026-03-31": 1734, "2025-03-31": 1296, "2022-03-30": 1214,
              "2020-03-27": 990, "2019-03-28": 1075}
    assert market["close"] == market["unadjusted"] == prices
    assert market["shares"] is None and "1869.N" in market["source"]
    assert t.closing_price(dict(start="2019-04-01", end="2020-03-31"), market) == ("2020-03-27", 990)


@pytest.mark.parametrize("index, invalid", [(3, "-"), (5, "")])
def test_history_prices(session, pages, index, invalid):
    latest, earlier = pages[0]["response"]["history"]["histories"]
    latest["values"][index]["value"] = invalid
    earlier["values"][5]["value"] = "648"
    session.get.side_effect = [history(), *map(page, pages), Mock(status_code=200, text="")]
    market = b.yahoo_japan_snapshot("1234.N", "2026-03-31")
    assert market["unadjusted"]["2025-03-31"] == 1296
    assert market["close"]["2025-03-31"] == 648
    assert "2026-03-31" not in market["unadjusted"]
    assert "2026-03-31" not in market["close"]


@pytest.mark.parametrize("cap, expected", [("1,235", 1_000_000), ("1,236", None)])
def test_snapshot_current_shares(session, pages, cap, expected):
    html = f"""
        <h1>テスト【1234.N】</h1><span>1,234.5</span> 前日比 +10
        <dl><dt>時価総額</dt><dd>用語 {cap} 百万円</dd>
            <dt>発行済株式数</dt><dd>1,000,000 株</dd></dl>
    """
    session.get.side_effect = [history(), *map(page, pages), Mock(status_code=200, text=html)]
    market = b.yahoo_japan_snapshot("1234.N", "2026-03-31")
    assert market["status"] == "ok"
    assert market["close"]["2026-03-31"] == 1734
    assert market["shares"] == expected


def test_failed_candidates(session, pages):
    session.get.side_effect = [
        requests.Timeout(), requests.Timeout(), requests.Timeout(), history(), page({}),
        history(), page(pages[0]), requests.HTTPError(),
        history(), page({"response": {"history": {"histories": []}}}),
    ]
    assert b.backfill_market("1234", "2026-03-31", Mock(side_effect=OSError)) == (
        t.empty_market_snapshot("2026-03-31"))
    assert [c.args[0].split("/")[-2] for c in session.get.call_args_list
            if c.args[0].endswith("/history")] == ["1234.T", "1234.T", "1234.T", "1234.N", "1234.S", "1234.F"]


def test_split_and_per(session):
    rows = [dict(date="2026-03-31", values=["", "", "", "700", "", "700"]),
            dict(date="2025-01-02", values=["", "", "", "600", "", "600"]),
            dict(date="2025-01-01", values=["", "", "", "1,200", "", "600"]),
            dict(date="2024-03-29", values=["", "", "", "1,000", "", "500"])]
    session.get.side_effect = [history(), page({"response": {
        "history": {"histories": rows}, "pager": {"hasNext": False}}}), Mock(status_code=200, text="")]
    market = b.yahoo_japan_snapshot("1234.N", "2026-03-31")
    assert market["splits"] == ["2025-01-02"]
    assert market["split_ratios"] == {"2025-01-02": 2}
    row = dict(normal=True, start="2023-04-01", end="2024-03-31", issues={},
               facts={"eps": {"value": 100}},
               eps_sources=[dict(end="2024-03-31", filed="2024-06-01", value=100)])
    assert t.closing_price(row, market) == (None, None)
    assert t.comparable_eps(row, market) == 50
    assert t.market_metrics([row], market)["10年平均PER_赤字除"] == 10
    assert t.closing_price(dict(start="2025-04-01", end="2026-03-31"), market) == ("2026-03-31", 700)


@pytest.mark.parametrize("change, expected", [(1.37, {}), (1, {}), (0.5, {"b": 0.5}), (1.5, {"b": 1.5})])
def test_factors(change, expected):
    assert b.inferred_splits({"a": 100, "b": 100*change}, {"a": 100, "b": 100}) == expected
    assert b.inferred_splits({"a": 100}, {"a": 200}) == {}
