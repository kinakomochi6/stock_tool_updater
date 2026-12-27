from unittest.mock import Mock, patch

import pytest

from firebase_master_test import resolve_company_profile
from sectors import SECTORS, SUPPLEMENT, valid_sector


def test_domain():
    assert len(SECTORS) == 33
    for value in ("その他", " 銀行業", "銀行業\n", "情報通信業", None, []):
        assert not valid_sector(value)


@pytest.mark.parametrize("jpx,stored,expected", [
    ("銀行業", "化学", "銀行業"),
    ("その他", "化学", "化学"),
    ("不明", None, "卸売業"),
    ("その他", "無効", "卸売業"),
    ("その他", OSError(), "卸売業"),
])
@patch("firebase_master_test.requests.get")
def test_priority(get, jpx, stored, expected):
    db = Mock()
    read = db.collection.return_value.document.return_value.get
    if isinstance(stored, Exception):
        read.side_effect = stored
    else:
        read.return_value.to_dict.return_value = {"sector": stored}
    get.return_value.status_code = 200
    get.return_value.text = ('<title>別名</title><div class="stock_label">別市場</div>'
                             '<dl><dt>業種</dt><dd>卸売業</dd></dl>')
    assert resolve_company_profile("123A", "提出者", "市場", jpx, db) == (
        "提出者", "市場", expected)
    if valid_sector(jpx):
        db.collection.assert_not_called()
    else:
        db.collection.assert_called_once_with(SUPPLEMENT)
        db.collection.return_value.document.assert_called_once_with("123A")
    assert get.called == (expected == "卸売業")
    assert resolve_company_profile("123A", "名称不明", "", jpx, db) == (
        "別名", "別市場", expected)


@patch("firebase_master_test.requests.get", side_effect=OSError)
def test_last_resort(get):
    assert resolve_company_profile("123A", "提出者", "", "", None)[2] == "その他"
