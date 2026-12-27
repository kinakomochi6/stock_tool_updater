import io
import sys
from unittest.mock import Mock

import pytest

import sector_backfill as b


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("EDINETDB_API_KEY", "test-secret")
    fetch = Mock()
    monkeypatch.setattr(b, "fetch_industry", fetch)
    return fetch


def test_daily_limit_resume_and_rejections(api, monkeypatch, capsys):
    docs = {}
    db = Mock()
    db.collection.side_effect = lambda name: Mock(
        document=lambda key: docs.setdefault((name, key), Mock()))
    codes = ["1001", "1002", "1003", "1004", "1005", "1006", "1007", "100A"]
    mapping = {code: {f"E{i:05d}"} for i, code in enumerate(codes)}
    mapping["1002"].add("E12345")
    listed = [{"code": "1001", "sector": "銀行業"}]
    for code in codes:
        ref = db.collection(b.SUPPLEMENT).document(code)
        ref.get.return_value.to_dict.return_value = None
        ref.set.side_effect = lambda data, ref=ref: setattr(
            ref.get.return_value.to_dict, "return_value", data)
    docs[b.SUPPLEMENT, "1003"].get.return_value.to_dict.return_value = {"sector": "化学"}
    day = b.datetime.now(b.JST).date().isoformat()
    usage = db.collection("private_sector_usage").document(day)
    usage.get.return_value.to_dict.return_value = None
    db.transaction.return_value.set.side_effect = lambda ref, data: setattr(
        ref.get.return_value.to_dict, "return_value", data)
    monkeypatch.setattr(b.firestore, "transactional", lambda f: f)
    api.side_effect = [" 銀行業", OSError("test-secret"), "機械", "サービス業"]

    def run(limit):
        b.backfill(codes, listed, mapping, db, limit)

    run(2)
    run(2)
    assert api.call_count == 2
    assert usage.get().to_dict()["codes"] == ["1004", "1005"]
    run(3)
    assert api.call_count == 3
    docs[b.SUPPLEMENT, "1006"].set.assert_called_once_with(
        {"sector": "機械", "source": "edinetdb", "fetched_at": b.firestore.SERVER_TIMESTAMP})
    for code in codes[:5] + codes[6:]:
        docs[b.SUPPLEMENT, code].set.assert_not_called()
    run(4)
    assert api.call_count == 4
    assert docs[b.SUPPLEMENT, "1007"].get().to_dict()["sector"] == "サービス業"
    out = capsys.readouterr().out
    assert "完全一致せず" in out and "test-secret" not in out


def test_dry_run_file_and_codes(api, tmp_path, monkeypatch, capsys):
    path = tmp_path / "codes"
    path.write_text("1001,100A\n1003\n1004", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["sector_backfill", "--codes", "1001", "--file",
                                    str(path), "--dry-run", "--limit", "2"])
    monkeypatch.setattr(b, "initialize_firebase", Mock(side_effect=AssertionError))
    monkeypatch.setattr(b, "get_all_listed_codes", lambda: [])
    monkeypatch.setattr(b, "load_edinet_code_map", lambda: {
        "1001": {"E00001"}, "100A": {"E00002"}, "1003": {"E00003"}})
    api.side_effect = [None, "情報・通信業"]
    b.main()
    assert api.call_count == 2
    request = api.call_args.args[0]
    assert request.full_url == "https://edinetdb.jp/v1/companies/E00002"
    assert request.get_header("X-api-key") == "test-secret"
    out = capsys.readouterr().out
    assert "industry欠落" in out and "100A 情報・通信業 採用" in out


def test_surrogate_and_response(monkeypatch):
    monkeypatch.delenv("EDINETDB_API_KEY", raising=False)
    helper = Mock(read_json_response=b.json.load)
    monkeypatch.setitem(sys.modules, "dynamic_credentials", helper)
    request, decode = b.company_request("E00001")
    helper.add_surrogate_to_request.assert_called_once_with(
        request, "custom.edinetdb", allowed_hosts=["edinetdb.jp"])
    opener = Mock()
    opener.open.return_value = io.BytesIO('{"data":{"industry":"化学"}}'.encode())
    monkeypatch.setattr(b.urllib.request, "build_opener", lambda handler: opener)
    assert b.fetch_industry(request, decode) == "化学"
