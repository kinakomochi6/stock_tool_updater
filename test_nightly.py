import datetime as dt
import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import nightly


def fake_day(day):
    return {"metadata": {"parameter": {"date": day, "type": "2"}, "status": 200,
                         "resultset": {"count": 0}}, "results": []}, ""


def test_index_and_read_only_plan(tmp_path, monkeypatch):
    import firebase_master_test as app

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_RUN_ID", "run")
    monkeypatch.delenv("WEEKLY_FULL", raising=False)
    monkeypatch.setattr(nightly.time, "sleep", lambda _: None)
    fetch = Mock(side_effect=fake_day)
    nightly.index(fetch, dt.date(2026, 12, 27), tmp_path / "snapshot")
    assert fetch.call_count == 366
    assert fetch.call_args_list[0].args == ("2026-12-26",)
    db = Mock()
    db.collection.return_value.stream.return_value = [
        SimpleNamespace(id="9999", to_dict=lambda: {})]
    monkeypatch.setattr(app, "initialize_firebase", lambda: db)
    monkeypatch.setattr(app, "EDINET_API_KEY", "offline")
    monkeypatch.setattr(app, "get_all_listed_codes", lambda: [{"code": "1234"}])
    monkeypatch.setattr(app, "load_edinet_code_map", lambda: {"1234": {"E"}})
    monkeypatch.setattr(sys, "argv", ["app", "--dry-run", "--incremental",
                                     "--index-snapshot", "snapshot", "--save-plan", "plan"])
    app.main()
    plan = nightly.load_plan("plan")
    assert plan["work"] == ["1234"]
    assert plan["mapping"] == {"1234": ["E"]}
    db.batch.assert_not_called()
    db.collection.return_value.document.assert_not_called()
    monkeypatch.setenv("GITHUB_RUN_ID", "different")
    with pytest.raises(ValueError):
        nightly.load_plan("plan")


def test_invalid_index_stops(tmp_path):
    with pytest.raises(RuntimeError, match="timeout"):
        nightly.index(lambda _: (None, "timeout"), dt.date.today(), tmp_path / "days")
    with pytest.raises(ValueError, match="incomplete"):
        nightly.snapshot_id(SimpleNamespace(v5_days={}))


def test_reconciliation():
    expected = dict(bs="b", note="n", revision=1)
    plan = dict(run="run", work=["a"], queue=["a"], deferred={"s": {"note": {}}},
                expected={"a": expected, "s": expected})
    ledger = {"a": dict(revision=2, runId="run", bs=dict(attempted="b", applied="b"),
                        note=dict(attempted="n", state="quarantined", attempts=1)),
              "s": dict(revision=1, bs=dict(applied="b"), note=dict(attempted="n", retry_at="later"))}
    result = nightly.reconcile(plan, ledger, {"a"}, ["a"])
    assert result["registry_matched"] == 2
    assert result["processed"] == result["retry"] == result["quarantined"] == result["skipped"] == 1
    ledger["a"]["bs"]["attempted"] = "wrong"
    ledger["s"]["bs"].clear()
    result = nightly.reconcile(plan, ledger, set(), ["a", "a"])
    assert result["missed"] == ["a", "s"]
    assert result["mismatch"] == result["duplicate"] == ["a"]


def test_empty_plan_cannot_start_worker(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_RUN_ID", "r")
    path = tmp_path / "plan"
    path.write_text(json.dumps(dict(run="r", work=[])))
    with pytest.raises(ValueError):
        nightly.load_plan(path)


def test_sunday_window_and_operator_switch():
    sunday = dt.date(2026, 12, 27)
    assert nightly.weekly_mode(sunday, "schedule", "") == (True, True)
    assert nightly.weekly_mode(sunday, "schedule", "false") == (True, False)
    assert nightly.weekly_mode(sunday, "workflow_dispatch", "true") == (False, False)
    assert nightly.weekly_mode(sunday + dt.timedelta(days=1), "schedule", "") == (False, False)
    result = nightly.compare_window({"old": "x", "past": "a", "same": "s"},
                                    {"past": "b", "new": "n", "same": "s"})
    assert result == dict(baseline=True, compared=2, changed=["past"], new_days=["new"])


def test_weekly_full_includes_skips_once(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_RUN_ID", "run")
    monkeypatch.setenv("WEEKLY_FULL", "true")
    days = {dt.date.today() - dt.timedelta(days=i): [] for i in range(366)}
    path = tmp_path / "plan"
    selections = {c: dict(bs=None, note=None) for c in ("a", "b")}
    nightly.save_plan(path, {c: dict(code=c) for c in selections}, {}, SimpleNamespace(v5_days=days),
                      selections, {}, dict(bs="1", note="1"), {"a": {}}, {})
    plan = nightly.load_plan(path)
    assert plan["work"] == ["a", "b"]
    assert list(plan["queue"]) == ["a"]
    plan["weekly_full"] = False
    path.write_text(json.dumps(plan))
    with pytest.raises(ValueError, match="invalid nightly"):
        nightly.load_plan(path)


def test_worker_uses_only_assigned_snapshot_companies(tmp_path, monkeypatch):
    import firebase_master_test as app

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_RUN_ID", "run")
    monkeypatch.delenv("WEEKLY_FULL", raising=False)
    monkeypatch.setattr(nightly.time, "sleep", lambda _: None)
    nightly.index(fake_day, dt.date(2026, 12, 27), tmp_path / "snapshot")
    searcher = app.build_searcher_from_snapshot("snapshot", {})
    companies = {c: dict(code=c, name="fixture", market="test", sector="test")
                 for c in ("1111", "2222", "3333")}
    selections = {c: dict(bs=None, note=None) for c in companies}
    nightly.save_plan("plan", companies, {}, searcher, selections, {},
                      dict(bs="1", note="1"), {"1111": {}, "3333": {}}, {})
    db = Mock()
    db.collection.return_value.document.return_value.get.return_value.to_dict.return_value = {}
    monkeypatch.setattr(app, "initialize_firebase", lambda: db)
    monkeypatch.setattr(app, "EDINET_API_KEY", "offline")
    monkeypatch.setattr(app, "ALLOW_FULL_FIRESTORE_WRITE", True)
    monkeypatch.setattr(app, "get_all_listed_codes", lambda: pytest.fail("JPX rescan"))
    monkeypatch.setattr(app, "load_edinet_code_map", lambda: pytest.fail("map rescan"))
    monkeypatch.setattr(app.EdinetSearcher, "fetch_list", lambda *a, **k: pytest.fail("rescan"))
    monkeypatch.setattr(app, "get_financial_data", lambda code: app.empty_financial_data())
    record = Mock()
    monkeypatch.setattr(app.registry_mod, "record_company", record)
    for shard, code in enumerate(("1111", "3333")):
        monkeypatch.setattr(sys, "argv", ["app", "--queue-file", "plan",
                                         "--index-snapshot", "snapshot",
                                         "--total-shards", "2", "--shard-index", str(shard)])
        app.main()
        assert (tmp_path / f"writes-{shard}.txt").read_text().splitlines() == [code]
    assert [call.args[1] for call in record.call_args_list] == ["1111", "3333"]


def test_incremental_financial_only_cannot_bypass_registry(monkeypatch):
    import firebase_master_test as app

    monkeypatch.setattr(sys, "argv", ["app", "--incremental", "--financial-only"])
    with pytest.raises(ValueError, match="incompatible"):
        app.main()
