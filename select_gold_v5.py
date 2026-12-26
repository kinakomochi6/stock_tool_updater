"""Offline candidate selection only. No exposure or group independence assumed."""
import json
import sys
from collections import Counter
from pathlib import Path

from gold_v5 import key, validate

SEED = "VL-20261226"


def floor_ratio(d):
    # Sampling proxy only, in 億円.
    bs = d.get("B/S_分析分類")
    if not bs or d.get("B/S_検証状態") != "verified" or not d.get("★資産合計"):
        return None
    assets = 0
    for name, value in bs.items():
        if name in {"流動_現金及び預金", "流動_有価証券", "投資_投資有価証券",
                    "流動_貸倒引当金", "投資_貸倒引当金"}:
            assets += value
        elif name == "流動_棚卸資産":
            assets += value * .5
        elif name.startswith("流動_") and name != "流動_その他流動資産":
            assets += value * .8
        elif name.startswith(("流動_", "有形_", "無形_", "投資_")):
            assets += value * .15
    assets -= d["★負債合計"] + bs.get("純資_非支配株主持分", 0)
    market = d.get("不動産_時価_億", 0)
    book = d.get("不動産_簿価_億", 0)
    if market > 0:
        assets += market - .15 * book - .3 * (market - book)
    return assets / max(1, .05 * d["★資産合計"])


def candidate(code, d):
    bs = d.get("B/S_検証状態", "none")
    re = d.get("不動産_検証状態", "none")
    doc = d.get("B/S_検証書類", "")
    tags = []
    if bs == "quarantined":
        tags.append(d["B/S_検証理由"][0].split(":")[0])
    for field in ("不動産", "有価証券"):
        if d.get(field + "_検証状態") == "quarantined":
            tags.append(field + "隔離")
    ratio = floor_ratio(d)
    if ratio is not None and .95 <= ratio <= 1.05:
        tags.append("フロア直下" if ratio < 1 else "フロア直上")
    return dict(code=code, issuer=code, name=d.get("★企業名") or d.get("企業名"),
                stratum=(d["★市場区分"], bs, re), tags=tags,
                gaap=next((g for g in ("IFRS", "J-GAAP", "US-GAAP") if g in doc), "不明"),
                industry=d.get("★業種", "不明"), unit="億円（保存値）",
                missing=not d.get("B/S_分析分類"), correction="訂正" in doc if doc else None)


def choose(pool, required=()):
    counts = Counter()
    chosen = []
    dims = "gaap industry unit missing correction".split()

    def rank(r):
        return (counts[r["stratum"]], sum(counts[k, r[k]] for k in dims),
                key(r["issuer"], SEED))

    def take(row, reason):
        pool.remove(row)
        chosen.append(dict(row, reason=reason))
        counts[row["stratum"]] += 1
        counts.update((k, row[k]) for k in dims)

    for row in required:
        take(row, "過去の異常例")
    tags = sorted({t for r in pool for t in r["tags"]})
    for tag in tags:
        if not any(tag in r["tags"] for r in chosen):
            take(min((r for r in pool if tag in r["tags"]), key=rank), tag)
    if len(chosen) > 60:
        raise ValueError("too many mandatory cases")
    while len(chosen) < 60:
        take(min(pool, key=rank), "交差層と補助軸の均衡")
    return chosen


def select(data, history, survey):
    rows = [candidate(code, d) for code, d in sorted(data.items())]
    validate(rows)
    if not history or not history <= data.keys() or len(rows) < 120:
        raise ValueError("check historical examples and population")
    pool = [r for r in rows if r["code"] not in history | survey]
    if len(pool) < 60:
        raise ValueError("insufficient freeze candidates")
    frozen = choose(pool)
    reserved = {r["code"] for r in frozen}
    dev = choose([r for r in rows if r["code"] not in reserved],
                 [r for r in rows if r["code"] in history])
    return dict(development=dev, frozen_candidates=frozen)


if __name__ == "__main__":
    data, history, survey = [json.loads(Path(p).read_text(encoding="utf8")) for p in sys.argv[1:]]
    print(json.dumps(select(data, set(history), {r["code"] for r in survey}),
                     ensure_ascii=False, indent=2))
