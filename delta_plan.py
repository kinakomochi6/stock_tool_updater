"""差分キューの計算（差分化 PR-C）。

台帳（private_registry の記録）と現在の書類選択から、今回処理すべき
会社と対象（bs / note）を決める。判定は edinet_delta.job を使い、
署名は registry.py の bs_signature / note_signature と一致させる
（証拠 dict の形を揃えることが前提）。
"""
import datetime as dt

from edinet_delta import job
from registry import bs_evidence, note_evidence  # noqa: F401  (再エクスポート)


def _ledger_part(raw):
    part = dict(raw or {})
    retry_at = part.get("retry_at")
    if isinstance(retry_at, str):
        try:
            part["retry_at"] = dt.datetime.fromisoformat(retry_at)
        except ValueError:
            part["retry_at"] = None
    return part


def compute_delta_queue(codes, selections, registry_docs, versions, now,
                        parts=("bs", "note"), *, events_by_code=None):
    """処理が必要な会社だけを返す。

    selections: {code: {"bs": evidence|None, "note": evidence|None}}
    registry_docs: {code: 台帳ドキュメント}
    戻り値: {code: {"tasks": {part: {...}}, "regate": bool}}
    """
    queue = {}
    deferred = {}
    for code in codes:
        sel = selections.get(code) or {}
        selected = {p: sel.get(p) for p in ("bs", "note")}
        doc = registry_docs.get(code) or {}
        ledger = {p: _ledger_part(doc.get(p)) for p in ("bs", "note")}
        result = job(code, selected, ledger, versions,
                     ({"bs": [], "note": []} if events_by_code is None
                      else events_by_code[code]), now)
        tasks = {}
        for part, task in result["tasks"].items():
            if part not in parts:
                continue
            if task["action"] == "defer":
                deferred.setdefault(code, {})[part] = task
                continue
            tasks[part] = task
        if tasks:
            queue[code] = {
                "tasks": tasks,
                "regate": any(
                    t["action"] != "defer" for t in tasks.values()
                ),
            }
    return queue, deferred
