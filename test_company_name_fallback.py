"""名称不明プレースホルダの EDINET 提出者名フォールバックのテスト。

JPXリストに無い地方単独上場などは「名称不明(東証以外)」で登録される。
取得済み書類一覧（df_docs）の提出者名で置き換えられることを確認する。
"""
import sys
import types
import unittest

try:
    import firebase_admin  # noqa: F401
except ImportError:
    _stub = types.ModuleType("firebase_admin")
    _stub.credentials = types.SimpleNamespace()
    _stub.firestore = types.SimpleNamespace(SERVER_TIMESTAMP=object())
    sys.modules["firebase_admin"] = _stub
try:
    import yfinance  # noqa: F401
except ImportError:
    sys.modules["yfinance"] = types.ModuleType("yfinance")

import pandas as pd

import firebase_master_test as m


class FakeSearcher:
    def __init__(self, rows):
        self.df_docs = pd.DataFrame(rows)


def docs(*entries):
    return [
        {"secCode": sec, "filerName": name, "submitDateTime": when}
        for sec, name, when in entries
    ]


class CompanyNameFallbackTest(unittest.TestCase):
    def test_placeholder_resolved_from_latest_filing(self):
        searcher = FakeSearcher(docs(
            ("17120", "株式会社ダイセキ環境ソリューション", "2025-06-01 09:00"),
            ("17120", "株式会社ダイセキ環境ソリューション", "2025-09-01 09:00"),
        ))
        self.assertEqual(
            m.resolve_placeholder_company_name("1712", "名称不明(東証以外)", searcher),
            "ダイセキ環境ソリューション",
        )

    def test_suffix_kabushiki_stripped(self):
        searcher = FakeSearcher(docs(
            ("31410", "ウエルシアホールディングス株式会社", "2025-02-01 09:00"),
        ))
        self.assertEqual(
            m.resolve_placeholder_company_name("3141", "名称不明(東証以外)", searcher),
            "ウエルシアホールディングス",
        )

    def test_latest_submission_wins_on_name_change(self):
        searcher = FakeSearcher(docs(
            ("99990", "旧社名株式会社", "2024-06-01 09:00"),
            ("99990", "新社名株式会社", "2025-06-01 09:00"),
        ))
        self.assertEqual(
            m.resolve_placeholder_company_name("9999", "名称不明(東証以外)", searcher),
            "新社名",
        )

    def test_four_digit_sec_code_also_matches(self):
        searcher = FakeSearcher(docs(
            ("1712", "株式会社ダイセキ環境ソリューション", "2025-06-01 09:00"),
        ))
        self.assertEqual(
            m.filer_name_from_docs(searcher, "1712"),
            "ダイセキ環境ソリューション",
        )

    def test_real_name_untouched(self):
        searcher = FakeSearcher(docs(
            ("88020", "三菱地所株式会社", "2025-06-01 09:00"),
        ))
        self.assertEqual(
            m.resolve_placeholder_company_name("8802", "三菱地所", searcher),
            "三菱地所",
        )

    def test_no_searcher_keeps_placeholder(self):
        self.assertEqual(
            m.resolve_placeholder_company_name("1712", "名称不明(東証以外)", None),
            "名称不明(東証以外)",
        )

    def test_no_matching_docs_keeps_placeholder(self):
        searcher = FakeSearcher(docs(
            ("88020", "三菱地所株式会社", "2025-06-01 09:00"),
        ))
        self.assertEqual(
            m.resolve_placeholder_company_name("1712", "名称不明(東証以外)", searcher),
            "名称不明(東証以外)",
        )

    def test_empty_filer_name_keeps_placeholder(self):
        searcher = FakeSearcher(docs(
            ("17120", "", "2025-06-01 09:00"),
        ))
        self.assertEqual(
            m.resolve_placeholder_company_name("1712", "名称不明(東証以外)", searcher),
            "名称不明(東証以外)",
        )


if __name__ == "__main__":
    unittest.main()
