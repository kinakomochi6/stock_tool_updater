from zipfile import ZipFile

import pytest

from survey_not_found import investigate, survey


@pytest.mark.parametrize("body, expected", [
    ("有価証券報告書 財務諸表 注記事項 リース", "absent"),
    ("賃貸等不動産は重要性が乏しいため記載を省略", "absent"),
    ("賃貸等不動産の開示義務はない", "not_applicable"),
    ("賃貸等不動産に関する事項", "unknown"),
    ("投資不動産 帳簿価額と公正価値", "unknown"),
    ("賃貸 <b>等</b> 不動産 <table><tr><td>期末残高</td><td>時価</td>"
     "</tr><tr><td>１００</td><td>２００</td></tr></table>", "miss"),
    ("投資不動産の公正価値は300百万円、簿価は200百万円", "miss"),
    ("賃貸等不動産は対象外。投資不動産の簿価100、時価200", "unknown"),
    ("半期報告書", "unknown"),
])
def test_document(tmp_path, body, expected):
    path = tmp_path / "sample.zip"
    with ZipFile(path, "w") as z:
        z.writestr("XBRL/PublicDoc/notes.HTML", body)
        z.writestr("XBRL/AuditDoc/file.htm", "投資不動産は対象外")
    result = investigate(path)
    assert result["outcome"] == expected
    if expected == "miss":
        assert result["evidence"][0]["file"].endswith("notes.HTML")


def test_missing_corrupt_and_empty(tmp_path):
    (tmp_path / "0001.zip").write_bytes(b"broken")
    with ZipFile(tmp_path / "0002.zip", "w"):
        pass
    rows = [{"code": f"{i:04}"} for i in range(44)]
    assert survey(rows, tmp_path)["counts"] == {"unknown": 44}
    with pytest.raises(ValueError):
        survey(rows * 2, tmp_path)
