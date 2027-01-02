"""Offline development-set comparison. No network or Firestore access."""
import argparse
from collections import Counter
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import firebase_master_test as current


FIELDS = ("★資産合計", "★負債合計", "★純資産合計", "B/S_検証状態",
          "B/S_検証書類", "B/S_未分類残差_億", "株価", "時価総額_億")


def replay(app, code, saved, searcher=None, archives=None):
    result = {key: saved.get(key) for key in FIELDS}
    summary = {key: saved[key] for key in app.DISPLAY_ORDER if key in saved}
    # Stored section subtotals and the original warning list are unavailable.
    # Recheck only the accounting identity and absolute residuals for the
    # same document. Never pair a quarantined attempt with last-good values.
    if (saved.get("B/S_検証状態") in ("verified", "partial")
            and saved.get("B/S_正常更新書類")
            and saved["B/S_正常更新書類"] == saved.get("B/S_検証書類")):
        totals = {key: round(saved[field] * 1e8) for key, field in
                  zip(("Assets", "Liabilities", "NetAssets"), FIELDS[:3])}
        gaps = {key: {"delta_from_reported": round(value * 1e8)}
                for key, value in saved["B/S_未分類残差_億"].items()}
        result["limited_quality"] = app.evaluate_bs_quality(totals, gaps)
    if searcher is not None:
        doc_id, description, _ = searcher.find_best_bs_doc(code)
        result["selection"] = [doc_id, description]
        if doc_id and archives is not None:
            payload = (archives / f"{doc_id}.zip").read_bytes()
            raw, totals, _, _, diagnostics = app.analyze_bs_xbrl(
                doc_id, zip_bytes=payload, include_quality=True, raise_on_error=True
            )
            summary = {k: round(v / 1e8, 3) for k, v in raw.items()}
            result["quality"] = diagnostics["quality"]
            result["totals"] = totals
    result["detail"] = summary
    if "quality" in result:
        result["analysis"] = {k: round(v / 1e8, 3)
                              for k, v in app.aggregate_analysis_bs(raw).items()}
    else:
        result["analysis"] = app.aggregate_analysis_bs(summary) if summary else None
    return result


def replay_quotes(app, directory, code):
    """Exercise the no-ticker path against archived responses only."""
    def get(url, **kwargs):
        file = directory / url.rsplit("/", 1)[1]
        if not file.is_file():
            return SimpleNamespace(status_code=404, text="")
        return SimpleNamespace(status_code=200, text=file.read_text())

    with patch.object(app.requests, "get", get), patch.object(
        app, "get_valid_ticker_and_price", return_value=(None, 0)
    ):
        result = app.get_financial_data(code)
    return {k: result[k] for k in ("株価", "時価総額_億")}


def diagnose(searcher, population):
    """Report document families and IDs only for the original problem groups."""
    groups = {}
    for code, saved in population.items():
        state = saved.get("B/S_検証状態")
        reason = (saved.get("B/S_検証理由") or [""])[0]
        if state in ("partial", None):
            group = state or "unknown"
        elif state == "quarantined" and not reason.startswith("TOKYO PRO"):
            group = reason.split(":")[0]
        else:
            continue
        rows = searcher._exclude_withdrawn(searcher._candidates_for_code(code))
        doc, description, _, selected = searcher._bs_pick(code)
        groups.setdefault(group, {})[code] = dict(
            matched_types=sorted(set(rows.docTypeCode)), selected=doc,
            description=description, period=selected.get("periodEnd") if selected else None,
            kind=selected["docTypeCode"] if selected else None,
        )
    return groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("population", type=Path)
    parser.add_argument("--sources", type=Path, help="directory with index/ and mapping.json")
    parser.add_argument("--archives", type=Path, help="directory with DOCID.zip for each selection")
    parser.add_argument("--quotes", type=Path, help="HTML files named CODE or CODE.T etc.")
    parser.add_argument("--diagnosis", type=Path, help="write selection diagnostics for held issuers")
    args = parser.parse_args()
    if (args.archives or args.diagnosis) and not args.sources:
        parser.error("archives and diagnosis require --sources")
    spec = importlib.util.spec_from_file_location("baseline", args.baseline)
    baseline = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(baseline)
    gold = json.loads(Path("briefing/gold.json").read_text())["development"]
    codes = [item["code"] for item in gold]
    if len(codes) != 60 or len(set(codes)) != 60:
        raise ValueError("expected 60 unique development issuers")
    population = json.loads(args.population.read_text())
    runs = []
    for app in (baseline, current):
        searcher = None
        if args.sources:
            mapping = json.loads((args.sources / "mapping.json").read_text())
            searcher = app.build_searcher_from_snapshot(args.sources / "index", mapping)
        if args.diagnosis and app is current:
            args.diagnosis.write_text(json.dumps(diagnose(searcher, population), ensure_ascii=False,
                                                 indent=2, default=str))
        runs.append({c: replay(app, c, population[c], searcher, args.archives) for c in codes})
        if args.quotes:
            for code in codes:
                if any(args.quotes.glob(f"{code}.*")) or (args.quotes / code).is_file():
                    runs[-1][code]["fallback"] = replay_quotes(app, args.quotes, code)
    before, after = runs
    changes = {}
    for code in codes:
        left, right = before[code], after[code]
        if left != right:
            changes[code] = {k: [left.get(k), right.get(k)] for k in left.keys() | right.keys()
                             if k not in left or k not in right or left[k] != right[k]}
    print(json.dumps(dict(mode="archives" if args.archives else "index" if args.sources else "saved",
                          states=dict(Counter(str(v["B/S_検証状態"]) for v in after.values())),
                          limited_checks=sum("limited_quality" in v for v in after.values()),
                          selected=sum(bool(v.get("selection", [None])[0]) for v in after.values()),
                          quotes=sum("fallback" in v for v in after.values()),
                          with_detail=sum(bool(v["detail"]) for v in after.values()),
                          changes=changes), ensure_ascii=False, indent=2))
    return int(bool(changes))


if __name__ == "__main__":
    raise SystemExit(main())
