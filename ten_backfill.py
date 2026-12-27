"""Manual, bounded EDINET backfill. No scheduled entry point."""
import os
import re
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from edinet_delta import checked, dates
from history_v5 import FIELDS
from ten_year import (EXTRACTOR, annual_series, digest, display_json, earnings, market_metrics,
                      market_snapshot, operations, stage_periods)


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

    # A correction can be partial. Never use the original or bridge a corrected period.
    cutoff = ""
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
        cutoff = max(cutoff, datetime.strptime(end, "%Y-%m-%d").date().isoformat())
    if cutoff:
        print(f"{code} 訂正対象 {cutoff} 以前を除外")
        selected = {k: r for k, r in selected.items()
                    if str(r["docTypeCode"]) == "120" and r["periodEnd"] > cutoff}
        if not selected:
            raise ValueError(f"latest correction requires review: {cutoff}")
    if not selected:
        raise ValueError("no annual reports")
    return issuer, sorted(selected.values(), key=lambda r: r["periodEnd"], reverse=True)


def signature(code, reports):
    return digest([EXTRACTOR, code, reports])


def outputs(rows, market):
    if not market["close"]:
        raise ValueError("empty market series")
    out = earnings(rows) | operations(rows) | market_metrics(rows, market)
    out["年次系列_json"] = display_json(rows, market)
    if set(out) != set(FIELDS["ten_year"]):
        raise ValueError("ownership mismatch")
    return out


def publish(db, ref, previous, code, reports, rows, market):
    out = outputs(rows, market)
    batch = db.batch()
    stage_periods(batch, ref, rows)
    mid = digest(market)
    batch.set(ref.collection("markets").document(mid), market)
    state = dict(code=code, reports=reports, market=mid, applied=signature(code, reports),
                 revision=(previous.to_dict() or {}).get("revision", 0)+1,
                 periods=[dict(end=r["end"], key="_".join(r[k] for k in ("start", "end", "scope", "basis")),
                               version=digest(dict(r, extractor=EXTRACTOR))) for r in rows])
    if previous.exists:
        batch.update(ref, state, option=db.write_option(last_update_time=previous.update_time))
    else:
        batch.create(ref, state)
    batch.update(db.collection("companies").document(code), out)
    batch.commit()


def process(db, code, issuer, reports, download, prices, apply=False):
    ref = db.collection("private_history").document(issuer)
    previous = ref.get()
    saved = previous.to_dict() or {}
    if saved.get("code", code) != code:
        raise ValueError("issuer changed")
    if saved.get("reports") and saved["reports"][0]["periodEnd"] > reports[0]["periodEnd"]:
        raise ValueError("stale backfill")
    if apply and saved.get("applied") == signature(code, reports):
        return "処理済み"
    rows = annual_series(reports, download)
    market = prices(code)
    if not market["close"] or not any(r["facts"] for r in rows):
        raise ValueError("no observations")
    if apply:
        publish(db, ref, previous, code, reports, rows, market)
        return "保存"
    print(outputs(rows, market))
    return "試算"


def main():
    import firebase_master_test as app
    apply = os.getenv("APPLY") == "true"
    codes = os.environ["CODES"].upper().split(",")
    if not all(re.fullmatch(r"[0-9]{3}[0-9A-Z]", c) for c in codes):
        raise ValueError("codes")
    today = datetime.now(ZoneInfo("Asia/Tokyo")).date()
    db = app.initialize_firebase()
    mapping = app.load_edinet_code_map()
    if not mapping or not app.EDINET_API_KEY:
        raise RuntimeError("mapping or API key unavailable")
    docs = index_days(db, dates(today-timedelta(days=3650), today-timedelta(days=1)),
                      app.fetch_edinet_day_json, apply)
    failures = []
    for i, code in enumerate(codes, 1):
        start = time.monotonic()
        try:
            issuer, reports = select(docs, code, mapping)
            status = process(db, code, issuer, reports, app.download_edinet_zip,
                             lambda c: market_snapshot(app.yf.Ticker(c+".T"), today.isoformat()), apply)
        except Exception as exc:
            failures.append(code)
            status = f"保留 {type(exc).__name__}: {' '.join(str(exc).splitlines())}"
        print(f"{i}/{len(codes)} {code} {status} {time.monotonic()-start:.1f}s", flush=True)
    if failures:
        raise RuntimeError(f"要再確認 {failures}")


if __name__ == "__main__":
    main()
