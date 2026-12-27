import json
from io import BytesIO
from unittest.mock import MagicMock
from zipfile import ZipFile

import pytest
import ten_year as t
from test_ten_year import package, reports


def filing(doc, basis="Japan GAAP", solo=False):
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
        ] + ([(duration+member, "DividendPaidPerShare", "JPYPerShares", 2)] if member else []):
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
