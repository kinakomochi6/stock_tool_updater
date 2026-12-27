"""PR-D snapshot consumer. Only an unambiguous single new annual is automatic."""
from collections import defaultdict
from datetime import datetime
import os
from zoneinfo import ZoneInfo

from ten_backfill import annual_docs, market_snapshot, publish, select
from ten_year import EXTRACTOR, collect, digest, periods, statements


def extension(old, events, code, issuer):
    known = {r["docID"]: r for r in old}
    additions = {}
    for item in events:
        doc = item["docID"]
        if doc in known:
            if item != known[doc]:
                raise ValueError("changed report")
        else:
            additions[doc] = item
    if not additions:
        return None
    if len(additions) != 1:
        raise ValueError("multiple events")
    new, = additions.values()
    select([new], code, {code: {issuer}})
    joined = [new, *old]
    _, chain = periods(joined)
    if chain[:2] != joined[:2]:
        raise ValueError("not a contiguous new period")
    return joined


def extend_rows(previous, reports, download):
    latest, = collect(reports[:1], download, statements)
    if not latest["facts"]:
        raise ValueError("empty annual")
    if not previous or any(latest[k] != previous[0][k] for k in ("basis", "scope")):
        raise ValueError("incompatible history")
    rows = [latest, *previous[:9]]
    if [r["end"] for r in rows] != [r["end"] for r in periods(reports)[0]]:
        raise ValueError("history gap")
    return rows


def maintain(db, events, download, prices):
    grouped = defaultdict(list)
    for r in events:
        grouped[r["edinetCode"]].append(r)
    failures = []
    for snap in list(db.collection("private_history").stream()):
        issuer = snap.id
        if issuer not in grouped:
            continue
        state = snap.to_dict()
        code = state["code"]
        ref = snap.reference
        try:
            reports = extension(state["reports"], grouped[issuer], code, issuer)
            if not reports:
                continue
            previous = []
            for entry in state["periods"][:9]:
                period = ref.collection("periods").document(entry["key"])
                version = period.collection("versions").document(entry["version"]).get().to_dict()
                if digest(version) != entry["version"]:
                    raise ValueError("invalid version")
                if version.pop("extractor", None) != EXTRACTOR:
                    raise ValueError("backfill required for old extractor")
                previous.append(version)
            rows = extend_rows(previous, reports, download)
            publish(db, ref, snap, code, reports, rows, prices(code))
        except ValueError as exc:
            work = digest([state["revision"], grouped[issuer]])
            ref.collection("pending").document(work).set(
                dict(events=grouped[issuer], revision=state["revision"], reason=str(exc)))
            failures.append(code)
    if failures:
        raise RuntimeError(f"十年系列保留 {failures}")


def main():
    if os.getenv("TEN_YEAR_MAINTENANCE") != "true":
        return
    import firebase_master_test as app
    days, invalid = app._load_snapshot_days("snapshot")
    if invalid or len(days) != 366 or (max(days)-min(days)).days != 365:
        raise RuntimeError("incomplete snapshot")
    events = annual_docs(r for day in sorted(days) for r in days[day])
    today = datetime.now(ZoneInfo("Asia/Tokyo")).date().isoformat()
    maintain(app.initialize_firebase(), events, app.download_edinet_zip,
             lambda c: market_snapshot(app.yf.Ticker(c+".T"), today))


if __name__ == "__main__":
    main()
