"""Private annual observations. All dates are ISO dates, newest period first."""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import BytesIO
from math import isfinite
import json
import re
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile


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


def read_report(payload, fallback=None):
    with ZipFile(BytesIO(payload)) as archive:
        name, = [n for n in archive.namelist() if "PublicDoc/" in n and n.endswith(".xbrl")]
        root = ET.fromstring(archive.read(name))
    dei = {f.tag.split("}")[-1]: (f.text or "").strip() for f in root if "/jpdei/" in f.tag}
    if fallback:
        if not dei.get("AccountingStandardsDEI"):
            dei["AccountingStandardsDEI"] = fallback["basis"]
        flag = "WhetherConsolidatedFinancialStatementsArePreparedDEI"
        if not dei.get(flag):
            dei[flag] = "true" if fallback["scope"] == "group" else "false"
    basis = dei["AccountingStandardsDEI"]
    scope = {"true": "group", "1": "group", "false": "solo", "0": "solo"}[
        dei["WhetherConsolidatedFinancialStatementsArePreparedDEI"]]
    contexts = {c.attrib["id"]: (c.findtext(".//{*}startDate"), c.findtext(".//{*}endDate") or c.findtext(".//{*}instant"))
                for c in root.findall("{*}context")}
    return basis, scope, contexts, root


def annual_candidates(basis, key, taxonomy, tag, age):
    # Only the current and comparative periods have PL facts.
    if key == "sales":
        yield "summary", taxonomy, tag
        if basis == "Japan GAAP":
            for name in ("OperatingRevenue1", "OperatingRevenue2", "GrossOperatingRevenue"):
                yield "summary", "jpcrp", name+"SummaryOfBusinessResults"
            yield "kfd", "jpcrp", "RevenueKeyFinancialData"
        if age < 2:
            yield ("pl", "jpigp", "RevenueIFRS") if basis == "IFRS" else ("pl", "jppfs", "NetSales")
    elif age < 2:
        yield "pl", taxonomy, tag

    # Exact stems exclude segment revenue, costs and adjusted/core profit.
    stems = (("Revenue", "Revenues", "NetSales", "OperatingRevenue") if key == "sales"
             else ("OperatingProfitLoss", "OperatingProfit", "OperatingIncome", "OperatingIncomeLoss"))
    for suffix in ("KeyFinancialData", "SummaryOfBusinessResults"):
        for stem in stems:
            for marker in (("IFRS", "") if basis == "IFRS" else ("",)):
                yield "extension", None, stem+marker+suffix


ASR = re.compile(r"/jpcrp/030000/asr/[^/]+/(E[0-9]{5})(?:-|/|$)")


def annual_matches(index, ctx, candidates, issuer):
    for source, taxonomy, name in candidates:
        for f in index.get((ctx, name), ()):
            if f.get("unitRef") != "JPY":
                continue
            if taxonomy is None:
                match = ASR.search(f.tag.split("}")[0])
                if match and match[1] == issuer:
                    yield source, f
            elif "/"+taxonomy+"/" in f.tag and "/030000/asr/" not in f.tag:
                yield source, f


def validate_correction(report, root, basis, scope, contexts):
    """Require issuer, annual narrative and a balance sheet outside the summary."""
    issuers = [(f.text or "").strip() for f in root if "/jpdei/" in f.tag
               and f.tag.endswith("}EDINETCodeDEI")]
    narrative = {f.tag.split("}")[-1] for f in root
                 if "/jpcrp/" in f.tag and f.text and f.text.strip()}
    ctx = "CurrentYearInstant"
    use_solo = scope == "solo" and ctx+"_NonConsolidatedMember" in contexts
    if use_solo:
        ctx += "_NonConsolidatedMember"
    expected = (None, report["periodEnd"])
    # Dimensions belong to a context definition, never to individual facts
    # sharing its ID. Duplicate definitions cannot be resolved by document order.
    dimensions = {}
    for context in root.findall("{*}context"):
        ref = context.attrib["id"]
        members = [(m.get("dimension"), "".join(m.itertext()).strip()) for m in context.iter()
                   if m.tag.split("}")[-1] in ("explicitMember", "typedMember")]
        dimensions.setdefault(ref, []).append(members)

    asset = ("/jppfs/", "Assets") if basis == "Japan GAAP" else ("/jpigp/", "AssetsIFRS")
    totals = set()
    candidates = []
    for f in root:
        ref = f.get("contextRef")
        if (asset[0] not in f.tag or not f.tag.endswith("}"+asset[1]) or
                f.get("unitRef") != "JPY" or not ref or
                (ref != ctx and contexts.get(ref) != expected)):
            continue
        definitions = dimensions.get(ref)
        candidates.append((f.tag, ref, definitions, f.text))
        if contexts.get(ref) != expected or not definitions or len(definitions) != 1:
            continue
        members = definitions[0]
        if use_solo:
            if ref != ctx:
                continue
            if members:
                if len(members) != 1:
                    continue
                axis, member = members[0]
                if ((axis or "").split(":")[-1] != "ConsolidatedOrNonConsolidatedAxis" or
                        member.split(":")[-1] != "NonConsolidatedMember"):
                    continue
        elif members:
            continue
        try:
            value = Decimal(f.text or "NaN")
        except InvalidOperation:
            continue
        if value.is_finite():
            totals.add(value)
    checks = {
        "issuer": issuers == [report["edinetCode"]],
        "business": "DescriptionOfBusinessTextBlock" in narrative,
        "risks": "BusinessRisksTextBlock" in narrative,
        "balance period": contexts.get(ctx) == expected,
        "assets": len(totals) == 1,
    }
    failed = [name for name, ok in checks.items() if not ok]
    if failed:
        raise ValueError(f"full correction requires review: {report['docID']} {failed} "
                         f"{basis}/{scope} {ctx}={contexts.get(ctx)} assets(JPY)={len(totals)} "
                         f"candidates(tag,context,dimensions,value)={candidates}")


def collect(reports, download, selectors, offsets=(0, 5), *, amendment_base=None):
    rows, chain = periods(reports)
    for offset in offsets:
        if offset >= len(rows):
            continue
        doc = chain[offset]["docID"]
        payload = download(doc)
        checksum = sha256(payload).hexdigest()
        basis, scope, contexts, root = read_report(payload, amendment_base)
        if amendment_base is None and str(chain[offset].get("docTypeCode")) == "130":
            validate_correction(chain[offset], root, basis, scope, contexts)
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
                # Preserve the original cross-report checks for the three aggregate inputs.
                extra_summary = depth == 5 and key not in ("income", "ordinary", "eps", "sales", "operating")
                if i >= depth or (extra_summary and offset not in (0, 5)):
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
                if taxonomy == "jpigp":
                    for alias in IFRS_ALTERNATIVES.get(key, ()):
                        if any("/jpigp/" in f.tag and f.get("unitRef") == unit
                               for f in index.get((ctx, alias), ())):
                            tag = alias
                            break
                matches = [f for f in index.get((ctx, tag), ())
                           if "/"+taxonomy+"/" in f.tag and
                           (f.get("unitRef") == unit or
                            (key == "employees" and f.get("unitRef") == "pure"))]
                if amendment_base is not None and not matches and any(
                        "/"+taxonomy+"/" in f.tag for f in index.get((ctx, tag), ())):
                    row["issues"][key] = f"wrong unit in {ctx}, expected {unit}"
                source = None
                if key in ("sales", "operating"):
                    candidates = annual_candidates(basis, key, taxonomy, tag, i)
                    selected = list(annual_matches(index, ctx, candidates, chain[offset]["edinetCode"]))
                    matches = [f for _, f in selected]
                    if len(selected) > 1:
                        print("[年次候補]", doc, ctx, key, [(s, f.tag, f.text) for s, f in selected])
                    if selected:
                        source = selected[0][0]
                        tag = matches[0].tag.split("}")[-1]
                if key in ("buy", "dividend") and not matches:
                    # Nil, empty or wrong-unit facts can be absent from the index.
                    searched = {tag}
                    if taxonomy == "jpigp":
                        searched.update(IFRS_ALTERNATIVES.get(key, ()))
                    if any(f.get("contextRef") == ctx and "/"+taxonomy+"/" in f.tag
                           and f.tag.split("}")[-1] in searched for f in root):
                        label = "purchase" if key == "buy" else "dividend"
                        row["issues"][key] = f"unusable {label} fact"
                    elif (key == "buy" and str(chain[offset].get("docTypeCode")) == "130"
                          and amendment_base is None):
                        # A different CF element or dimension may carry the purchase.
                        candidates = []
                        for f in root:
                            ref = f.get("contextRef", "")
                            name = f.tag.split("}")[-1]
                            if (ref.startswith(prefix) or contexts.get(ref) == expected) and (
                                    name in searched or re.search(
                                        r"(Purchase|Acquisition).*Treasury(Stock|Shares).*CF", name)):
                                candidates.append((name, ref, f.get("unitRef")))
                        if candidates:
                            row["issues"][key] = f"ambiguous purchase facts: {candidates}"
                        else:
                            row["buy_absent_in"] = doc
                    else:
                        row[f"{key}_absent_in"] = doc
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
                if source:
                    fact.update(source=source, namespace=matches[0].tag[1:].split("}")[0])
                if key == "eps":
                    row.setdefault("eps_sources", []).append(dict(
                        value=amount, end=chain[offset]["periodEnd"], docID=doc,
                        filed=(chain[offset].get("submitDateTime") or "")[:10]))
                previous = row["facts"].get(key)
                if previous and Decimal(previous["value"]) != value:
                    row["issues"].setdefault(key, "conflicting reports")
                elif not (previous and source == "extension" and previous.get("source") != "extension"):
                    row["facts"][key] = fact
            print("[十年系列]", doc, basis, scope, row["end"], row["facts"], row["issues"])
    return rows


EXTRACTOR = 12


def stage_periods(batch, issuer_ref, rows):
    for row in rows:
        key = "_".join(row[k] for k in ("start", "end", "scope", "basis"))
        period = issuer_ref.collection("periods").document(key)
        version = dict(row, extractor=EXTRACTOR)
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
INSTANT = {"shareholders", "reserve", "assets", "equity", "owners", "cash", "bps", "equity_ratio",
           "employees", "capital", "shares"}
UNITS = {**dict.fromkeys(("eps", "bps", "diluted", "dps", "interim"), "JPYPerShares"),
         **dict.fromkeys(("roe", "equity_ratio", "reported_per", "payout"), "pure"),
         "shares": "shares", "employees": "employees"}


def effective_values(row):
    facts = {k: Decimal(f["value"]) for k, f in row["facts"].items() if k not in row["issues"]}
    # Keep inferred amounts out of the source facts and their audit trail.
    if "financing_cf" in facts:
        for key in ("buy", "dividend"):
            if (f"{key}_absent_in" in row and key not in row["facts"]
                    and row["issues"].get(key) in (None, "missing")):
                facts[key] = Decimal(0)
    return facts


def observed(rows, *keys):
    for row in rows:
        if row["normal"]:
            facts = effective_values(row)
            if all(k in facts for k in keys):
                yield (row["end"], *(facts[k] for k in keys))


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


IFRS_ALTERNATIVES = {
    "dividend": ("DividendsPaidToOwnersOfParentFinCFIFRS",),
}


def statements(basis, scope):
    tags = {
        "Japan GAAP": ("jppfs", "OperatingIncome", "PurchaseOfTreasuryStockFinCF",
                       "CashDividendsPaidFinCF"),
        "IFRS": ("jpigp", "OperatingProfitLossIFRS", "PaymentsForPurchaseOfTreasurySharesFinCFIFRS",
                 "DividendsPaidFinCFIFRS"),
    }
    fields = summary(basis, scope)
    for key in ("roe", "reported_per", "equity_ratio"):
        fields.pop(key, None)
    if basis == "Japan GAAP":
        fields["shareholders"] = ("jppfs", "ShareholdersEquity", "JPY", 2)
        reserve = "ValuationAndTranslationAdjustments" if scope == "solo" else "AccumulatedOtherComprehensiveIncome"
        fields["reserve"] = ("jppfs", reserve, "JPY", 2)
    if basis in tags:
        taxonomy, operating, buy, dividend = tags[basis]
        for key, tag in dict(operating=operating, buy=buy, dividend=dividend).items():
            fields[key] = (taxonomy, tag, "JPY", 5 if key == "operating" else 2)
    return fields


def _current(report, download):
    doc = report["docID"]
    payload = download(doc)
    if str(report.get("docTypeCode")) != "130" or not report.get("original"):
        return _annual_block([report], lambda _: payload)[0]

    original = report["original"]
    base = None
    try:
        basis, scope, contexts, root = read_report(payload)
    except KeyError:
        base = _annual_block([original], download)[0]
        basis, scope, contexts, root = read_report(payload, base)
    issuers = [f.text.strip() for f in root if "/jpdei/" in f.tag
               and f.tag.endswith("}EDINETCodeDEI") and f.text]
    if issuers != [report["edinetCode"]]:
        raise ValueError(f"issuer requires review: {doc}")
    # A full filing with incomplete financial statements still requires review.
    narrative = {f.tag.split("}")[-1] for f in root if "/jpcrp/" in f.tag and f.text}
    has_balance = any(f.tag.endswith(("}Assets", "}AssetsIFRS")) for f in root)
    sections = {"DescriptionOfBusinessTextBlock", "BusinessRisksTextBlock"} & narrative
    if (has_balance and sections) or len(sections) == 2:
        return _annual_block([report], lambda _: payload)[0]

    if base is None:
        base = _annual_block([original], download)[0]
    if not basis:
        basis = base["basis"]
    if (basis, scope) != (base["basis"], base["scope"]):
        raise ValueError(f"partial correction requires review: {doc} basis/scope "
                         f"{basis}/{scope} original={base['basis']}/{base['scope']}")
    for ctx, dates in contexts.items():
        if ctx.removesuffix("_NonConsolidatedMember") in ("CurrentYearInstant", "CurrentYearDuration"):
            start = report["periodStart"] if "Duration" in ctx else None
            if dates != (start, report["periodEnd"]):
                raise ValueError(f"correction period requires review: {doc} {ctx}={dates} expected={(start, report['periodEnd'])}")
    patch, = collect([report], lambda _: payload, statements, amendment_base=base)
    if any(issue != "missing or mismatched period" for issue in patch["issues"].values()):
        raise ValueError(f"invalid correction requires review: {doc} {patch['issues']}")
    for key, fact in patch["facts"].items():
        base["facts"][key] = fact
        base["issues"].pop(key, None)
        base.pop(key+"_absent_in", None)
    if "eps" in patch["facts"]:
        base["eps_sources"] = patch["eps_sources"]
    base["provenance"] = [original["docID"], doc]
    return base


def annual_series(reports, download):
    rows, chain = periods(reports)
    if not any(r.get("skipCorrection") or str(r.get("docTypeCode")) == "130" for r in chain):
        cache = {}

        def fetch(doc):
            if doc not in cache:
                cache[doc] = download(doc)
            return cache[doc]

        block = _annual_block(chain, fetch)
        boundary = next((i for i, row in enumerate(block)
                         if "basis/scope change" in row["issues"].values()), len(block))
        if boundary == len(block):
            return block
        # The preceding comparison may already be outside the new scope.
        for i in range(max(0, boundary - 1), len(block)):
            current = _current(chain[i], fetch)
            if current["facts"] or not block[i]["facts"]:
                block[i] = current
        return block

    # Never bridge an amendment or a change of scope with comparative facts.
    for i, report in enumerate(chain):
        doc = report["docID"]
        if i:
            rows[i].update(basis=rows[0]["basis"], scope=rows[0]["scope"])
        if report.get("skipCorrection"):
            rows[i]["issues"]["correction"] = f"unusable correction for {doc}"
            continue
        try:
            rows[i] = _current(report, download)
        except (ValueError, KeyError, ArithmeticError, ET.ParseError, BadZipFile) as exc:
            if not i or str(report.get("docTypeCode")) != "130":
                raise
            rows[i]["issues"]["correction"] = f"incomplete correction: {doc}"
            print("[訂正期欠測]", doc, rows[i]["end"], exc)
    return rows


def _annual_block(reports, download):
    # Cover two five-period blocks, sharing the overlap at T-5.
    rows = collect(reports, download, statements, (0, 2, 4, 5, 7, 9))
    if str(reports[0].get("docTypeCode")) == "130":
        required = {"sales", "income", "ordinary", "eps", "assets", "equity", "operating",
                    "operating_cf", "investing_cf", "financing_cf", "buy", "dividend"}
        missing = required - rows[0]["facts"].keys()
        if missing == {"buy"} and "buy" in effective_values(rows[0]):
            missing.clear()
        if missing or rows[0]["issues"]:
            raise ValueError(f"incomplete correction requires review: {sorted(missing)} {rows[0]['issues']}")
        print("[全文訂正採用]", reports[0]["docID"], rows[0]["end"])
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


def four_year_nonmarket_metrics(rows, expected_end):
    """Recover legacy four-year aggregates from same-scope annual facts.

    Never synthesize a missing market price or a missing cash-flow fact. Each
    metric requires all four normal, consecutive fiscal years of evidence.
    """
    if len(rows) != 4 or rows[0]["end"] != expected_end:
        return {}
    basis_scope = (rows[0]["basis"], rows[0]["scope"])
    if any(not r["normal"] or (r["basis"], r["scope"]) != basis_scope
           or (date.fromisoformat(r["end"]) - date.fromisoformat(r["start"])).days not in (364, 365)
           for r in rows):
        return {}
    if any(date.fromisoformat(new["start"]) - date.fromisoformat(old["end"]) != timedelta(days=1)
           for new, old in zip(rows, rows[1:])):
        return {}
    result = {}
    income = list(observed(rows, "income"))
    operating = list(observed(rows, "operating"))
    buy = list(observed(rows, "buy"))
    paired = payouts(rows)
    if len(income) == 4:
        result["4年赤字率_pct"] = round(sum(x < 0 for _, x in income) * 25.0, 1)
    if len(operating) == 4:
        result["4年最低営業利益_億"] = round(float(min(x for _, x in operating) / 10**8), 1)
    if len(buy) == 4:
        result["4年平均自社株買い_億"] = round(float(sum(abs(x) for _, x in buy) / 4 / 10**8), 1)
    if len(paired) == 4:
        total = sum(amount for _, _, amount in paired)
        result["4年平均総還元額_億"] = round(float(total / 4 / 10**8), 1)
        if total > 0:
            result["4年自社株買い比率_pct"] = round(float(
                100 * sum(amount for _, amount, _ in paired) / total), 1)
    return result


def empty_market_snapshot(as_of):
    return dict(as_of=as_of, status="empty", source="yfinance history(10y)",
                close={}, unadjusted={}, splits=None, shares=None)


def market_snapshot(ticker, as_of, *, allow_empty=False, require_jpy=False):
    history = ticker.history(period="10y", auto_adjust=False)
    if history.empty:
        if allow_empty:
            return empty_market_snapshot(as_of)
        raise ValueError("empty market history")

    def prices(column):
        return {d.date().isoformat(): float(x) for d, x in history[column].dropna().items()
                if isfinite(x) and x > 0}

    try:
        info = ticker.info or {}
    except Exception:
        if not require_jpy:
            raise
        info = {}
    if require_jpy:
        metadata = getattr(ticker, "history_metadata", None) or {}
        currencies = {info.get("currency"), metadata.get("currency")} - {None}
        if currencies != {"JPY"}:
            raise ValueError("JPY currency not confirmed")
    return dict(as_of=as_of, shares=int(info.get("sharesOutstanding") or 0),
                close=prices("Adj Close"), unadjusted=prices("Close"),
                **split_history(history),
                source="yfinance history(10y) Adj Close and Close")


def split_history(history):
    ratios = None
    if "Stock Splits" in history and not history["Stock Splits"].isna().any():
        ratios = {d.date().isoformat(): float(x) for d, x in history["Stock Splits"].items() if x}
    return dict(splits=list(ratios) if ratios is not None else None, split_ratios=ratios)


def comparable_eps(row, market):
    """Match filing EPS to split-adjusted prices without changing displayed facts."""
    splits = market["splits"]
    issue = row["issues"].get("eps")
    if (not row["normal"] or "eps" not in row["facts"] or splits is None
            or issue not in (None, "conflicting reports")):
        return None
    if not any(day >= row["end"][:4]+"-01-01" for day in splits):
        return None if issue else Decimal(row["facts"]["eps"]["value"])
    # Comparatives already reflect splits through the source filing's fiscal end.
    # A split between that end and submission may also be reflected.
    by_factor = {}
    for source in row.get("eps_sources", []):
        factor = Decimal(1)
        for day in splits:
            if day <= source["end"]:
                continue
            ratio = market.get("split_ratios", {}).get(day)
            if (not ratio or not isfinite(ratio) or ratio <= 0
                    or not source["filed"] or day <= source["filed"]):
                return None
            factor *= Decimal(str(ratio))
        value = Decimal(source["value"]) / factor
        if by_factor.setdefault(factor, value) != value:
            return None
    # Allow rounding to sen only across different split bases.
    values = by_factor.values()
    if not values or max(values)-min(values) >= Decimal("0.01"):
        return None
    if issue and len(by_factor) < 2:
        return None
    return next(iter(values))



def market_metrics(rows, market):
    prices = {}
    for day, price in market["close"].items():
        prices.setdefault(day[:4], []).append(Decimal(str(price)))
    out = {}
    per = []
    for row in rows:
        end = row["end"]
        year = end[:4]
        eps = comparable_eps(row, market)
        if eps is not None and eps > 0 and year in prices:
            per.append((end, sum(prices[year])/len(prices[year])/eps))
    record(out, "10年平均PER_赤字除", per, lambda v: sum(x for _, x in v)/len(v))
    cap = (sum(map(sum, prices.values()))*market["shares"]/len(market["close"])
           if prices and market["shares"] else 0)
    for name, amounts in (
        ("10年自社株買い利回り_pct", [(end, abs(q)) for end, q in observed(rows, "buy")]),
        ("10年平均還元利回り_pct", [(end, total) for end, _, total in payouts(rows)]),
    ):
        valid = [(end, x) for end, x in amounts if cap > 0 and end[:4] in prices]
        record(out, name, valid, lambda v: 100*sum(x for _, x in v)/len(v)/cap)
    return out


LABELS = {
    "income": "純利益_億", "eps": "EPS", "diluted": "希薄化後EPS", "bps": "BPS",
    "dps": "DPS", "interim": "中間配当", "payout": "配当性向_開示値_pct", "roe": "ROE_pct",
    "equity_ratio": "自己資本比率_pct", "sales": "売上高_億", "comprehensive": "包括利益_億",
    "assets": "総資産_億", "equity": "純資産_億", "owners": "親会社所有者帰属持分_億",
    "operating_cf": "営業CF_億", "investing_cf": "投資CF_億", "financing_cf": "財務CF_億",
    "cash": "現金同等物_億", "capital": "資本金_億", "shares": "発行済株式数",
    "employees": "従業員数", "operating": "営業利益_億", "buy": "自社株買い_億",
    "dividend": "配当支払額_億",
}


def closing_price(row, market):
    splits = market.get("splits")
    if splits is None or any(day >= row["start"] for day in splits):
        return None, None
    end = date.fromisoformat(row["end"])
    for lag in range(8):
        day = (end-timedelta(days=lag)).isoformat()
        price = market.get("unadjusted", {}).get(day)
        if price and isfinite(price) and price > 0:
            return day, Decimal(str(price))
    return None, None


def consolidated_payout(row, market):
    """Return a percent on the fiscal year-end share basis, or None."""
    splits = market.get("splits")
    if not row["normal"] or row.get("scope") != "group" or splits is None:
        return None
    # Annual DPS can combine payments on different bases within the fiscal year.
    if any(row["start"] <= day <= row["end"] for day in splits):
        return None
    dps = effective_values(row).get("dps")
    if dps is None or dps <= 0:
        return None
    eps = comparable_eps(row, market)
    if eps is None or eps <= 0:
        return None
    # PER uses today's share basis. Reverse subsequent splits for historical DPS.
    for day in splits:
        if day > row["end"]:
            ratio = market.get("split_ratios", {}).get(day)
            if not ratio or not isfinite(ratio) or ratio <= 0:
                return None
            eps *= Decimal(str(ratio))
    if dps <= 2 * eps:
        return 100 * dps / eps
    return None


def owners_equity(facts):
    if "owners" in facts:
        return facts["owners"]
    if "shareholders" in facts and "reserve" in facts:
        return facts["shareholders"] + facts["reserve"]


def display_values(row, market, previous=None):
    if not row["normal"] or "correction" in row["issues"]:
        return {}
    facts = effective_values(row)
    values = {}
    for key, value in facts.items():
        if key == "ordinary":
            label = "税引前利益_億" if row["basis"] == "IFRS" else "経常利益_億"
        elif key in LABELS:
            label = LABELS[key]
        else:
            continue
        if key in ("buy", "dividend"):
            value = abs(value)
        if label.endswith("_億"):
            value /= 10**8
        elif label.endswith("_pct"):
            value *= 100
        values[label] = value
    if not values:
        return {}
    owners = owners_equity(facts)
    if owners is not None:
        if facts.get("assets", 0) > 0:
            values["自己資本比率_pct"] = 100 * owners / facts["assets"]
        opening = None
        if (previous and previous["normal"] and previous["basis"] == row["basis"]
                and previous["scope"] == row["scope"]
                and date.fromisoformat(previous["end"]) + timedelta(days=1) == date.fromisoformat(row["start"])):
            opening = owners_equity(effective_values(previous))
        average = owners if opening is None else (opening + owners) / 2
        if average > 0 and "income" in facts:
            values["ROE_pct"] = 100 * facts["income"] / average
    if "assets" in facts and "equity" in facts:
        values["負債_億"] = values["総資産_億"]-values["純資産_億"]
    if "buy" in facts and "dividend" in facts:
        total = values["自社株買い_億"]+values["配当支払額_億"]
        values["総還元額_億"] = total
        if total:
            values["自社株買い比率_pct"] = 100*values["自社株買い_億"]/total

    payout = consolidated_payout(row, market)
    if payout is not None:
        values["配当性向_pct"] = payout
    day, price = closing_price(row, market)
    if price:
        values["株価"] = price
        for ratio, key in (("PER", "eps"), ("PBR", "bps")):
            if facts.get(key, 0) > 0:
                values[ratio] = price/facts[key]
        if "dps" in facts:
            dividend_yield = 100*facts["dps"]/price
            if 0 <= dividend_yield <= 10:
                values["配当利回り_pct"] = dividend_yield
            else:
                print("[年次欠測]", row["end"], "配当利回り_pct", dividend_yield)
        if facts.get("shares", 0) > 0:
            cap = price*facts["shares"]/10**8
            values["時価総額_億"] = cap
            for label, amount in (("自社株買い利回り_pct", "自社株買い_億"),
                                  ("還元利回り_pct", "総還元額_億")):
                if amount in values:
                    values[label] = 100*values[amount]/cap
    print("[年次算出]", row["end"], day, values)
    return {k: int(v) if v == v.to_integral_value() else float(v) for k, v in values.items()}


def display_json(rows, market):
    series = {}
    previous = None
    for row in reversed(rows[:10]):
        values = display_values(row, market, previous)
        if values:
            series[row["end"]] = values
        previous = row if values else None
    return json.dumps(series, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
