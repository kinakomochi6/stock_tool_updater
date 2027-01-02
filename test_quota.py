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


@pytest.mark.parametrize("with_note", [False, True])
@pytest.mark.parametrize("failure_point", ["company", "registry"])
def test_nightly_quota(db, monkeypatch, tmp_path, with_note, failure_point):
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
    monkeypatch.setattr(app, "get_financial_data", lambda *a, **kw: app.empty_financial_data())
    monkeypatch.setattr(app, "fetch_nagoya_profile", lambda code: None)
    if with_note:
        # Enter the normal queue's note/cache path, then ensure all subsequent
        # company failures count toward the same quota streak.
        monkeypatch.setattr(app.EdinetSearcher, "find_best_re_row",
                            lambda self, code: {"docID": "fixture"} if code == CODES[0] else None)
        cached = dict.fromkeys(app.RE_SEC_VALUE_FIELDS, 0)
        cached.update({"不動産_検証状態": "verified", "不動産_検証理由": []})
        monkeypatch.setattr(app, "fetch_existing_company", lambda *a: {})
        monkeypatch.setattr(app, "decide_re_sec_cache", lambda *a: ("reuse", cached))
        monkeypatch.setattr(app, "apply_current_payout", lambda *a: None)
        monkeypatch.setattr(app, "apply_ordinary_income", lambda *a: None)
    monkeypatch.setattr(sys, "argv", ["app", "--queue-file", "plan.json", "--index-snapshot", "x"])
    companies_db = Mock()
    db.collection.side_effect = lambda name: companies_db if name == "companies" else Mock()
    error = ResourceExhausted("quota")
    if failure_point == "company":
        companies_db.document.return_value.set.side_effect = error
    record = Mock(return_value=error)
    monkeypatch.setattr(app, "_record_company_registry", record)
    app.main()
    if failure_point == "company":
        record.assert_not_called()
        assert not (tmp_path / "writes-0.txt").exists()
        writes = []
    else:
        assert [c.kwargs["code"] for c in record.call_args_list] == CODES[:-1]
        writes = (tmp_path / "writes-0.txt").read_text().splitlines()
        assert writes == CODES[:-1]
    assert companies_db.document.call_args_list == [call(c) for c in CODES[:-1]]
    assert "処理済み=0 未処理=6 未試行=1" in (tmp_path / "summary").read_text()
    report = json.loads((tmp_path / "quota-0.json").read_text())
    assert report["errors"] == CODES[:-1]
    assert report["remaining"] == CODES[-1:]
    result = nightly.reconcile(plan, ledger, set(), writes, [report])
    assert result["partial_writes"] == writes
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


@pytest.mark.parametrize("error", [
    ResourceExhausted("quota"),
    RetryError("timeout", ResourceExhausted("quota")),
])
def test_startup_quota_stops_before_company_write(db, monkeypatch, tmp_path, error):
    codes = CODES + ["2001", "2002"]
    plan = dict(run="r", work=codes, queue=codes,
                companies={c: dict(code=c) for c in codes},
                expected={c: dict(revision=0, bs="b", note="n") for c in codes},
                mapping={}, snapshot="s", weekly_full=False)
    (tmp_path / "plan.json").write_text(json.dumps(plan))
    monkeypatch.setenv("GITHUB_RUN_ID", "r")
    monkeypatch.setattr(app, "ALLOW_FULL_FIRESTORE_WRITE", True)
    touch = Mock(side_effect=error)
    monkeypatch.setattr(registry, "touch_run_state", touch)
    searcher = Mock(side_effect=AssertionError("startup failed: no company processing"))
    monkeypatch.setattr(app, "build_searcher_from_snapshot", searcher)
    for shard in (0, 1):
        monkeypatch.setattr(sys, "argv", ["app", "--queue-file", "plan.json",
                                         "--index-snapshot", "x", "--total-shards", "2",
                                         "--shard-index", str(shard)])
        app.main()
        if shard == 0:
            prior = tmp_path / "prior-writes"
            prior.mkdir()
            (tmp_path / "quota-0.json").rename(prior / "quota-0.json")
    touch.assert_called_once()
    searcher.assert_not_called()
    db.collection.return_value.document.assert_not_called()
    reports = [json.loads(p.read_text()) for p in tmp_path.rglob("quota-*.json")]
    result = nightly.reconcile(plan, {}, set(), [], reports)
    assert result["stop_reason"] and result["stopped_shards"] == [0]
    assert result["carry_over"] == codes
    assert result["unattempted"] == len(codes)
    assert result["missed"] == result["mismatch"] == []
    startup = next(r for r in reports if r["shard"] == 0)
    assert startup["startup_failure"] is True
    assert startup["errors"] == []
    with pytest.raises(ValueError, match="invalid quota report"):
        nightly.reconcile(plan, {}, set(), [], [
            dict(startup, remaining=startup["remaining"][1:])])


def test_nonquota_startup_error_fails_closed(db, monkeypatch, tmp_path):
    plan = dict(run="r", work=CODES, queue=CODES,
                companies={c: dict(code=c) for c in CODES},
                expected={c: dict(revision=0, bs="b", note="n") for c in CODES},
                mapping={}, snapshot="s", weekly_full=False)
    (tmp_path / "plan.json").write_text(json.dumps(plan))
    monkeypatch.setenv("GITHUB_RUN_ID", "r")
    monkeypatch.setattr(app, "ALLOW_FULL_FIRESTORE_WRITE", True)
    monkeypatch.setattr(registry, "touch_run_state", Mock(side_effect=RuntimeError("auth failure")))
    searcher = Mock(side_effect=AssertionError("startup failed: no company processing"))
    monkeypatch.setattr(app, "build_searcher_from_snapshot", searcher)
    monkeypatch.setattr(sys, "argv", ["app", "--queue-file", "plan.json", "--index-snapshot", "x"])
    with pytest.raises(RuntimeError, match="auth failure"):
        app.main()
    searcher.assert_not_called()
    db.collection.return_value.document.assert_not_called()
    assert not list(tmp_path.glob("quota-*.json"))


def test_reconcile_reports_unreceipted_writes_without_quota_manifest():
    plan = dict(run="r", work=CODES, queue=CODES,
                expected={c: dict(revision=0, bs="b", note="n") for c in CODES})
    result = nightly.reconcile(plan, {}, set(), CODES[:2])
    assert result["processed"] == 0
    assert result["partial_writes"] == CODES[:2]
    assert result["missed"] == CODES
