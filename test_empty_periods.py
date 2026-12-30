import json
from io import BytesIO
from unittest.mock import MagicMock
from zipfile import ZipFile

import pytest

import ten_backfill as b
import ten_year as t
from test_ten_holds import amend, choose, filing, original
from test_ten_year import package, reports


def test_partial_amendment_keeps_parent_and_overwrites_only_explicit_values():
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("XBRL/PublicDoc/a.xbrl", """
        <xbrl xmlns:d="x/jpdei/x" xmlns:p="x/jpcrp/x">
          <d:EDINETCodeDEI>E12345</d:EDINETCodeDEI>
          <context id="CurrentYearDuration">
            <startDate>2025-01-01</startDate><endDate>2025-12-31</endDate>
          </context>
          <p:BasicEarningsLossPerShareSummaryOfBusinessResults
            contextRef="CurrentYearDuration" unitRef="JPYPerShares">0</p:BasicEarningsLossPerShareSummaryOfBusinessResults>
        </xbrl>""")
    row, = t.annual_series(choose(amend), {"amended": data.getvalue(), "2025": filing()}.__getitem__)
    assert row["provenance"] == ["2025", "amended"]
    assert row["facts"]["income"]["docID"] == "2025"
    assert row["facts"]["eps"]["docID"] == "amended"
    assert t.display_values(row, {})["EPS"] == 0
    assert [s["docID"] for s in row["eps_sources"]] == ["amended"]


def test_corrected_chain_preserves_older_scope_and_full_source():
    _, middle, older = [dict(original, **r) for r in reports(3)]
    middle["edinetCode"] = older["edinetCode"] = original["edinetCode"]
    correction = dict(middle, docID="replacement", docTypeCode="130", parentDocID="2024")
    tags = [(*t.summary("Japan GAAP", "group")["income"][:3], [700000000])]
    files = {"2025": filing(), "replacement": filing(year="2024"), "2023": package("2023", tags)}
    rows = t.annual_series(choose(middle, correction, older), files.__getitem__)
    assert {f["docID"] for f in rows[1]["facts"].values()} == {"replacement"}
    assert [r["scope"] for r in rows] == ["solo", "solo", "group"]
    assert json.loads(t.display_json(rows, {}))["2023-12-31"]["純利益_億"] == 7


def test_unamended_transition_reloads_old_basis():
    def fetch(doc):
        basis = "IFRS" if doc == "2023" else "Japan GAAP"
        return package(doc, [(*t.summary(basis, "group")["income"][:3], [1])], basis)
    rows = t.annual_series(reports(3), fetch)
    assert rows[-1]["basis"] == "IFRS"
    assert rows[-1]["facts"]["income"]["value"] == 1


def test_thin_series_uses_contiguous_owners_and_excludes_empty_versions():
    rows, chain = t.periods(reports(3))
    for row in rows:
        row.update(basis="IFRS", scope="group")
    for row, owners in zip(rows, [300, 100]):
        row["facts"] = {k: {"value": v} for k, v in dict(owners=owners, assets=500, income=20).items()}
    db, ref, snap = MagicMock(), MagicMock(), MagicMock()
    snap.exists = False
    snap.to_dict.return_value = None
    market = dict(close={}, status="empty", splits=[], unadjusted={"2023-12-31": 20})
    b.publish(db, ref, snap, "1234", chain, rows, market)
    batch = db.batch.return_value
    series = json.loads(batch.update.call_args.args[1]["年次系列_json"])
    assert list(series) == ["2024-12-31", "2025-12-31"]
    assert series["2025-12-31"]["ROE_pct"] == 10
    assert series["2024-12-31"]["ROE_pct"] == 20
    assert series["2025-12-31"]["自己資本比率_pct"] == 60
    assert batch.set.call_count == 5
    assert [p["items"] for p in batch.create.call_args.args[1]["periods"]] == [5, 5]
    assert not {"roe", "equity_ratio", "reported_per"} & t.statements("IFRS", "group").keys()


def test_incremental_update_keeps_missing_period_out_of_window():
    from ten_maintenance import extend_rows

    docs = reports(11)
    previous, _ = t.periods(docs[1:])
    previous.pop(1)
    rows = extend_rows(previous, docs, lambda doc: filing(year=doc))
    assert [r["end"] for r in rows] == [r["periodEnd"] for r in docs[:10] if r["docID"] != "2023"]


def test_unchanged_versions_and_market_are_not_rewritten():
    db, ref, snap = MagicMock(), MagicMock(), MagicMock()
    snap.exists = False
    snap.to_dict.return_value = None
    rows = t.annual_series(choose(), lambda _: filing())
    market = dict(close={}, status="empty", splits=[])
    b.publish(db, ref, snap, "1234", choose(), rows, market)
    batch = db.batch.return_value
    snap.to_dict.return_value = batch.create.call_args.args[1]
    snap.exists = True
    batch.reset_mock()
    b.publish(db, ref, snap, "1234", choose(), rows, market)
    batch.set.assert_not_called()


def modified_filing(omit, *replacements):
    path = "XBRL/PublicDoc/a.xbrl"
    with ZipFile(BytesIO(filing(omit))) as archive:
        xml = archive.read(path).decode()
    for before, after in replacements:
        assert before in xml
        xml = xml.replace(before, after)
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr(path, xml)
    return data.getvalue()


def test_full_correction_buy_absence_is_only_an_effective_zero():
    for chain in (choose(), choose(amend)):
        row, = t.annual_series(chain, lambda _: filing("buy"))
        assert "buy" not in row["facts"]
        assert row["buy_absent_in"] == chain[0]["docID"]
        assert t.effective_values(row)["buy"] == 0


def test_invalid_purchase_is_not_absence():
    invalid = modified_filing("buy", ("</xbrl>", """
      <f:PurchaseOfTreasuryStockFinCF xmlns:f="x/jppfs/x"
        contextRef="CurrentYearDuration" unitRef="USD">1</f:PurchaseOfTreasuryStockFinCF></xbrl>"""))
    with pytest.raises(ValueError, match="unusable purchase"):
        t.annual_series(choose(amend), lambda _: invalid)


def test_partial_empty_dei_inherits_but_explicit_conflict_is_held():
    def extract(flag):
        patch = modified_filing(
            "balance", ("<p:DescriptionOfBusinessTextBlock>本文</p:DescriptionOfBusinessTextBlock>", ""),
            ("Japan GAAP", ""), ("false", flag))
        return t.annual_series(choose(amend), {"2025": filing(), "amended": patch}.__getitem__)[0]

    row = extract("")
    assert (row["basis"], row["scope"]) == ("Japan GAAP", "solo")
    assert row["facts"]["bps"]["docID"] == "amended"
    with pytest.raises(ValueError, match="group original=Japan GAAP/solo"):
        extract("true")


def test_full_candidate_failure_is_distinct_from_partial_scope_failure():
    with pytest.raises(ValueError, match="full correction requires review: amended .*assets"):
        t.annual_series(choose(amend), lambda _: filing("balance"))


def test_partial_wrong_unit_does_not_silently_keep_original():
    patch = modified_filing(
        "balance", ("<p:BusinessRisksTextBlock>本文</p:BusinessRisksTextBlock>", ""),
        ('unitRef="JPYPerShares"', 'unitRef="USDPerShares"'))
    with pytest.raises(ValueError, match="wrong unit in CurrentYearDuration"):
        t.annual_series(choose(amend), {"2025": filing(), "amended": patch}.__getitem__)


@pytest.mark.parametrize("name, context", [
    ("PurchaseOfTreasuryStockFinCF", "CurrentYearDuration_Member"),
    ("PaymentsForAcquisitionOfTreasurySharesFinCF", "CurrentYearDuration"),
])
def test_other_current_purchase_candidate_blocks_zero(name, context):
    xml = f'<e:{name} xmlns:e="x/extension/x" contextRef="{context}" unitRef="JPY">1</e:{name}>'
    patch = modified_filing("buy", ("</xbrl>", xml + "</xbrl>"))
    with pytest.raises(ValueError, match="ambiguous purchase facts"):
        t.annual_series(choose(amend), lambda _: patch)


def asset_filing(member="", extra_ref="segment", omit=None):
    return modified_filing(
        omit, ('<context id="CurrentYearInstant">', f'<context id="CurrentYearInstant">{member}'),
        ("</xbrl>", f"""
        <context id="segment"><instant>2025-12-31</instant>
          <scenario><explicitMember dimension="SegmentAxis">East</explicitMember></scenario>
        </context>
        <context id="other"><instant>2025-12-31</instant></context>
        <f:Assets xmlns:f="x/jppfs/x" contextRef="{extra_ref}" unitRef="JPY">42</f:Assets>
        <f:CurrentAssets xmlns:f="x/jppfs/x" contextRef="CurrentYearInstant" unitRef="JPY">7</f:CurrentAssets>
        </xbrl>"""))


def test_correction_accepts_only_dimensionless_total():
    row, = t.annual_series(choose(amend), lambda _: asset_filing())
    assert row["facts"]["assets"]["docID"] == "amended"


@pytest.mark.parametrize("ref", ["CurrentYearInstant", "other"])
def test_correction_ambiguous_dimensionless_assets(ref):
    with pytest.raises(ValueError, match=r"assets\(JPY\)=2.*100000000.*42"):
        t.annual_series(choose(amend), lambda _: asset_filing(extra_ref=ref))


@pytest.mark.parametrize("kind", ["explicitMember", "typedMember"])
def test_correction_rejects_dimension_on_canonical_context(kind):
    member = f'<entity><segment><{kind} dimension="Axis">West</{kind}></segment></entity>'
    payload = asset_filing(member)
    with pytest.raises(ValueError, match=r"assets\(JPY\)=0.*West.*East"):
        t.annual_series(choose(amend), lambda _: payload)
    row, = t.annual_series(choose(), lambda _: payload)
    baseline, = t.annual_series(choose(), lambda _: filing())
    assert t.effective_values(row) == t.effective_values(baseline)


def test_segment_and_subtotal_do_not_replace_missing_assets():
    with pytest.raises(ValueError, match=r"assets\(JPY\)=0"):
        t.annual_series(choose(amend), lambda _: asset_filing(omit="balance"))


def test_correction_selects_plain_context_even_when_canonical_is_dimensioned():
    member = '<scenario><explicitMember dimension="SegmentAxis">East</explicitMember></scenario>'
    payload = asset_filing(member, extra_ref="other")
    row, = t.annual_series(choose(amend), lambda _: payload)
    assert row["facts"]["assets"]["tag"] == "TotalAssetsSummaryOfBusinessResults"


@pytest.mark.parametrize("second", ["100556000000.0", "100556000001"])
def test_group_correction_distinct_asset_values(second):
    group = (("false", "true"),
             ("NetIncomeLossSummary", "ProfitLossAttributableToOwnersOfParentSummary"),
             ("</xbrl>", """
              <context id="CurrentYearInstant_NonConsolidatedMember"><instant>2025-12-31</instant></context>
              <context id="CurrentYearDuration_NonConsolidatedMember">
                <startDate>2025-01-01</startDate><endDate>2025-12-31</endDate>
              </context></xbrl>"""))
    payload = modified_filing(
        None, *group,
        ("100000000</f:Assets>", f"""100556000000</f:Assets>
        <f:Assets xmlns:f="x/jppfs/x" contextRef="CurrentYearInstant" unitRef="JPY">{second}</f:Assets>"""))
    if second == "100556000001":
        with pytest.raises(ValueError, match=r"assets\(JPY\)=2"):
            t.annual_series(choose(amend), lambda _: payload)
    else:
        row, = t.annual_series(choose(amend), lambda _: payload)
        assert row["facts"]["assets"]["value"] == 100000000
    plain, = t.annual_series(choose(), lambda _: payload)
    baseline, = t.annual_series(choose(), lambda _: modified_filing(None, *group))
    assert t.effective_values(plain) == t.effective_values(baseline)


@pytest.mark.parametrize("solo_asset", [True, False])
def test_solo_correction_uses_own_balance_context(solo_asset):
    ref = "CurrentYearInstant_NonConsolidatedMember"
    payload = modified_filing(
        "balance" if solo_asset else None,
        ("</xbrl>", f"""
        <context id="{ref}"><instant>2025-12-31</instant><scenario>
          <explicitMember dimension="f:ConsolidatedOrNonConsolidatedAxis">f:NonConsolidatedMember</explicitMember>
        </scenario></context>
        <p:NetAssetsSummaryOfBusinessResults contextRef="{ref}" unitRef="JPY">50</p:NetAssetsSummaryOfBusinessResults>
        <p:TotalAssetsSummaryOfBusinessResults contextRef="{ref}" unitRef="JPY">123</p:TotalAssetsSummaryOfBusinessResults>
        """ + (f'<f:Assets xmlns:f="x/jppfs/x" contextRef="{ref}" unitRef="JPY">2872793000</f:Assets>'
               if solo_asset else "") + "</xbrl>"))
    if not solo_asset:
        with pytest.raises(ValueError, match=r"assets\(JPY\)=0"):
            t.annual_series(choose(amend), lambda _: payload)
        return
    row, = t.annual_series(choose(amend), lambda _: payload)
    assert row["scope"] == "solo"
    assert row["facts"]["assets"]["value"] == 123
