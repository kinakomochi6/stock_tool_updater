import datetime as dt
import json
import sys
from unittest.mock import Mock, call

import pytest
from google.api_core.exceptions import ResourceExhausted, RetryError

import delta_plan
import firebase_master_test as app
import nightly
import registry
import ten_backfill

CODES = ["1001", "1002", "1003", "1004", "1005", "1869"]


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", "summary")
    monkeypatch.setattr(app, "EDINET_API_KEY", "offline")
    fake = Mock()
    monkeypatch.setattr(app, "initialize_firebase", lambda: fake)
    return fake


def test_nightly_quota(db, monkeypatch, tmp_path):
    companies = {c: dict(code=c, name="会社", sector="建設業") for c in CODES}
    ledger = {"1869": dict(revision=2, note=dict(applied=registry.note_signature("1869", None, "1"), state="verified"),
                      bs=dict(applied="old", attempts=1, attempted=registry.bs_signature("1869", None, "1"),
                         retry_at=dt.datetime(2025, 1, 1, tzinfo=dt.timezone.utc)))}
    expected = {c: dict(revision=ledger.get(c, {}).get("revision", 0)) for c in CODES}
    plan = dict(run="r", companies=companies, work=CODES, queue=CODES,
                mapping={}, snapshot="s", expected=expected, weekly_full=False)
    (tmp_path / "plan.json").write_text(json.dumps(plan))
    monkeypatch.setenv("GITHUB_RUN_ID", "r")
    monkeypatch.setattr(app, "ALLOW_FULL_FIRESTORE_WRITE", True)
    monkeypatch.setattr(app.time, "sleep", lambda _: None)
    monkeypatch.setattr(nightly, "snapshot_id", lambda _: "s")
    monkeypatch.setattr(app, "build_searcher_from_snapshot", lambda *a: app.EdinetSearcher({}))
    monkeypatch.setattr(app, "get_financial_data", lambda *a: app.empty_financial_data())
    monkeypatch.setattr(sys, "argv", ["app", "--queue-file", "plan.json", "--index-snapshot", "x"])
    companies_db = Mock()
    db.collection.side_effect = lambda name: companies_db if name == "companies" else Mock()
    companies_db.document.return_value.set.side_effect = ResourceExhausted("quota")
    app.main()
    assert companies_db.document.call_args_list == [call(c) for c in CODES[:-1]]
    assert "処理済み=0 未処理=6 未試行=1" in (tmp_path / "summary").read_text()
    report = json.loads((tmp_path / "quota-0.json").read_text())
    result = nightly.reconcile(plan, ledger, set(), [], [report])
    assert result["carry_over"] == CODES
    assert result["stop_reason"] and result["unattempted"] == 1
    assert result["missed"] == result["mismatch"] == []
    assert nightly.reconcile(plan, ledger, set(), ["1869"], [report])["mismatch"] == ["1869"]
    queue, _ = delta_plan.compute_delta_queue(CODES, {}, ledger, dict(bs="1", note="1"),
                                              dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc))
    assert sorted(queue) == CODES
    assert list(queue["1869"]["tasks"]) == ["bs"]


def test_backfill_quota(db, monkeypatch, tmp_path):
    codes = ["0998", "0999"] + CODES
    monkeypatch.setenv("CODES", ",".join(codes))
    monkeypatch.setenv("APPLY", "true")
    monkeypatch.setattr(app, "load_edinet_code_map", lambda **kw: dict.fromkeys(codes, True))
    monkeypatch.setattr(ten_backfill, "index_days", lambda *a: [])
    monkeypatch.setattr(ten_backfill, "select", lambda docs, code, mapping: (code, []))
    history = db.collection.return_value
    error = ResourceExhausted("quota")
    history.document.return_value.get.side_effect = [error, ValueError(), RetryError("timeout", error)] + [error]*4
    with pytest.raises(RuntimeError, match="要再確認"):
        ten_backfill.main()
    assert history.document.call_args_list == [call(c) for c in codes[:-1]]
    db.batch.assert_not_called()
    summary = (tmp_path / "summary").read_text()
    assert "[枠切れ停止] Firestore RESOURCE_EXHAUSTED" in summary
    assert "保存済み=0" in summary and "保留=7 未試行=1" in summary


def test_serial_shard_inherits_stop(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    plan = dict(run="r", work=CODES + ["2001", "2002", "2003", "2004"], queue=CODES,
                expected={})
    plan["expected"] = {c: dict(revision=0) for c in plan["work"]}
    nightly.save_quota(plan, 0, 2, CODES[:5], [], True)
    prior = tmp_path / "prior-writes"
    prior.mkdir()
    (tmp_path / "quota-0.json").rename(prior / "quota-0.json")
    assert nightly.skip_after_stop(plan, 1, 2)
    reports = [json.loads(p.read_text()) for p in tmp_path.rglob("quota-*.json")]
    result = nightly.reconcile(plan, {}, set(), ["1001"], reports)
    assert result["unattempted"] == 5
    assert result["partial_writes"] == ["1001"]
    assert result["carry_over"] == plan["work"]
    assert result["missed"] == result["mismatch"] == []
