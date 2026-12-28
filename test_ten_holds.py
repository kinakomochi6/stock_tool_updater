import json
from io import BytesIO
from unittest.mock import MagicMock
from zipfile import ZipFile

import pytest

import ten_backfill as b
import ten_year as t
from test_ten_year import reports


def test_fallback(capsys):
    db = MagicMock()
    company = db.collection.return_value.document.return_value.get.return_value
    company.to_dict.return_value = {"★企業名": "ＡＢ Ｃ"}
    rows = [("株式会社ABC", "E12345", "")]

    def resolve(data):
        return b.resolve_mapping(db, "1234", {}, data)

    assert resolve(rows) == {"1234": {"E12345"}}
    assert "正規化完全一致1件" in capsys.readouterr().out
    for other in ([], rows + [("ABC株式会社", "E12346", "")], [("ABC", "E12345", "99990")]):
        with pytest.raises(ValueError):
            resolve(other)
    company.to_dict.return_value = {"★企業名": "名称不明ABC"}
    with pytest.raises(ValueError, match="missing company"):
        resolve([("名称不明ABC", "E12345", "")])
    mapping = {"1234": {"E12345", "E12346"}}
    assert b.resolve_mapping(db, "1234", mapping, rows) is mapping


def filing(omit=None):
    xml = ['<xbrl xmlns:d="x/jpdei/x" xmlns:p="x/jpcrp/x">',
           '<d:AccountingStandardsDEI>Japan GAAP</d:AccountingStandardsDEI>',
           '<d:WhetherConsolidatedFinancialStatementsArePreparedDEI>false</d:WhetherConsolidatedFinancialStatementsArePreparedDEI>',
           '<context id="CurrentYearDuration"><startDate>2025-01-01</startDate><endDate>2025-12-31</endDate></context>',
           '<context id="CurrentYearInstant"><instant>2025-12-31</instant></context>']
    if omit != "issuer":
        xml.append("<d:EDINETCodeDEI>E12345</d:EDINETCodeDEI>")
    if omit != "balance":
        xml.append('<f:Assets xmlns:f="x/jppfs/x" contextRef="CurrentYearInstant" unitRef="JPY">100000000</f:Assets>')
    for tag in ("DescriptionOfBusinessTextBlock", "BusinessRisksTextBlock"):
        if tag != omit:
            xml.append(f'<p:{tag}>本文</p:{tag}>')
    for key, (ns, tag, unit, _) in t.statements("Japan GAAP", "solo").items():
        if key != omit:
            ctx = "CurrentYearInstant" if key in t.INSTANT else "CurrentYearDuration"
            value = {"eps": 5, "dps": 2, "bps": 50}.get(key, 100000000)
            xml.append(f'<f:{tag} xmlns:f="x/{ns}/x" contextRef="{ctx}" unitRef="{unit}">{value}</f:{tag}>')
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("XBRL/PublicDoc/a.xbrl", "".join(xml)+"</xbrl>")
    return data.getvalue()


original = dict(reports(1)[0], edinetCode="E12345", docTypeCode="120", xbrlFlag="1",
                disclosureStatus="0", withdrawalStatus="0")
amend = dict(original, docID="amended", docTypeCode="130", parentDocID="2025")


def choose(*extra):
    return b.select([original, *extra], "1234", {"1234": {"E12345"}})[1]


def test_correction():
    assert choose() == [original]
    fetch = MagicMock(return_value=filing())
    rows = t.annual_series(choose(amend), fetch)
    fetch.assert_called_once_with("amended")
    assert {f["docID"] for f in rows[0]["facts"].values()} == {"amended"}
    assert t.display_values(rows[0], {})["純利益_億"] == 1
    for omit in ("issuer", "balance", "income", "buy", "DescriptionOfBusinessTextBlock"):
        with pytest.raises(ValueError, match="review"):
            t.annual_series(choose(amend), lambda _: filing(omit))
    with pytest.raises(ValueError, match="review"):
        choose(dict(amend, xbrlFlag="0"))


@pytest.mark.parametrize("empty", [True, False])
def test_saved_series(empty):
    ticker = MagicMock()
    ticker.history.return_value.empty = True
    end = original["periodEnd"]
    market = (t.market_snapshot(ticker, end, allow_empty=True) if empty else
              dict(close={end: 100}, unadjusted={end: 100}, shares=100000000, splits=[]))
    db = MagicMock()
    snap = db.collection.return_value.document.return_value.get.return_value
    snap.to_dict.return_value = None
    snap.exists = False
    assert b.process(db, "1234", "E12345", choose(), lambda _: filing(),
                     lambda _: market, apply=True) == "保存"
    batch = db.batch.return_value
    batch.commit.assert_called_once()
    saved = batch.set.call_args.args[1]
    assert batch.create.call_args.args[1]["market"] == t.digest(saved)
    assert saved.get("status") == ("empty" if empty else None)
    out = batch.update.call_args.args[1]
    assert out["10年最低営業利益_億"] == 1
    assert out["10年平均PER_赤字除"] == (None if empty else 20)
    values = json.loads(out["年次系列_json"])[end]
    assert values["純利益_億"] == 1 and values["EPS"] == 5
    expected = {"株価": 100, "PER": 20, "PBR": 2, "配当利回り_pct": 2,
                "時価総額_億": 100, "自社株買い利回り_pct": 1, "還元利回り_pct": 2}
    assert {k: values[k] for k in expected if k in values} == ({} if empty else expected)
