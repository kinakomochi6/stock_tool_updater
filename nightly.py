"""Scheduled EDINET snapshot, immutable work plan and post-write audit."""
import datetime as dt
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path
from zoneinfo import ZoneInfo

import quota
import registry
from edinet_delta import checked, fingerprint


def output(**values):
    print(json.dumps(values))
    if os.getenv("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as stream:
            for key, value in values.items():
                print(f"{key}={value}", file=stream)


def weekly_mode(today, event, enabled):
    sunday = event == "schedule" and today.weekday() == 6
    return sunday, sunday and enabled != "false"


def compare_window(previous, current):
    overlap = previous.keys() & current.keys()
    return dict(baseline=bool(previous), compared=len(overlap),
                changed=sorted(day for day in overlap if previous[day] != current[day]),
                new_days=sorted(current.keys() - previous.keys()))


def index(fetch, today, directory):
    hashes = {}
    directory.mkdir()
    for offset in range(1, 367):
        day = today - dt.timedelta(days=offset)
        raw, error = fetch(day.isoformat())
        if raw is None:
            raise RuntimeError(f"EDINET {day}: {error}")
        hashes[day.isoformat()] = fingerprint(checked(day, raw))
        (directory / f"{day}.json").write_text(json.dumps(raw, ensure_ascii=False))
        time.sleep(0.3)
    return hashes


def snapshot_id(searcher):
    days = searcher.v5_days
    if len(days) != 366 or (max(days) - min(days)).days != 365:
        raise ValueError("incomplete EDINET window")
    return fingerprint({d.isoformat(): fingerprint(rows) for d, rows in days.items()})


def save_plan(path, companies, mapping, searcher, selections, ledger, versions, queue, deferred):
    expected = {}
    for code, selected in selections.items():
        expected[code] = {
            "bs": registry.bs_signature(code, selected["bs"], versions["bs"]),
            "note": registry.note_signature(code, selected["note"], versions["note"]),
            "revision": ledger.get(code, {}).get("revision", 0),
        }
    weekly_full = os.getenv("WEEKLY_FULL") == "true"
    work = sorted(selections if weekly_full else queue)
    plan = dict(run=os.environ["GITHUB_RUN_ID"], snapshot=snapshot_id(searcher),
                companies=companies, mapping={k: sorted(v) for k, v in mapping.items()},
                expected=expected, queue=queue, deferred=deferred, work=work,
                weekly_full=weekly_full)
    Path(path).write_text(json.dumps(plan, ensure_ascii=False))
    output(count=len(work), queued=len(queue), skipped=len(expected)-len(work))


def load_plan(path):
    plan = json.loads(Path(path).read_text())
    work = plan["work"]
    if (plan["run"] != os.environ["GITHUB_RUN_ID"] or not work
            or work != sorted(plan["expected"] if plan["weekly_full"] else plan["queue"])
            or plan["expected"].keys() != plan["companies"].keys()
            or not set(plan["queue"]) <= plan["companies"].keys()
            or any(plan["companies"][c]["code"] != c for c in work)):
        raise ValueError("invalid nightly work plan")
    return plan


def save_quota(plan, shard, total, errors, remaining, stopped, *, startup_failure=False):
    data = dict(run=plan["run"], shard=shard, total=total, errors=errors,
                remaining=remaining, stopped=stopped)
    if startup_failure:
        # 起動時の429は銘柄の連続失敗ではなく、全シャード未試行。
        data["startup_failure"] = True
    Path(f"quota-{shard}.json").write_text(json.dumps(data))


def shard_codes(plan, shard, total):
    n = len(plan["work"])
    return plan["work"][n*shard//total:n*(shard+1)//total]


def skip_after_stop(plan, shard, total):
    for path in Path("prior-writes").glob("quota-*.json"):
        prior = json.loads(path.read_text())
        if (prior["run"] == plan["run"] and prior["total"] == total
                and prior["shard"] != shard and prior["stopped"]):
            codes = shard_codes(plan, shard, total)
            save_quota(plan, shard, total, [], codes, False)
            quota.summary(f"[枠切れ停止] {quota.REASON} 先行シャード停止 "
                          f"処理済み=0 未処理={len(codes)} 未試行={len(codes)}")
            return True
    return False


def reconcile(plan, ledger, receipts, writes, reports=()):
    errors, remaining = set(), set()
    stopped = []
    for report in reports:
        shard, total = report["shard"], report["total"]
        if not 0 <= shard < total:
            raise ValueError("invalid quota shard")
        codes = shard_codes(plan, shard, total)
        tail = report["remaining"]
        attempted = codes[:len(codes)-len(tail)]
        failed = report["errors"]
        startup_failure = report.get("startup_failure", False)
        if (report["run"] != plan["run"]
                or attempted + tail != codes or not set(failed) <= set(attempted)
                or type(startup_failure) is not bool
                or (startup_failure and (not report["stopped"] or attempted or failed))
                or (tail and not report["stopped"] and (attempted or not any(
                    r["stopped"] and r["total"] == total for r in reports)))
                or (report["stopped"] and not startup_failure
                    and (len(failed) < quota.LIMIT
                         or failed[-quota.LIMIT:] != attempted[-quota.LIMIT:]))):
            raise ValueError("invalid quota report")
        errors.update(failed)
        remaining.update(tail)
        if report["stopped"]:
            stopped.append(shard)
    # A post-transaction history write can fail after a valid receipt.
    carry = remaining | (errors - receipts)
    work = set(plan["work"])
    counts = Counter(writes)
    missed = work - receipts - carry
    mismatch = (receipts | set(counts)) - work
    duplicate = {c for c, n in counts.items() if n > 1}
    quarantined, retries = set(), set()
    for code, expected in plan["expected"].items():
        doc = ledger.get(code, {})
        active = code in work
        change = doc.get("revision", 0) - expected["revision"]
        if change > 1:
            duplicate.add(code)
        if code in carry:
            if change or doc.get("runId") == plan["run"] or (
                    code in remaining and (code in receipts or code in counts)):
                mismatch.add(code)
            continue
        if change != int(active) or (doc.get("runId") == plan["run"]) != active:
            mismatch.add(code)
        for part in ("bs", "note"):
            data = doc.get(part, {})
            if active:
                if data.get("state") == "quarantined":
                    quarantined.add(code)
                if data.get("attempts", 0):
                    retries.add(code)
                if data.get("attempted") != expected[part]:
                    mismatch.add(code)
                if data.get("state") == "error" or code not in counts:
                    missed.add(code)
                if data.get("attempts", 0):
                    continue
            elif part in plan["deferred"].get(code, {}):
                if data.get("attempted") != expected[part] or not data.get("retry_at"):
                    mismatch.add(code)
                continue
            if data.get("applied") != expected[part]:
                (mismatch if active else missed).add(code)
    failed = (missed | mismatch | duplicate) & plan["expected"].keys()
    return dict(queued=len(plan["queue"]), planned=len(work),
                processed=len(work & receipts & set(counts)),
                stop_reason=quota.REASON if stopped else None, stopped_shards=sorted(stopped),
                unprocessed=len(carry), carry_over=sorted(carry), unattempted=len(remaining),
                # quotaレポートの有無にかかわらず、書込ログだけあり
                # 完了receiptのない銘柄は部分書込として可視化する。
                partial_writes=sorted((work & counts.keys()) - receipts),
                skipped=len(plan["expected"])-len(work),
                quarantined=len(quarantined), retry=len(retries),
                registry_matched=len(plan["expected"]) - len(failed),
                missed=sorted(missed), mismatch=sorted(mismatch), duplicate=sorted(duplicate))


def audit(db):
    plan = load_plan("plan.json")
    ledger = {s.id: s.to_dict() for s in db.collection(registry.REGISTRY_COLLECTION).stream()}
    ref = db.collection(registry.RUNS_COLLECTION).document(plan["run"])
    receipts = {s.id for s in ref.collection("receipts").stream() if s.to_dict().get("complete")}
    writes = [code for path in Path("writes").glob("*.txt")
              for code in path.read_text().splitlines()]
    reports = [json.loads(path.read_text()) for path in Path("writes").glob("quota-*.json")]
    report = reconcile(plan, ledger, receipts, writes, reports)
    if report["unprocessed"]:
        quota.summary(f'未処理（次回引き継ぎ） {report["unprocessed"]}社 / {quota.REASON}')
    print(json.dumps(report))
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as stream:
        print("~~~json", json.dumps(report, indent=2), "~~~", sep="\n", file=stream)
    if any(report[k] for k in ("missed", "mismatch", "duplicate")):
        raise RuntimeError("nightly registry reconciliation failed")


if __name__ == "__main__":
    import firebase_master_test as app

    if sys.argv[1] == "index":
        today = dt.datetime.now(ZoneInfo("Asia/Tokyo")).date()
        weekly, full = weekly_mode(today, os.environ["GITHUB_EVENT_NAME"],
                                   os.getenv("WEEKLY_FULL_ENABLED"))
        hashes = index(app.fetch_edinet_day_json, today, Path("snapshot"))
        if weekly:
            path = Path("weekly-hashes.json")
            previous = json.loads(path.read_text()) if path.exists() else {}
            report = compare_window(previous, hashes)
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as stream:
                print("Weekly EDINET comparison", json.dumps(report), sep="\n", file=stream)
            if not report["compared"]:
                print("::warning::No overlapping weekly baseline. Checking registry only.")
            path.write_text(json.dumps(hashes))
        output(weekly=str(weekly).lower(), full=str(full).lower())
    elif sys.argv[1] == "audit":
        audit(app.initialize_firebase())
    else:
        raise ValueError("unknown stage")
