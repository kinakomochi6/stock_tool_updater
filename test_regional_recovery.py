"""Regression using Meiko's 2026-09-30 published consolidated balance-sheet amounts.
The XBRL fixture is synthetic (not a downloaded EDINET instance).
Sources:
https://disclosure2dl.edinet-fsa.go.jp/searchdocument/pdf/S100ZF5P.pdf#page=10
https://www.meikokensetsu.co.jp/data/d8bf670e5af2e9f9d8a5b11f4487d603.pdf#page=5
"""
import io
import zipfile
from unittest.mock import Mock, MagicMock

import pytest

import firebase_master_test as app
import ten_backfill as backfill
import ten_year as ten

AMBIGUOUS = "NotesReceivableAccountsReceivableFromCompletedConstructionContractsAndOtherCNS"
EXPLICIT = "NotesReceivableAccountsReceivableFromCompletedConstructionContractsAndContractAssetsCA"
COMBINED = "流動_受取手形・売掛金(合算)"
CONTRACT = "流動_契約資産"
ELECTRONIC = "流動_電子記録債権"

# Amounts in millions of yen, transcribed from the issuer's release.
CURRENT = {
    "CashAndDeposits": 20223, AMBIGUOUS: 4304, "ContractAssets": 48122,
    "ElectronicallyRecordedMonetaryClaims": 466, "CostsOnUncompletedConstructionContractsCNS": 259,
    "OtherInventories": 116, "OtherCA": 2532, "AllowanceForDoubtfulAccountsCA": -1,
}
TOTALS = {
    "CurrentAssets": 76025, "NoncurrentAssets": 55226, "Assets": 131251,
    "CurrentLiabilities": 27923, "NoncurrentLiabilities": 15089,
    "Liabilities": 43013, "NetAssets": 88238,
}
OTHER = {
    "BuildingsAndStructuresNet": 10588, "MachineryVehiclesToolsFurnitureAndFixturesNet": 948,
    "Land": 6860, "ConstructionInProgress": 650, "Software": 269,
    "SoftwareInProgress": 1006, "OtherIA": 18, "InvestmentSecurities": 30989,
    "RetirementBenefitAsset": 3478, "OtherIOA": 450, "AllowanceForDoubtfulAccountsIOA": -34,
    "NotesPayableAccountsPayableForConstructionContractsAndOtherCNS": 9822,
    "ShortTermLoansPayable": 1530, "CurrentPortionOfBonds": 1000,
    "IncomeTaxesPayable": 1135, "AdvancesReceivedOnUncompletedConstructionContracts": 3204,
    "ProvisionForWarrantiesForCompletedConstruction": 239, "ProvisionForBonuses": 1304,
    "ProvisionForDirectorsBonuses": 8, "OtherCL": 9678,
    "LongTermLoansPayable": 5500, "DeferredTaxLiabilities": 6290,
    "RetirementBenefitLiability": 2465, "OtherNCL": 833,
    "CapitalStock": 1594, "CapitalSurplus": 1823, "RetainedEarnings": 67205,
    "TreasuryStock": -950, "ValuationAndTranslationAdjustments": 18258,
    "NonControllingInterests": 306,
}


def scaled(values):
    return {k: v * 1_000_000 for k, v in values.items()}


def fixture(raw):
    xml = '<xbrl xmlns:f="http://disclosure.edinet-fsa.go.jp/taxonomy/jppfs/2026/jppfs_cor"><CurrentPeriodEndDate>2026-09-30</CurrentPeriodEndDate><context id="CurrentQuarterInstant"><period><instant>2026-09-30</instant></period></context>'
    for key, value in scaled(raw).items():
        xml += f'<f:{key} contextRef="CurrentQuarterInstant" unitRef="JPY" decimals="-6">{value}</f:{key}>'
    sink = io.BytesIO()
    with zipfile.ZipFile(sink, "w") as archive:
        archive.writestr("XBRL/PublicDoc/report.xbrl", xml + "</xbrl>")
    return sink.getvalue()


def test_meiko_issuer_amounts_pipeline():
    summary, totals, _, _, diagnostics = app.analyze_bs_xbrl(
        "fixture-S100ZF5P", debug=True, raise_on_error=True, zip_bytes=fixture(CURRENT | TOTALS | OTHER))
    assert summary[COMBINED] == 4304_000_000
    assert summary[CONTRACT] == 48122_000_000
    assert summary[ELECTRONIC] == 466_000_000
    assert diagnostics["gap_diagnostics"]["流動_その他流動資産"]["delta_from_reported"] == 4_000_000
    assert diagnostics["quality"]["status"] == "verified"
    assert totals["Assets"] == 131251_000_000
    assert totals["NetAssets"] == 88238_000_000
    assert app.gate_securities_gain(206.41, 1312.51,
                                    app.securities_balance_from_summary(summary), True)["status"] == "verified"


@pytest.mark.parametrize("tag,total,combined,contract,electronic", [
    (AMBIGUOUS, 76025, 4304, 48122, 466),
    # Aggregate really includes the contract asset; preserve old behavior.
    (AMBIGUOUS, 27903, 4304, 0, 466),
    # Explicitly inclusive tag is not reinterpreted merely to make totals fit.
    (EXPLICIT, 76025, 0, 48122, 466),
    # Material remaining disagreement cannot justify assuming independence.
    (AMBIGUOUS, 76100, 0, 48122, 466),
])
def test_ambiguous_receivable_uses_tight_subtotal_evidence(tag, total, combined, contract, electronic):
    raw = CURRENT.copy()
    raw[tag] = raw.pop(AMBIGUOUS)
    summary = dict.fromkeys(app.DISPLAY_ORDER, 0)
    for k, v in scaled(raw).items():
        app.apply_mapped_tag(summary, k, v)
    app.reconcile_receivable_presentation(summary, {"CurrentAssets": total * 1_000_000}, scaled(raw))
    assert summary[COMBINED] == combined * 1_000_000
    assert summary[CONTRACT] == contract * 1_000_000
    assert summary[ELECTRONIC] == electronic * 1_000_000

def test_market_when_edinet_resolved_name(monkeypatch):
    response = Mock(status_code=200)
    response.json.return_value = {"stock": [{"stockCode": "18690", "simpleListing": 1,
        "stockDivision": 2, "stockName_j": "名工建設", "industryName_j": "建設業"}]}
    get = Mock(return_value=response)
    monkeypatch.setattr(app.requests, "get", get)
    assert app.resolve_company_profile("1869", "名工建設", "不明", "建設業", None) == (
        "名工建設", "名証メイン", "建設業")
    assert app.resolve_company_profile("1869", "名称不明(指定銘柄)", "不明", "不明", None,
                                       fill_name=False) == ("名工建設", "名証メイン", "建設業")
    # A complete source profile, including an existing market, takes priority.
    assert app.resolve_company_profile("1869", "名工建設", "メイン市場", "建設業", None)[1] == "メイン市場"
    assert get.call_count == 2
    assert get.call_args.kwargs["params"] == {"stockCode": "18690"}
    for change in ({"stockCode": "99990"}, {"simpleListing": 0}, {"stockDivision": 4},
                   {"stockName_j": None}, {"stockDivision": None}):
        base = {"stockCode": "18690", "simpleListing": 1, "stockDivision": 2,
                "stockName_j": "名工建設", "industryName_j": "建設業"}
        response.json.return_value = {"stock": [base | change]}
        assert app.fetch_nagoya_profile("1869") is None


def test_ticker_failure_is_explicit_history_evidence(monkeypatch):
    monkeypatch.setattr(app, "get_valid_ticker_and_price", lambda _: (None, 0))
    monkeypatch.setattr(app, "scrape_fallback_data", lambda _: {"price": 1960, "mcap_oku": 530.38})
    evidence = {}
    data = app.get_financial_data("1869", evidence=evidence)
    assert data["株価"] == 1960
    assert evidence["ticker_unavailable"] is True


def test_previously_empty_market_is_not_permanent_skip():
    from test_ten_year import reports
    docs = reports(1)
    db = MagicMock()
    snap = db.collection.return_value.document.return_value.get.return_value
    snap.to_dict.return_value = {"applied": backfill.signature("1234", docs), "market_empty": True}
    prices = Mock(return_value=ten.empty_market_snapshot("2026-01-01"))
    fetch = Mock(side_effect=AssertionError("no re-download on failed market recovery"))
    with pytest.raises(ValueError, match="market"):
        backfill.process(db, "1234", "E12345", docs, fetch, prices, True)
    prices.assert_called_once_with("1234")
    fetch.assert_not_called()
    db.batch.assert_not_called()

def _annual_rows():
    # Fiscal periods and financially observed values, newest first.
    rows = []
    for year, profit, dividend in [(2026, 7574, 1135), (2025, 6386, 934),
                                   (2024, 5370, 908), (2023, 6331, 757)]:
        rows.append(dict(start=f"{year-1}-04-01", end=f"{year}-03-31", normal=True,
                         scope="group", basis="Japan GAAP", issues={},
                         facts={k: {"value": v * 1_000_000} for k, v in
                                dict(income=profit, operating=profit, buy=0, dividend=dividend).items()}))
    return rows


def _private_state(db, rows, report, *, empty=True):
    ref = db.collection.return_value.document.return_value
    versions = [dict(row, extractor=ten.EXTRACTOR) for row in rows]
    entries = [{"end": row["end"], "key": "_".join(row[k] for k in ("start", "end", "scope", "basis")),
                "version": ten.digest(version)} for row, version in zip(rows, versions)]
    state = dict(code="1869", reports=[report], applied=backfill.signature("1869", [report]),
                 market_empty=empty, periods=entries)
    ref.get.return_value.to_dict.return_value = state
    snapshots = {entry["version"]: Mock(to_dict=Mock(return_value=version))
                 for entry, version in zip(entries, versions)}
    ref.collection.return_value.document.return_value.collection.return_value.document.side_effect = (
        lambda key: Mock(get=Mock(return_value=snapshots[key])))
    return ref, state


def test_saved_market_recovery_reuses_immutable_annual_rows(monkeypatch):
    db = MagicMock()
    report = {"docID": "annual", "edinetCode": "E00201", "periodStart": "2025-04-01",
              "periodEnd": "2026-03-31"}
    rows = _annual_rows()
    ref, state = _private_state(db, rows, report)
    market = dict(close={"2026-03-30": 100}, unadjusted={"2026-03-30": 100},
                  splits=[], shares=27060000, as_of="2026-03-31")
    publish = Mock()
    monkeypatch.setattr(backfill, "publish", publish)
    fetch = Mock(side_effect=AssertionError("should reuse verified stored versions"))
    assert backfill.process(db, "1869", "E00201", [report], fetch, lambda _: market, True) == "保存"
    fetch.assert_not_called()
    assert publish.call_args.args[-2:] == (rows, market)


def test_four_year_fallback_requires_matching_report_and_valid_versions():
    db = MagicMock()
    report = {"docID": "annual", "edinetCode": "E00201", "periodEnd": "2026-03-31"}
    rows = _annual_rows()
    _private_state(db, rows, report)
    result = app.empty_financial_data()
    evidence = {"ticker_unavailable": True}
    app.apply_unavailable_ticker_history(result, evidence, db, "1869", report)
    assert result["4年平均総還元額_億"] == 9.3
    assert result["4年平均自社株買い_億"] == 0  # observed zero, not missing.
    assert result["4年最低営業利益_億"] == 53.7
    assert result["4年赤字率_pct"] == 0
    assert result["4年自社株買い比率_pct"] == 0
    assert "4年平均PER_赤字除" not in result
    assert "4年平均還元利回り_pct" not in result
    assert "10年平均時価総額_億" not in result
    for bad in (dict(report, docID="changed"), dict(report, periodEnd="2027-03-31"), None):
        result = app.empty_financial_data()
        app.apply_unavailable_ticker_history(result, evidence, db, "1869", bad)
        assert "4年平均総還元額_億" not in result


def test_four_year_requires_contiguous_matching_scope_and_per_metric_observations():
    rows = _annual_rows()
    assert ten.four_year_nonmarket_metrics(rows, "2026-03-31")["4年平均総還元額_億"] == 9.3
    wrong = [dict(r) for r in rows]
    wrong[2]["scope"] = "solo"
    assert ten.four_year_nonmarket_metrics(wrong, "2026-03-31") == {}
    wrong = [dict(r) for r in rows]
    wrong[2]["start"] = "2023-05-01"
    assert ten.four_year_nonmarket_metrics(wrong, "2026-03-31") == {}
    rows[2]["facts"].pop("buy")
    metrics = ten.four_year_nonmarket_metrics(rows, "2026-03-31")
    assert "4年平均自社株買い_億" not in metrics
    assert "4年平均総還元額_億" not in metrics
    assert metrics["4年最低営業利益_億"] == 53.7

def test_financial_only_repairs_profile_without_touching_filing_fields(monkeypatch):
    import sys
    db = MagicMock()
    companies = MagicMock()
    db.collection.side_effect = lambda name: companies if name == "companies" else MagicMock()
    monkeypatch.setattr(app, "initialize_firebase", lambda: db)
    monkeypatch.setattr(app, "get_all_listed_codes", lambda: [])
    monkeypatch.setattr(app, "load_edinet_code_map", lambda: {})
    monkeypatch.setattr(app, "fetch_nagoya_profile", lambda code: ("名工建設", "名証メイン", "建設業"))
    monkeypatch.setattr(app, "get_financial_data", lambda *a, **kw: app.retain_current_financial_fields(
        app.empty_financial_data(1960, 530.38)))
    monkeypatch.setattr(app.time, "sleep", lambda _: None)
    monkeypatch.setattr(sys, "argv", ["app", "--financial-only", "--codes", "1869"])
    app.main()
    companies.document.assert_called_with("1869")
    write = companies.document.return_value.set
    write.assert_called_once()
    data = write.call_args.args[0]
    assert write.call_args.kwargs["merge"]
    assert (data["★企業名"], data["★市場区分"], data["★業種"]) == ("名工建設", "名証メイン", "建設業")
    assert not {"配当性向_pct", "B/S_分析分類", "4年平均総還元額_億"} & data.keys()


def test_legacy_empty_market_manifest_is_retried_without_rewriting_on_failure():
    from test_ten_year import reports
    db = MagicMock()
    ref = db.collection.return_value.document.return_value
    docs = reports(1)
    prior = ten.empty_market_snapshot("2026-01-01")
    state = {"applied": backfill.signature("1234", docs), "market": ten.digest(prior)}
    ref.get.return_value.to_dict.return_value = state
    ref.collection.return_value.document.return_value.get.return_value.to_dict.return_value = prior
    ref.collection.return_value.document.return_value.get.return_value = Mock(to_dict=Mock(return_value=prior))
    prices = Mock(return_value=prior)
    fetch = Mock()
    with pytest.raises(ValueError, match="market history still unavailable"):
        backfill.process(db, "1234", "E12345", docs, fetch, prices, True)
    prices.assert_called_once()
    fetch.assert_not_called()
    db.batch.assert_not_called()


def test_reject_tampered_saved_versions():
    db = MagicMock()
    rows = _annual_rows()
    report = {"docID": "annual", "edinetCode": "E00201", "periodEnd": "2026-03-31"}
    ref, state = _private_state(db, rows, report)
    bad = dict(state, periods=[dict(state["periods"][0], end="2025-03-31")])
    with pytest.raises(ValueError, match="period"):
        backfill.load_saved_rows(ref, bad)
