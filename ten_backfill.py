"""Manual, bounded EDINET backfill. No scheduled entry point."""
import json
import quota
import os
import re
import time
import unicodedata
from datetime import date, datetime, timedelta
from math import isclose, isfinite

import requests
from bs4 import BeautifulSoup
from zoneinfo import ZoneInfo

from yahoo_japan import validated_quote
from edinet_delta import checked, dates
from history_v5 import FIELDS
from ten_year import (EXTRACTOR, annual_series, digest, display_json, earnings, market_metrics,
                      empty_market_snapshot, market_snapshot, operations, stage_periods)


def annual_docs(items):
    keys = ("docID", "periodStart", "periodEnd", "docTypeCode", "edinetCode", "secCode",
            "parentDocID", "withdrawalStatus", "disclosureStatus", "submitDateTime",
            "xbrlFlag", "docInfoEditStatus", "opeDateTime")
    return [{k: r.get(k) for k in keys} for r in items if str(r.get("docTypeCode")) in ("120", "130")]


def index_days(db, days, fetch, apply):
    index = db.collection("private_history_index")
    cached = {s.id: s.to_dict() for s in index.stream()}
    docs = []
    start = time.monotonic()
    for i, day in enumerate(days, 1):
        key = day.isoformat()
        record = cached.get(key)
        if not record or record["status"] == "failed":
            raw, error = fetch(key)
            if raw is None:
                if apply:
                    index.document(key).set({"status": "failed"})
                raise RuntimeError(f"EDINET day failed {key}")
            items = checked(day, raw)
            record = dict(status="ok" if items else "empty", hash=digest(items),
                          reports=annual_docs(items))
            if apply:
                index.document(key).set(record)
            time.sleep(0.3)
        docs.extend(record["reports"])
        if i % 100 == 0 or i == len(days):
            print(f"索引 {i}/{len(days)} {key} {time.monotonic()-start:.1f}s", flush=True)
    return docs


def name_key(name):
    value = "".join(unicodedata.normalize("NFKC", name or "").split())
    legal = r"(?:株式会社|有限会社|合同会社|\(株\)|\(有\))"
    return re.sub(f"^{legal}|{legal}$", "", value)


def resolve_mapping(db, code, mapping, filers):
    if mapping.get(code):
        return mapping
    company = db.collection("companies").document(code).get().to_dict() or {}
    key = name_key(company.get("★企業名"))
    if not key or "名称不明" in key:
        raise ValueError("missing company name")
    matches = [(issuer, sec) for name, issuer, sec in filers if name_key(name) == key]
    if len(matches) != 1:
        raise ValueError(f"expected one normalized filer name match, got {len(matches)}")
    issuer, sec = matches[0]
    if sec or not re.fullmatch(r"E[0-9]{5}", issuer):
        raise ValueError(f"invalid issuer or conflicting security code: {issuer} {sec}")
    print(f"{code} 提出者名で採用 ★企業名の正規化完全一致1件 {key} 証券コード空欄 {issuer}")
    return {code: {issuer}}


def select(docs, code, mapping):
    issuers = mapping.get(code, ())
    if len(issuers) != 1:
        raise ValueError(f"expected one EDINET issuer for {code}, got {sorted(issuers)}")
    issuer, = issuers
    if not re.fullmatch(r"E[0-9]{5}", issuer):
        raise ValueError("issuer")
    selected = {}
    for r in docs:
        sec = (r.get("secCode") or "")[:4]
        if sec != code and r["edinetCode"] != issuer:
            continue
        doc = r.get("docID")
        if r["edinetCode"] != issuer or (sec and sec != code):
            raise ValueError(f"issuer mismatch: {doc} {sec} {r['edinetCode']}")
        if not doc or doc in selected:
            raise ValueError(f"missing or duplicate document requires review: {doc}")
        if str(r["withdrawalStatus"]) != "0" or str(r["disclosureStatus"]) not in ("0", "3"):
            raise ValueError(f"disclosure requires review: {doc}")
        selected[doc] = r

    # Retain the validated parent for sparse amendments.
    corrections = {}
    for doc, r in selected.items():
        if str(r["docTypeCode"]) == "120":
            if str(r["xbrlFlag"]) != "1":
                raise ValueError(f"missing annual XBRL: {doc}")
            continue
        parent = selected.get(r.get("parentDocID"))
        end = r.get("periodEnd") or (parent and parent["periodEnd"])
        if (str(r["docTypeCode"]) != "130" or not end
                or (parent and parent["periodEnd"] != end)):
            raise ValueError(f"correction requires review: {doc}")
        end = datetime.strptime(end, "%Y-%m-%d").date().isoformat()
        corrections.setdefault(end, []).append(r)

    annuals = [r for r in selected.values() if str(r["docTypeCode"]) == "120"]
    latest = max((r["periodEnd"] for r in annuals), default="")
    for end, amendments in corrections.items():
        originals = [r for r in annuals if r["periodEnd"] == end]
        amendment = amendments[0]
        if (len(amendments) != 1 or len(originals) != 1
                or amendment.get("parentDocID") != originals[0]["docID"]
                or str(amendment.get("xbrlFlag")) != "1"
                or amendment.get("periodStart") not in (None, "", originals[0]["periodStart"])):
            if end >= latest:
                raise ValueError(f"latest correction requires review: {end}")
            print(f"{code} 訂正対象 {end} のみ欠測")
            # Keep the dates for periods() without fetching the original.
            for original in originals:
                annuals.remove(original)
                annuals.append(dict(original, skipCorrection=True))
            continue
        annuals.remove(originals[0])
        annuals.append(dict(amendment, original=originals[0], periodStart=originals[0]["periodStart"], periodEnd=end))
    if not annuals:
        raise ValueError("no annual reports")
    return issuer, sorted(annuals, key=lambda r: r["periodEnd"], reverse=True)


def signature(code, reports):
    return digest([EXTRACTOR, code, reports])


def outputs(rows, market):
    if not market["close"] and market.get("status") != "empty":
        raise ValueError("empty market series")
    # Do not pool unlike standards or consolidation scopes in one statistic.
    comparable = [r for r in rows if (r["basis"], r["scope"]) == (rows[0]["basis"], rows[0]["scope"])]
    out = earnings(comparable) | operations(comparable) | market_metrics(comparable, market)
    out["年次系列_json"] = display_json(rows, market)
    if set(out) != set(FIELDS["ten_year"]):
        raise ValueError("ownership mismatch")
    return out


def publish(db, ref, previous, code, reports, rows, market):
    out = outputs(rows, market)
    batch = db.batch()
    counts = {end: len(values) for end, values in json.loads(out["年次系列_json"]).items()}
    rows = [row for row in rows if row["end"] in counts]
    if not rows:
        raise ValueError("no usable observations")
    saved = previous.to_dict() or {}
    versions = {p["version"] for p in saved.get("periods", [])}
    entries = [dict(end=r["end"], items=counts[r["end"]],
                    key="_".join(r[k] for k in ("start", "end", "scope", "basis")),
                    version=digest(dict(r, extractor=EXTRACTOR))) for r in rows]
    stage_periods(batch, ref, [r for r, p in zip(rows, entries) if p["version"] not in versions])
    mid = digest(market)
    if mid != saved.get("market"):
        batch.set(ref.collection("markets").document(mid), market)
    state = dict(code=code, reports=reports, market=mid, applied=signature(code, reports),
                 market_empty=market.get("status") == "empty",
                 revision=saved.get("revision", 0)+1, periods=entries)
    if previous.exists:
        batch.update(ref, state, option=db.write_option(last_update_time=previous.update_time))
    else:
        batch.create(ref, state)
    batch.update(db.collection("companies").document(code), out)
    batch.commit()


def load_saved_rows(ref, state, limit=None):
    """Read immutable annual observations, validating the manifest and versions."""
    rows = []
    for entry in state.get("periods", [])[:limit]:
        key = entry["key"]
        version = entry["version"]
        row = ref.collection("periods").document(key).collection("versions").document(version).get().to_dict()
        if not row or digest(row) != version or row.get("extractor") != EXTRACTOR:
            raise ValueError("invalid saved annual version")
        row = dict(row)
        row.pop("extractor")
        if (row["end"] != entry["end"]
                or "_".join(row[k] for k in ("start", "end", "scope", "basis")) != key):
            raise ValueError("invalid saved annual period")
        rows.append(row)
    if not rows or len({r["end"] for r in rows}) != len(rows):
        raise ValueError("missing or duplicate annual periods")
    return rows


def process(db, code, issuer, reports, download, prices, apply=False):
    ref = db.collection("private_history").document(issuer)
    previous = ref.get()
    saved = previous.to_dict() or {}
    if saved.get("code", code) != code:
        raise ValueError("issuer changed")
    if saved.get("reports") and saved["reports"][0]["periodEnd"] > reports[0]["periodEnd"]:
        raise ValueError("stale backfill")
    market = None
    if apply and saved.get("applied") == signature(code, reports):
        if saved.get("market_empty") is False:
            return "処理済み"
        # Pre-market_empty records also need inspection; a valid filing
        # signature proves nothing about the separate price snapshot.
        if saved.get("market_empty") is not True and saved.get("market"):
            mid = saved["market"]
            prior_market = ref.collection("markets").document(mid).get().to_dict()
            if not prior_market or digest(prior_market) != mid:
                raise ValueError("invalid saved market snapshot")
            if prior_market.get("close"):
                return "処理済み"
        market = prices(code)
        if not market.get("close"):
            raise ValueError("market history still unavailable")
        # Existing EDINET facts are immutable; don't download them again merely
        # because the price source recovered. A legacy state with no versions
        # may instead be rebuilt from the reports.
        rows = load_saved_rows(ref, saved) if saved.get("periods") else annual_series(reports, download)
    else:
        rows = annual_series(reports, download)
    if market is None:
        market = prices(code)
    if not any(r["facts"] for r in rows):
        raise ValueError("no observations")
    if apply:
        publish(db, ref, previous, code, reports, rows, market)
        return "保存"
    print(outputs(rows, market))
    return "試算"


SUFFIXES = (".T", ".N", ".S", ".F")
YAHOO_JP = "https://finance.yahoo.co.jp"
SPLIT_FACTORS = (1.5, 2, 3, 4, 5, 10, 100)


def yahoo_japan_token(html):
    # RSC embeds JSON with escaped quotes inside a JavaScript string.
    match = re.search(r'"jwtToken"\s*:\s*"([\w-]+\.[\w-]+\.[\w-]+)"',
                      html.replace("\\", ""))
    return match.group(1) if match else None


def inferred_splits(close, unadjusted):
    ratios = {}
    previous = None
    for day in sorted(close):
        adjustment = close[day] / unadjusted[day]
        if previous:
            # A 2-for-1 split changes the adjustment from 0.5 to 1.
            change = adjustment / previous
            for factor in SPLIT_FACTORS:
                if isclose(change, factor, rel_tol=0.001):
                    ratios[day] = factor
                    break
                if isclose(change, 1 / factor, rel_tol=0.001):
                    ratios[day] = 1 / factor
                    break
        previous = adjustment
    return ratios


def yahoo_japan_get(session, url, **kwargs):
    for delay in (1, 2, None):
        try:
            response = session.get(url, timeout=15, **kwargs)
        except (requests.Timeout, requests.ConnectionError):
            if delay is None:
                raise
        else:
            status = response.status_code
            if delay is None or not (status == 429 or 500 <= status < 600):
                response.raise_for_status()
                return response
        time.sleep(delay)


def _yahoo_japan_price(cell):
    value = cell["value"] if isinstance(cell, dict) else cell
    return float(str(value).replace(",", ""))


def yahoo_japan_snapshot(symbol, as_of):
    end = date.fromisoformat(as_of)
    start = end - timedelta(days=3653 + 14)
    params = dict(code=symbol, fromDate=start.strftime("%Y%m%d"),
                  toDate=end.strftime("%Y%m%d"), timeFrameId="d", page=1)
    close, raw = {}, {}
    with requests.Session() as session:
        session.headers["User-Agent"] = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
        page = yahoo_japan_get(session, f"{YAHOO_JP}/quote/{symbol}/history")
        token = yahoo_japan_token(page.text)
        if not token:
            return None
        while True:
            response = yahoo_japan_get(
                session, YAHOO_JP + "/bff-quote-stocks/v1/ajax/history/price",
                headers={"x-jwt-token": token}, params=params)
            data = response.json()["response"]
            rows = data["history"]["histories"]
            if not rows:
                return None
            for row in rows:
                try:
                    day = row["date"]
                    if not start <= date.fromisoformat(day) <= end:
                        continue
                    price, adjusted = (_yahoo_japan_price(row["values"][i]) for i in (3, 5))
                except (KeyError, IndexError, TypeError, ValueError):
                    continue
                if all(isfinite(p) and p > 0 for p in (price, adjusted)):
                    raw[day], close[day] = price, adjusted
            if not data["pager"]["hasNext"]:
                break
            if params["page"] >= 200:  # More than ten years even at 20 calendar days/page.
                return None
            params = dict(params, page=params["page"] + 1)
            time.sleep(0.3)
        if not close:
            return None
        shares = None
        try:
            quote_page = yahoo_japan_get(session, f"{YAHOO_JP}/quote/{symbol}")
            quote = validated_quote(BeautifulSoup(quote_page.text, "html.parser"), symbol)
            if quote:
                shares = quote[2]
        except Exception:
            # Current share data is optional even when the quote page fails.
            pass
    ratios = inferred_splits(close, raw)
    return dict(as_of=as_of, status="ok", source=f"Yahoo!ファイナンス日本 時系列 ({symbol})",
                close=close, unadjusted=raw, splits=list(ratios), split_ratios=ratios, shares=shares)


def backfill_market(code, as_of, ticker_factory):
    for suffix in SUFFIXES:
        symbol = code + suffix
        try:
            market = market_snapshot(ticker_factory(symbol), as_of,
                                     allow_empty=True, require_jpy=True)
        except Exception as exc:
            print(f"{symbol} 株価取得失敗: {type(exc).__name__} {exc}")
            continue
        if market["close"]:
            market["source"] += f" ({symbol})"
            return market
    for suffix in SUFFIXES:
        symbol = code + suffix
        try:
            market = yahoo_japan_snapshot(symbol, as_of)
        except Exception as exc:
            print(f"{symbol} Yahoo Japan 株価取得失敗: {type(exc).__name__}")
            continue
        if market:
            return market
    return empty_market_snapshot(as_of)


def main():
    import firebase_master_test as app
    apply = os.getenv("APPLY") == "true"
    codes = os.environ["CODES"].upper().split(",")
    if not all(re.fullmatch(r"[0-9]{3}[0-9A-Z]", c) for c in codes):
        raise ValueError("codes")
    today = datetime.now(ZoneInfo("Asia/Tokyo")).date()
    db = app.initialize_firebase()
    filers = []
    mapping = app.load_edinet_code_map(filer_rows=filers)
    if not mapping or not app.EDINET_API_KEY:
        raise RuntimeError("mapping or API key unavailable")
    docs = index_days(db, dates(today-timedelta(days=3650), today-timedelta(days=1)),
                      app.fetch_edinet_day_json, apply)
    failures = []
    streak = saved = existing = previews = 0
    for i, code in enumerate(codes, 1):
        start = time.monotonic()
        try:
            issuer, reports = select(docs, code, resolve_mapping(db, code, mapping, filers))
            status = process(db, code, issuer, reports, app.download_edinet_zip,
                             lambda c: backfill_market(c, today.isoformat(), app.yf.Ticker), apply)
            streak = 0
            saved += status == "保存"
            existing += status == "処理済み"
            previews += status == "試算"
        except Exception as exc:
            streak = streak + 1 if quota.exhausted(exc) else 0
            failures.append(code)
            status = f"保留 {type(exc).__name__}: {' '.join(str(exc).splitlines())}"
        print(f"{i}/{len(codes)} {code} {status} {time.monotonic()-start:.1f}s", flush=True)
        if streak >= quota.LIMIT:
            quota.summary(f"[枠切れ停止] {quota.REASON} {streak}社連続 "
                          f"保存済み={saved + existing} (新規保存={saved} 処理済み={existing}) "
                          f"試算={previews} 保留={len(failures)} 未試行={len(codes)-i}")
            break
    if failures:
        raise RuntimeError(f"要再確認 {failures}")


if __name__ == "__main__":
    main()
