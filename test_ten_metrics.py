import json
from io import BytesIO
from unittest.mock import MagicMock
from zipfile import ZipFile

import pytest
import ten_year as t
from test_ten_year import package, reports


def filing(doc, basis="Japan GAAP", solo=False, payout=None):
    with ZipFile(BytesIO(package(doc, basis=basis))) as z:
        xml = z.read(z.namelist()[0]).decode().removesuffix("</xbrl>")
    if solo:
        xml = xml.replace(">true<", ">false<")
    for i in range(5):
        year = int(doc)-i
        prefix = f"Prior{i}Year" if i else "CurrentYear"
        duration = prefix+"Duration"
        inst = prefix+"Instant"
        member = "" if solo else "_NonConsolidatedMember"
        xml += f'<context id="{inst}"><period><instant>{year}-12-31</instant></period></context>'
        if member:
            xml += f'<context id="{duration+member}"><period><startDate>{year}-01-01</startDate><endDate>{year}-12-31</endDate></period></context>'
            xml += f'<context id="{inst+member}"><period><instant>{year}-12-31</instant></period></context>'
        reference = [(duration+member, "PayoutRatio", "pure", payout)] if payout is not None else []
        for ctx, tag, unit, val in [
            (duration, "DividendPaidPerShare", "JPYPerShares", 99 if member else 2),
            (inst+member, "TotalNumberOfIssuedShares", "shares", 1000000),
            (inst, "TotalAssets", "JPY", 500000000),
            (inst, "NetAssets", "JPY", 300000000),
            (inst, "NetAssetsPerShare", "JPYPerShares", 50),
            (duration, "BasicEarningsLossPerShare", "JPYPerShares", 10),
            (duration, "RateOfReturnOnEquity", "pure", "0.125"),
            (duration, "PriceEarningsRatio", "pure", 88),
            (duration, "ProfitLossBeforeTaxIFRS", "JPY", -100000000),
            (inst, "RatioOfOwnersEquityToGrossAssetsIFRS", "pure", "0.4"),
            (inst, "EquityToAssetRatioIFRS", "JPYPerShares", 20),
            (duration, "TotalAssets", "JPY", 1),
        ] + reference + ([(duration+member, "DividendPaidPerShare", "JPYPerShares", 2)] if member else []):
            name = tag+"SummaryOfBusinessResults"
            xml += f'<p:{name} xmlns:p="x/jpcrp/x" contextRef="{ctx}" unitRef="{unit}">{val}</p:{name}>'
    data = BytesIO()
    with ZipFile(data, "w") as z:
        z.writestr("XBRL/PublicDoc/a.xbrl", xml+"</xbrl>")
    return data.getvalue()


@pytest.mark.parametrize("solo", [True, False])
def test_two_filings(solo):
    fetch = MagicMock(side_effect=lambda doc: filing(doc, solo=solo))
    rows = t.collect(reports(), fetch, t.summary)
    assert fetch.call_count == 2
    assert [r["facts"]["assets"]["docID"] for r in rows] == ["2025"]*5+["2020"]*5
    for row in rows:
        facts = row["facts"]
        assert facts["assets"]["value"] == 500000000
        assert facts["shares"]["value"] == 1000000
        assert facts["dps"]["value"] == "2"
        assert facts["reported_per"]["value"] == "88"


def test_graph():
    rows = t.collect(reports(), filing, t.summary)
    rows[0]["facts"].update(buy={"value": -1000000}, dividend={"value": -3000000})
    market = dict(unadjusted={"2026-01-01": 200, "2025-12-30": 100, "2024-12-23": 10},
                  splits=[], shares=999, close={"2025-12-30": 75})
    series = json.loads(t.display_json(rows, market))
    assert list(series) == sorted(r["end"] for r in rows)
    assert "株価" not in series["2024-12-31"]
    assert series["2025-12-31"] == {
        "株価": 100, "PER": 10, "PBR": 2, "配当利回り_pct": 2, "EPS": 10, "BPS": 50,
        "DPS": 2, "配当性向_pct": 20, "ROE_pct": 12.5, "発行済株式数": 1000000, "時価総額_億": 1,
        "総資産_億": 5, "負債_億": 2, "純資産_億": 3, "自社株買い_億": .01,
        "配当支払額_億": .03, "総還元額_億": .04, "自社株買い比率_pct": 25,
        "自社株買い利回り_pct": 1, "還元利回り_pct": 4}
    for splits in (None, ["2026-01-01"]):
        assert "株価" not in t.display_values(rows[0], dict(market, splits=splits))
    rows[0]["issues"]["bps"] = "conflict"
    rows[0]["facts"].update(eps={"value": -1}, dps={"value": 0})
    result = t.display_values(rows[0], market)
    assert result["配当利回り_pct"] == 0
    assert not {"PBR", "BPS", "PER"} & result.keys()
    assert t.display_values(dict(rows[0], normal=False), market) == {}


def test_ifrs_graph():
    row, = t.collect(reports(1), lambda d: filing(d, "IFRS"), t.summary)
    assert t.display_values(row, {}) == {"税引前利益_億": -1, "自己資本比率_pct": 40,
                                       "BPS": 20, "DPS": 2, "発行済株式数": 1000000}


def test_publish_upgrade_and_maintenance():
    import ten_backfill as b
    import ten_maintenance as m
    db = MagicMock()
    ref = db.collection.return_value.document.return_value
    snap = ref.get.return_value
    snap.id = "E12345"
    snap.reference = ref
    docs = [dict(r, edinetCode=snap.id, secCode="12340", withdrawalStatus="0",
                 disclosureStatus="0", docTypeCode="120", xbrlFlag="1") for r in reports(2)]
    snap.to_dict.return_value = {"applied": t.digest([1, "1234", docs[1:]])}
    market = dict(unadjusted={"2025-12-31": 50}, close={"2025-12-31": 40}, shares=1, splits=[])
    assert b.process(db, "1234", snap.id, docs[1:], filing, lambda _: market, True) == "保存"
    batch = db.batch.return_value
    state = batch.update.call_args_list[0].args[1]
    version = batch.set.call_args_list[0].args[1]
    assert state["periods"][0]["version"] == t.digest(version)
    assert "docID" not in batch.update.call_args.args[1]["年次系列_json"]
    db.collection.return_value.stream.return_value = [snap]
    snap.to_dict.return_value = state
    ref.collection.return_value.document.return_value.collection.return_value.document.return_value.get.return_value.to_dict.return_value = version.copy()
    m.maintain(db, docs[:1], filing, lambda _: market)
    series = json.loads(batch.update.call_args.args[1]["年次系列_json"])
    assert series["2024-12-31"]["DPS"] == 2
    assert series["2025-12-31"]["PER"] == 5
    assert batch.commit.call_count == 2


def test_market_columns():
    import pandas as pd
    ticker = MagicMock()
    ticker.history.return_value = pd.DataFrame(
        {"Adj Close": [75], "Close": [100], "Stock Splits": [0]},
        index=pd.to_datetime(["2025-12-31"]))
    market = t.market_snapshot(ticker, "2026-01-01")
    ticker.history.assert_called_once_with(period="10y", auto_adjust=False)
    assert market["close"] == {"2025-12-31": 75}
    assert market["unadjusted"] == {"2025-12-31": 100}


def test_aggregate_inputs_still_check_overlapping_filings():
    def download(doc):
        return package(doc, [
            ("jpcrp", "BasicEarningsLossPerShareSummaryOfBusinessResults", "JPYPerShares",
             [10 if doc == "2025" else 20]*5),
            ("jpcrp", "NetSalesSummaryOfBusinessResults", "JPY", [int(doc)]*5)])
    rows = t.annual_series(reports(3), download)
    assert rows[2]["issues"]["eps"] == "conflicting reports"
    assert rows[2]["facts"]["sales"]["docID"] == "2025"
    assert "EPS" not in t.display_values(rows[2], {})


def test_current_payout_rechecks_splits_and_report(monkeypatch):
    import firebase_master_test as app

    report, = reports(1)
    payload = filing(report["docID"], payout="2.1")
    download = MagicMock(return_value=payload)
    monkeypatch.setattr(app, "download_edinet_zip", download)
    current = {}
    app.apply_current_payout(current, {"splits": []}, report, None, payload)
    assert current["配当性向_pct"] == 20
    assert current["配当性向_開示値_pct"] == 210
    for splits, expected in [([], 20), (None, None), (["2025-04-01"], None)]:
        result = {}
        app.apply_current_payout(result, {"splits": splits}, report, current, None)
        assert result["配当性向_pct"] == expected
        assert result["配当性向_開示値_pct"] == 210
    download.assert_not_called()
    changed = dict(report, docID="correction")
    app.apply_current_payout(result, {"splits": []}, changed, current, None)
    download.assert_called_once_with("correction")
    assert result["配当性向_pct"] == 20


def test_current_payout_no_solo_fallback():
    import firebase_master_test as app

    report, = reports(1)
    data = {"配当性向_pct": 50}
    app.apply_current_payout(data, {"splits": []}, report, None,
                             filing(report["docID"], solo=True, payout="0.3"))
    assert data["配当性向_pct"] is None
    assert data["配当性向_開示値_pct"] == 30
