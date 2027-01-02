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


def test_resume_and_write_boundary():
    import ten_backfill as b
    db = MagicMock()
    snap = db.collection.return_value.document.return_value.get.return_value
    snap.to_dict.return_value = None
    snap.exists = False
    docs = reports(1)
    args = (db, "1234", "E", docs,
            lambda d: package(d, [("jppfs", "OperatingIncome", "JPY", [0])]),
            lambda _: dict(close={"2025-01-01": 1}, shares=1, splits=[]))
    assert b.process(*args) == "試算"
    db.batch.assert_not_called()
    assert b.process(*args, apply=True) == "保存"
    batch = db.batch.return_value
    batch.commit.assert_called_once()
    assert set(batch.update.call_args.args[1]) == set(b.FIELDS["ten_year"])
    snap.to_dict.return_value = {"applied": b.signature("1234", docs), "market_empty": False}
    assert b.process(*args, apply=True) == "処理済み"
    batch.commit.assert_called_once()


@pytest.mark.parametrize("state,market,outcome", [
    # market_empty=False: the saved snapshot had prices -> skip outright.
    ({"market_empty": False}, None, "skip"),
    # market_empty=True: the flag is authoritative -> refetch and re-save,
    # whatever the stored snapshot holds.
    ({"market_empty": True, "market": "mid"}, {"close": {}}, "save"),
    ({"market_empty": True, "market": "mid"}, {"close": {"2025-01-01": 1}}, "save"),
    # Legacy states (no flag): the stored snapshot decides, but only when
    # its content digest matches the recorded market id.
    ({"market": "digest"}, {"close": {"2025-01-01": 1}}, "skip"),
    ({"market": "digest"}, {"close": {}}, "save"),
    ({"market": "digest"}, None, "error"),
    ({"market": "mid"}, {"close": {"2025-01-01": 1}}, "error"),
    # No market recorded at all -> refetch and re-save.
    ({}, None, "save"),
])
def test_resume_market(state, market, outcome):
    import ten_backfill as b
    db = MagicMock()
    ref = db.collection.return_value.document.return_value
    docs = reports(1)
    state = dict(state, applied=b.signature("1234", docs))
    if state.get("market") == "digest":
        state["market"] = b.digest(market)
    ref.get.return_value.to_dict.return_value = state
    markets = ref.collection.return_value
    markets.document.return_value.get.return_value.to_dict.return_value = market
    prices = MagicMock(return_value=dict(close={"2025-01-01": 1}, shares=1, splits=[]))
    download = MagicMock(return_value=package("2025", [("jppfs", "OperatingIncome", "JPY", [0])]))
    if outcome == "error":
        with pytest.raises(ValueError, match="invalid saved market snapshot"):
            b.process(db, "1234", "E", docs, download, prices, apply=True)
        return
    result = b.process(db, "1234", "E", docs, download, prices, apply=True)
    if outcome == "skip":
        assert result == "処理済み"
        download.assert_not_called()
        prices.assert_not_called()
        db.batch.assert_not_called()
    else:
        assert result == "保存"
        prices.assert_called_once_with("1234")
        db.batch.return_value.commit.assert_called_once()


def test_correction_quarantined():
    import ten_backfill as b
    with pytest.raises(ValueError, match="review"):
        b.select([dict(edinetCode="E12345", docTypeCode="130")], "1234", {"1234": {"E12345"}})


def test_day_resume(monkeypatch):
    import ten_backfill as b
    monkeypatch.setattr(b.time, "sleep", lambda _: None)
    db = MagicMock()
    day = t.date(2025, 1, 1)
    with pytest.raises(RuntimeError):
        b.index_days(db, [day], lambda _: (None, "failure"), True)
    ref = db.collection.return_value.document.return_value
    ref.set.assert_called_once_with({"status": "failed"})
    raw = dict(metadata=dict(status="200", parameter=dict(date=str(day), type=2),
                             resultset=dict(count=0)), results=[])
    assert b.index_days(db, [day], lambda _: (raw, ""), True) == []
    assert ref.set.call_args.args[0]["status"] == "empty"


def test_maintenance(monkeypatch):
    import ten_maintenance as m
    monkeypatch.delenv("TEN_YEAR_MAINTENANCE", raising=False)
    m.main()
    docs = [dict(r, edinetCode="E12345", secCode="12340", withdrawalStatus="0",
                 disclosureStatus="0", docTypeCode="120", xbrlFlag="1") for r in reports(11)]
    args = ("1234", "E12345")
    assert m.extension(docs[1:], docs[1:2], *args) is None
    assert m.extension(docs[1:], docs[:1], *args) == docs
    with pytest.raises(ValueError):
        m.extension(docs[1:], [dict(docs[1], withdrawalStatus="1")], *args)
    fetch = MagicMock(side_effect=lambda d: package(d, [("jppfs", "OperatingIncome", "JPY", [1])]))
    previous = t.annual_series(docs[1:], fetch)
    fetch.reset_mock()
    rows = m.extend_rows(previous, docs, fetch)
    fetch.assert_called_once_with("2025")
    assert len(rows) == 10 and rows[-1]["end"] == "2016-12-31"


def test_failure_status(monkeypatch, capsys):
    import sys
    import ten_backfill as b
    app = MagicMock()
    app.load_edinet_code_map.return_value = {"1234": {"E12345"}}
    monkeypatch.setitem(sys.modules, "firebase_master_test", app)
    monkeypatch.setenv("CODES", "1234")
    monkeypatch.setattr(b, "index_days", lambda *_: [])
    with pytest.raises(RuntimeError, match="1234"):
        b.main()
    assert "1234 保留 ValueError: no annual reports" in capsys.readouterr().out


def test_correction_preserves_contiguous_history():
    import ten_backfill as b
    docs = [dict(r, edinetCode="E12345", secCode="12340", withdrawalStatus="0",
                 disclosureStatus="0", docTypeCode="120", xbrlFlag="1") for r in reports()]
    correction = dict(docs[3], docID="amend", docTypeCode="130", parentDocID="2022",
                      periodEnd=None, xbrlFlag="0")
    def choose(item):
        return b.select(b.annual_docs([item, *docs]), "1234", {"1234": {"E12345"}})[1]
    selected = choose(correction)
    assert [r["docID"] for r in selected] == [r["docID"] for r in docs]
    assert [r["docID"] for r in selected if r.get("skipCorrection")] == ["2022"]
    for parent in ("2025", "unknown"):
        with pytest.raises(ValueError, match="review"):
            choose(dict(correction, parentDocID=parent))
    with pytest.raises(ValueError, match="mismatch"):
        choose(dict(correction, edinetCode="E54321"))


def test_ifrs_financing_cash_flows():
    tags = [
        ("jpigp", "PaymentsForPurchaseOfTreasurySharesFinCFIFRS", "JPY", [-100000000]),
        ("jpigp", "NetDecreaseIncreaseInTreasurySharesFinCFIFRS", "JPY", [-2, -2]),
        ("jpigp", "DividendsPaidFinCFIFRS", "JPY", [-400000000, -1]),
        ("jpigp", "DividendsPaidToOwnersOfParentFinCFIFRS", "JPY", [-300000000]),
        ("jpigp", "DividendsPaidToNonControllingInterestsFinCFIFRS", "JPY", [-100000000])]
    rows = t.annual_series(reports(2), lambda d: package(d, tags, "IFRS"))
    assert t.operations(rows)["10年平均総還元額_億"] == 4
    assert rows[1]["facts"]["dividend"]["value"] == -1
    assert "buy" not in rows[1]["facts"]


def test_per_normalizes_split_across_filing_vintages():
    docs = [dict(r, submitDateTime=r["periodEnd"][:4]+"-12-31 15:00") for r in reports()]
    def download(doc):
        return package(doc, [("jpcrp", "BasicEarningsLossPerShareIFRSSummaryOfBusinessResults",
                              "JPYPerShares", [10 if int(doc) >= 2022 else 30]*5)], "IFRS")
    rows = t.annual_series(docs, download)
    market = dict(close={r["end"]: 100 for r in rows}, shares=1,
                  splits=["2022-03-01"], split_ratios={"2022-03-01": 3})
    out = t.market_metrics(rows, market)
    assert out["10年平均PER_赤字除_年数"] == 10
    assert out["10年平均PER_赤字除"] == 10
    assert t.comparable_eps(rows[-1], dict(market, split_ratios={})) is None
    assert t.comparable_eps(rows[4], dict(market, split_ratios={"2022-03-01": 2})) is None


def test_dividend_only_year_requires_financing_cf_for_zero_purchase():
    tags = [
        ("jpcrp", "CashFlowsFromUsedInFinancingActivitiesIFRSSummaryOfBusinessResults",
         "JPY", [-500000000, 0]),
        ("jpigp", "PaymentsForPurchaseOfTreasurySharesFinCFIFRS", "JPY", [-200000000]),
        ("jpigp", "DividendsPaidFinCFIFRS", "JPY", [-300000000, -300000000])]
    rows = t.annual_series(reports(3), lambda d: package(d, tags if d == "2025" else tags[-1:], "IFRS"))
    out = t.operations(rows)
    assert out["10年平均自社株買い_億"] == 1
    assert out["10年平均総還元額_億"] == 4
    assert out["10年平均総還元額_億_年数"] == 2
    assert out["10年自社株買い比率_pct"] == 25
    assert t.display_values(rows[1], {})["総還元額_億"] == 3
    assert t.display_values(rows[1], {})["自社株買い比率_pct"] == 0
    assert "buy" not in rows[1]["facts"]
    assert "総還元額_億" not in t.display_values(rows[2], {})
    rows[1]["issues"]["financing_cf"] = "conflicting reports"
    assert not t.payouts(rows[1:])


@pytest.mark.parametrize("unit,value", [("JPY", ""), ("USD", 1), ("JPY", "bad")])
def test_invalid_purchase_is_not_zero(unit, value):
    tags = [
        ("jpcrp", "NetCashProvidedByUsedInFinancingActivitiesSummaryOfBusinessResults", "JPY", [1]),
        ("jppfs", "PurchaseOfTreasuryStockFinCF", unit, [value]),
        ("jppfs", "CashDividendsPaidFinCF", "JPY", [-1])]
    rows = t.annual_series(reports(1), lambda d: package(d, tags))
    assert not t.payouts(rows)
    assert t.operations(rows)["10年平均自社株買い_億"] is None


def test_summary_without_compatible_statement_does_not_imply_zero():
    tags = [("jpcrp", "NetCashProvidedByUsedInFinancingActivitiesSummaryOfBusinessResults",
             "JPY", [1, 2, 3])]
    rows = t.annual_series(reports(3), lambda d: package(d, tags) if d == "2025"
                           else package(d, basis="IFRS"))
    assert t.operations(rows)["10年平均自社株買い_億_年数"] == 2
    assert "自社株買い_億" not in t.display_values(rows[2], {})


def test_ifrs_loss_and_conflicting_pretax_have_independent_denominators():
    def download(doc):
        income = [-326865000000, 10, 20, 30, 40, 50]
        pretax = [60, 50, 40, 30, 20, 10]
        offset = 2025-int(doc)
        if offset == 2:
            pretax[2] = -1
        return package(doc, [
            ("jpcrp", "ProfitLossAttributableToOwnersOfParentIFRSSummaryOfBusinessResults",
             "JPY", income[offset:offset+5]),
            ("jpcrp", "ProfitLossBeforeTaxIFRSSummaryOfBusinessResults",
             "JPY", pretax[offset:offset+5])], "IFRS")

    rows = t.annual_series(reports(6), download)
    assert rows[2]["issues"]["ordinary"] == "conflicting reports"
    out = t.earnings(rows)
    assert out["10年赤字率_pct_年数"] == 6
    assert out["10年赤字率_pct"] == pytest.approx(100/6)
    assert out["10年最低経常利益_億_年数"] == 5
    assert out["10年最低経常利益_億"] == 10/10**8


def test_absent_dividend_requires_financing_cf_and_counts_in_average():
    tags = [
        ("jpcrp", "CashFlowsFromUsedInFinancingActivitiesIFRSSummaryOfBusinessResults",
         "JPY", [-200000000, 0]),
        ("jpigp", "PaymentsForPurchaseOfTreasurySharesFinCFIFRS", "JPY", [-200000000])]
    rows = t.annual_series(reports(3), lambda d: package(d, tags if d == "2025" else [], "IFRS"))
    market = dict(splits=[], unadjusted={row["end"]: 100 for row in rows})
    for row in rows:
        row["issues"].pop("shares", None)
        row["facts"]["shares"] = dict(value=100000000)
        assert "dividend" not in row["facts"]
        assert "dividend_absent_in" in row
    buy_only, neither, missing_cf = [t.display_values(row, market) for row in rows]
    assert buy_only["配当支払額_億"] == 0
    assert buy_only["総還元額_億"] == buy_only["自社株買い_億"] == 2
    assert buy_only["還元利回り_pct"] == 2
    assert neither["配当支払額_億"] == neither["自社株買い_億"] == 0
    assert neither["総還元額_億"] == neither["還元利回り_pct"] == 0
    assert "自社株買い比率_pct" not in neither
    assert "配当支払額_億" not in missing_cf
    out = t.operations(rows)
    assert out["10年平均総還元額_億_年数"] == 2
    assert out["10年平均総還元額_億"] == 1


@pytest.mark.parametrize("unit,value", [("JPY", ""), ("USD", 1), ("JPY", "bad")])
@pytest.mark.parametrize("basis,taxonomy,tag", [
    ("Japan GAAP", "jppfs", "CashDividendsPaidFinCF"),
    ("IFRS", "jpigp", "DividendsPaidToOwnersOfParentFinCFIFRS")])
def test_invalid_dividend_is_not_zero(basis, taxonomy, tag, unit, value):
    tags = [(*t.summary(basis, "group")["financing_cf"][:3], [1]),
            (taxonomy, tag, unit, [value])]
    row, = t.annual_series(reports(1), lambda d: package(d, tags, basis))
    assert "financing_cf" in t.effective_values(row)
    assert "dividend" in row["issues"]
    assert "dividend_absent_in" not in row
    assert "配当支払額_億" not in t.display_values(row, {})
