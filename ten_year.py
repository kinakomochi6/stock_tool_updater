"""Private annual observations. All dates are ISO dates, newest period first."""
from datetime import date, timedelta
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
from xml.etree import ElementTree as ET
from zipfile import ZipFile


def digest(data):
    return sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def periods(reports):
    by_end = {}
    if len({r["edinetCode"] for r in reports}) != 1:
        raise ValueError("ambiguous issuer")
    for r in reports:
        end = date.fromisoformat(r["periodEnd"])
        if end in by_end and by_end[end] != r:
            raise ValueError("ambiguous period or correction")
        by_end[end] = r
    end = max(by_end)
    rows = []
    while end in by_end and len(rows) < 10:
        report = by_end[end]
        start = date.fromisoformat(report["periodStart"])
        if start >= end:
            raise ValueError("invalid period")
        rows.append(dict(start=start.isoformat(), end=end.isoformat(),
                         normal=(end-start).days in (364, 365), facts={}, issues={}))
        end = start - timedelta(days=1)
    return rows, [by_end[date.fromisoformat(row["end"])] for row in rows]


def read_report(payload):
    with ZipFile(BytesIO(payload)) as archive:
        name, = [n for n in archive.namelist() if "PublicDoc/" in n and n.endswith(".xbrl")]
        root = ET.fromstring(archive.read(name))
    dei = {f.tag.split("}")[-1]: (f.text or "").strip() for f in root if "/jpdei/" in f.tag}
    basis = dei["AccountingStandardsDEI"]
    scope = {"true": "group", "1": "group", "false": "solo", "0": "solo"}[
        dei["WhetherConsolidatedFinancialStatementsArePreparedDEI"]]
    contexts = {c.attrib["id"]: (c.findtext(".//{*}startDate"), c.findtext(".//{*}endDate") or c.findtext(".//{*}instant"))
                for c in root.findall("{*}context")}
    return basis, scope, contexts, root


def collect(reports, download, selectors, offsets=(0, 5)):
    rows, chain = periods(reports)
    for offset in offsets:
        if offset >= len(rows):
            continue
        doc = chain[offset]["docID"]
        payload = download(doc)
        checksum = sha256(payload).hexdigest()
        basis, scope, contexts, root = read_report(payload)
        if offset == 0:
            for row in rows:
                row.update(basis=basis, scope=scope)
        if (basis, scope) != (rows[0]["basis"], rows[0]["scope"]):
            rows[offset]["issues"][doc] = "basis/scope change"
            continue
        index = {}
        for f in root:
            if (f.text and f.get("contextRef") and
                    f.get("{http://www.w3.org/2001/XMLSchema-instance}nil") not in ("true", "1")):
                index.setdefault((f.get("contextRef"), f.tag.split("}")[-1]), []).append(f)
        for i, row in enumerate(rows[offset:offset+5]):
            prefix = f"Prior{i}Year" if i else "CurrentYear"
            for key, (taxonomy, tag, unit, depth) in selectors(basis, scope).items():
                if i >= depth or (depth == 5 and offset not in (0, 5)):
                    continue
                instant = key in INSTANT
                ctx = prefix + ("Instant" if instant else "Duration")
                solo = ctx+"_NonConsolidatedMember"
                if (scope == "solo" and solo in contexts) or (scope == "group" and key in PARENT):
                    ctx = solo
                expected = (None if instant else row["start"], row["end"])
                if contexts.get(ctx) != expected:
                    if key not in row["facts"]:
                        row["issues"].setdefault(key, "missing or mismatched period")
                    continue
                if row["issues"].get(key) == "missing or mismatched period":
                    del row["issues"][key]
                matches = [f for f in index.get((ctx, tag), ())
                           if "/"+taxonomy+"/" in f.tag and
                           (f.get("unitRef") == unit or
                            (key == "employees" and f.get("unitRef") == "pure"))]
                try:
                    values = {Decimal(f.text.strip()) for f in matches}
                except ArithmeticError:
                    row["issues"][key] = "invalid number"
                    continue
                if not values:
                    continue
                value = next(iter(values))
                if (len(values) != 1 or not value.is_finite() or
                        (unit in ("JPY", "shares", "employees") and value != value.to_integral_value())):
                    row["issues"][key] = "invalid or conflicting facts"
                    continue
                amount = int(value) if unit in ("JPY", "shares", "employees") else str(value)
                fact = dict(value=amount, docID=doc, context=ctx, tag=tag, unit=matches[0].get("unitRef"),
                            sha256=checksum)
                previous = row["facts"].get(key)
                if previous and Decimal(previous["value"]) != value:
                    row["issues"][key] = "conflicting reports"
                else:
                    row["facts"][key] = fact
            print("[十年系列]", doc, basis, scope, row["end"], row["facts"], row["issues"])
    return rows


def stage_periods(batch, issuer_ref, rows):
    for row in rows:
        key = "_".join(row[k] for k in ("start", "end", "scope", "basis"))
        period = issuer_ref.collection("periods").document(key)
        version = dict(row, extractor=1)
        vid = digest(version)
        batch.set(period.collection("versions").document(vid), version)
        batch.set(period, {"selected": vid})


def summary(basis, scope):
    if basis == "Japan GAAP":
        income = "ProfitLossAttributableToOwnersOfParent" if scope == "group" else "NetIncomeLoss"
        ordinary = "OrdinaryIncomeLoss"
        eps = "BasicEarningsLossPerShare"
    elif basis == "IFRS":
        income = "ProfitLossAttributableToOwnersOfParentIFRS" if scope == "group" else "ProfitLossIFRS"
        ordinary = "ProfitLossBeforeTaxIFRS"
        eps = "BasicEarningsLossPerShareIFRS"
    else:
        return {}
    ifrs = basis == "IFRS"
    suffix = "IFRS" if ifrs else ""
    tags = dict(income=income, ordinary=ordinary, eps=eps,
                diluted="DilutedEarningsLossPerShareIFRS" if ifrs else "DilutedEarningsPerShare",
                bps="EquityToAssetRatioIFRS" if ifrs else "NetAssetsPerShare",
                equity_ratio="RatioOfOwnersEquityToGrossAssetsIFRS" if ifrs else "EquityToAssetRatio",
                roe="RateOfReturnOnEquity"+suffix, reported_per="PriceEarningsRatio"+suffix,
                sales="RevenueIFRS" if ifrs else "NetSales",
                comprehensive="ComprehensiveIncome"+suffix, assets="TotalAssets"+suffix,
                equity="TotalEquityIFRS" if ifrs else "NetAssets",
                cash="CashAndCashEquivalents"+suffix, employees="NumberOfEmployees",
                dps="DividendPaidPerShare", interim="InterimDividendPaidPerShare",
                payout="PayoutRatio", capital="CapitalStock", shares="TotalNumberOfIssuedShares")
    if ifrs:
        tags["owners"] = "EquityAttributableToOwnersOfParentIFRS"
    for activity in ("Operating", "Investing", "Financing"):
        prefix = "CashFlowsFromUsedIn" if ifrs else "NetCashProvidedByUsedIn"
        tags[activity.lower()+"_cf"] = prefix+activity+"Activities"+suffix
    return {key: ("jpcrp", tag+"SummaryOfBusinessResults", UNITS.get(key, "JPY"), 5)
            for key, tag in tags.items()}


PARENT = {"dps", "interim", "payout", "capital", "shares"}
INSTANT = {"assets", "equity", "owners", "cash", "bps", "equity_ratio",
           "employees", "capital", "shares"}
UNITS = {**dict.fromkeys(("eps", "bps", "diluted", "dps", "interim"), "JPYPerShares"),
         **dict.fromkeys(("roe", "equity_ratio", "reported_per", "payout"), "pure"),
         "shares": "shares", "employees": "employees"}


def observed(rows, *keys):
    for row in rows:
        if row["normal"] and all(k in row["facts"] and k not in row["issues"] for k in keys):
            yield (row["end"], *(Decimal(row["facts"][k]["value"]) for k in keys))


def record(out, name, values, compute):
    result = compute(values) if values else None
    out[name] = float(result) if result is not None else None
    out[name+"_年数"] = len(values)
    print("[十年集計]", name, values, result)


def earnings(rows):
    out = {}
    record(out, "10年赤字率_pct", list(observed(rows, "income")),
           lambda v: Decimal(100)*sum(x < 0 for _, x in v)/len(v))
    values = list(observed(rows, "ordinary"))
    record(out, "10年最低経常利益_億", values, lambda v: min(x for _, x in v)/10**8)
    out["10年最低経常利益_基準"] = (
        {"Japan GAAP": "経常利益", "IFRS": "税引前利益(IFRS)"}[rows[0]["basis"]]
        if values else "欠測")
    return out


def statements(basis, scope):
    tags = {
        "Japan GAAP": ("jppfs", "OperatingIncome", "PurchaseOfTreasuryStockFinCF",
                       "CashDividendsPaidFinCF"),
        "IFRS": ("jpigp", "OperatingProfitLossIFRS", "PurchaseOfTreasurySharesFinCFIFRS",
                 "DividendsPaidFinCFIFRS"),
    }
    fields = summary(basis, scope)
    if basis in tags:
        taxonomy, operating, buy, dividend = tags[basis]
        for key, tag in dict(operating=operating, buy=buy, dividend=dividend).items():
            fields[key] = (taxonomy, tag, "JPY", 2)
    return fields


def annual_series(reports, download):
    # Cover two five-period blocks, sharing the overlap at T-5.
    rows = collect(reports, download, statements, (0, 2, 4, 5, 7, 9))
    for row in rows:
        for key in statements(row["basis"], row["scope"]):
            if key not in row["facts"]:
                row["issues"].setdefault(key, "missing")
    return rows


def payouts(rows):
    return [(end, abs(q), abs(q)+abs(h)) for end, q, h in observed(rows, "buy", "dividend")]


def operations(rows):
    out = {}
    record(out, "10年最低営業利益_億", list(observed(rows, "operating")),
           lambda v: min(x for _, x in v)/10**8)
    record(out, "10年平均自社株買い_億", list(observed(rows, "buy")),
           lambda v: sum(abs(q) for _, q in v)/len(v)/10**8)
    paired = payouts(rows)
    record(out, "10年平均総還元額_億", paired,
           lambda v: sum(total for _, _, total in v)/len(v)/10**8)
    record(out, "10年自社株買い比率_pct", paired,
           lambda v: 100*sum(q for _, q, _ in v)/total if (total := sum(x for _, _, x in v)) else None)
    return out


def market_snapshot(ticker, as_of):
    history = ticker.history(period="10y")
    if history.empty:
        raise ValueError("empty market history")
    return dict(as_of=as_of, shares=int(ticker.info.get("sharesOutstanding") or 0),
                close={d.date().isoformat(): float(x) for d, x in history["Close"].dropna().items()
                       if x > 0},
                splits=([d.date().isoformat() for d, x in history["Stock Splits"].items() if x]
                        if "Stock Splits" in history else None),
                source="yfinance history(10y) Close")


def market_metrics(rows, market):
    prices = {}
    for day, price in market["close"].items():
        prices.setdefault(day[:4], []).append(Decimal(str(price)))
    out = {}
    per = []
    for end, eps in observed(rows, "eps"):
        year = end[:4]
        # A later split may have been reflected retrospectively in the filing.
        if (eps > 0 and year in prices and market["splits"] is not None
                and not any(day >= year+"-01-01" for day in market["splits"])):
            per.append((end, sum(prices[year])/len(prices[year])/eps))
    record(out, "10年平均PER_赤字除", per, lambda v: sum(x for _, x in v)/len(v))
    cap = (sum(map(sum, prices.values()))*market["shares"]/len(market["close"])
           if prices else 0)
    for name, amounts in (
        ("10年自社株買い利回り_pct", [(end, abs(q)) for end, q in observed(rows, "buy")]),
        ("10年平均還元利回り_pct", [(end, total) for end, _, total in payouts(rows)]),
    ):
        valid = [(end, x) for end, x in amounts if cap > 0 and end[:4] in prices]
        record(out, name, valid, lambda v: 100*sum(x for _, x in v)/len(v)/cap)
    return out
