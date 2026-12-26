"""会社台帳（private_registry）への記録。差分化 PR-B。

公開 companies とは別のコレクションに、会社ごとの「選択した書類・
試行した署名・適用した署名・状態」を記録する。本番の公開値の
書き込み経路は変更しない。台帳の書き込みはトランザクションで
リビジョン検査と冪等性（work_id）を担保する。記録の失敗は
呼び出し側で隔離され、本処理を止めない。
"""
import datetime as dt

from edinet_delta import fingerprint

REGISTRY_COLLECTION = "private_registry"
RUNS_COLLECTION = "private_runs"
STATE_COLLECTION = "private_state"
STATE_DOC = "edinet"


def bs_evidence(doc_id, period_end):
    """B/S の選択証拠。書類が無い場合は None（job() の入力と揃える）。"""
    if not doc_id:
        return None
    return {"doc": doc_id, "period_end": period_end or ""}


def note_evidence(doc_id):
    """注記側の選択証拠。書類が無い場合は None。"""
    if not doc_id:
        return None
    return {"doc": doc_id}


def bs_signature(code, evidence, version, events=()):
    """B/S 側の署名。選択証拠・解析版・関連イベントで決まる。"""
    return fingerprint(
        [code, "bs", evidence, version,
         sorted(fingerprint(e) for e in events)]
    )


def note_signature(code, evidence, version, events=()):
    """注記（不動産・有価証券）側の署名。"""
    return fingerprint(
        [code, "note", evidence, version,
         sorted(fingerprint(e) for e in events)]
    )


def next_retry_delay(attempts):
    """未完了の再試行間隔。1回目は次回実行、以降は1日・3日・7日。"""
    if attempts <= 1:
        return None
    if attempts == 2:
        return dt.timedelta(days=1)
    if attempts == 3:
        return dt.timedelta(days=3)
    return dt.timedelta(days=7)


def build_part(*, selected, signature, state, applied, now, error=None,
               attempts=None, retry_at=None):
    """台帳の片側（bs / note）の記録を作る。

    applied が真のときだけ「適用した署名」を含める。含めない場合は
    merge 書き込みで前回の適用署名が保持される。
    """
    part = {
        "selected": selected,
        "attempted": signature,
        "state": state,
        "lastCheckedAt": now,
    }
    if applied:
        part["applied"] = signature
        part["appliedAt"] = now
    if error:
        part["lastError"] = str(error)[:300]
    if attempts is not None:
        part["attempts"] = attempts
        # retry_at は None の場合もキーごと書く（前回の予約を消すため）
        part["retry_at"] = retry_at
    return part


def build_company_record(*, run_id, bs_part=None, note_part=None,
                         history_applied=False, now=None):
    record = {"runId": run_id, "updatedAt": now}
    if bs_part is not None:
        record["bs"] = bs_part
    if note_part is not None:
        record["note"] = note_part
    if history_applied:
        record["history"] = {"appliedAt": now}
    return record


def _apply_registry_txn(txn, refs, *, code, record, run_id, epoch,
                        work_id, expected_revision):
    """トランザクション本体（commit_example.py の方式）。

    refs: {"control", "receipt", "registry"} の各参照。
    ネットワーク処理は含まない。戻り値は 'committed' / 'duplicate'。
    """
    control_ref, receipt_ref, registry_ref = (
        refs["control"], refs["receipt"], refs["registry"]
    )
    ctl = control_ref.get(transaction=txn).to_dict() or {}
    rec = receipt_ref.get(transaction=txn).to_dict() or {}
    prev = registry_ref.get(transaction=txn).to_dict() or {}
    if rec.get("work_id") == work_id and rec.get("complete") is True:
        return "duplicate"
    if ctl.get("activeRun") != run_id or ctl.get("epoch") != epoch:
        raise RuntimeError("stale_worker")
    if prev.get("revision", 0) != expected_revision:
        raise RuntimeError("revision_conflict")
    merged = dict(prev)
    for key, value in record.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    merged["revision"] = expected_revision + 1
    txn.set(registry_ref, merged)
    txn.set(receipt_ref, {"work_id": work_id, "complete": True, "epoch": epoch})
    return "committed"


def read_registry_revision(db, code):
    if db is None:
        return 0
    snap = db.collection(REGISTRY_COLLECTION).document(str(code)).get()
    data = snap.to_dict() or {}
    return int(data.get("revision", 0))


def record_company(db, code, record, *, run_id, epoch, work_id,
                   dry_run=False, transactional=None):
    """台帳へ1社分を記録する。dry_run 時は書き込まず内容を返す。"""
    if dry_run or db is None:
        return "dry_run"
    refs = {
        "control": db.collection(STATE_COLLECTION).document(STATE_DOC),
        "receipt": db.collection(RUNS_COLLECTION).document(run_id)
        .collection("receipts").document(str(code)),
        "registry": db.collection(REGISTRY_COLLECTION).document(str(code)),
    }
    expected = read_registry_revision(db, code)

    def _run(txn):
        return _apply_registry_txn(
            txn, refs, code=str(code), record=record, run_id=run_id,
            epoch=epoch, work_id=work_id, expected_revision=expected,
        )

    result = None
    if transactional is not None:
        result = transactional(_run)(db.transaction())
    else:
        result = _run(db.transaction())
    # 実行単位の記録（計画と結果の履歴）も残す
    db.collection(RUNS_COLLECTION).document(run_id) \
        .collection("issuers").document(str(code)).set(record, merge=True)
    return result


def touch_run_state(db, *, run_id, epoch, now, dry_run=False):
    """実行開始時に制御ドキュメントへ activeRun / epoch を記録する。"""
    if dry_run or db is None:
        return "dry_run"
    db.collection(STATE_COLLECTION).document(STATE_DOC).set(
        {"activeRun": run_id, "epoch": epoch, "updatedAt": now}, merge=True
    )
    return "recorded"


def default_run_id():
    return dt.datetime.now().strftime("local-%Y%m%d%H%M%S")
