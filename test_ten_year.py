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
