"""書類IDキャッシュ（不動産・有価証券の抽出再利用）の単体テスト。

再利用が効く条件（書類ID一致・抽出バージョン一致・必要フィールド完備）と、
効かない条件（旧バージョン＝異常値を含む旧抽出の値は再利用しない等）を固定する。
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

import firebase_master_test as m


def make_existing(**overrides):
    doc = {
        m.RE_SEC_DOC_ID_FIELD: "S100DOC1",
        m.RE_SEC_VERSION_FIELD: m.RE_SEC_CACHE_VERSION,
        "不動産_簿価_億": 100.0,
        "不動産_時価_億": 250.0,
        "不動産_含み益_億": 150.0,
        "有価証券_含み益_億": 42.0,
        "不動産_検証状態": "verified",
        "不動産_検証理由": [],
        "不動産_取得分類": "adopted",
    }
    doc.update(overrides)
    return doc


class DecideReSecCacheTests(unittest.TestCase):
    def test_reuse_when_doc_and_version_match(self):
        action, cached = m.decide_re_sec_cache(make_existing(), "S100DOC1")
        self.assertEqual(action, "reuse")
        self.assertEqual(cached["有価証券_含み益_億"], 42.0)
        self.assertEqual(cached["不動産_含み益_億"], 150.0)

    def test_reuse_restores_pre_gate_candidate(self):
        # 隔離で公開値が0になった会社でも、再利用時はゲート前の
        # 候補値を返す（B/Sのみ変更時の再検証で候補が要るため）
        existing = make_existing(
            **{"有価証券_含み益_億": 0, "有価証券_含み益_候補_億": 42.0}
        )
        action, cached = m.decide_re_sec_cache(existing, "S100DOC1")
        self.assertEqual(action, "reuse")
        self.assertEqual(cached["有価証券_含み益_億"], 42.0)

    def test_reuse_without_candidate_keeps_stored_value(self):
        action, cached = m.decide_re_sec_cache(make_existing(), "S100DOC1")
        self.assertEqual(action, "reuse")
        self.assertEqual(cached["有価証券_含み益_億"], 42.0)

    def test_parse_when_no_existing_document(self):
        action, cached = m.decide_re_sec_cache(None, "S100DOC1")
        self.assertEqual(action, "parse")
        self.assertIsNone(cached)

    def test_parse_when_no_document_found(self):
        action, _ = m.decide_re_sec_cache(make_existing(), None)
        self.assertEqual(action, "parse")

    def test_parse_when_document_changed(self):
        action, _ = m.decide_re_sec_cache(make_existing(), "S100DOC2")
        self.assertEqual(action, "parse")

    def test_parse_when_version_is_old(self):
        # 旧抽出ロジックで書かれた値（異常値を含む）は再利用しない
        existing = make_existing(**{m.RE_SEC_VERSION_FIELD: "legacy"})
        action, _ = m.decide_re_sec_cache(existing, "S100DOC1")
        self.assertEqual(action, "parse")

    def test_parse_when_version_field_missing(self):
        existing = make_existing()
        del existing[m.RE_SEC_VERSION_FIELD]
        action, _ = m.decide_re_sec_cache(existing, "S100DOC1")
        self.assertEqual(action, "parse")

    def test_parse_when_value_field_missing(self):
        existing = make_existing()
        del existing["有価証券_含み益_億"]
        action, _ = m.decide_re_sec_cache(existing, "S100DOC1")
        self.assertEqual(action, "parse")


class FetchExistingCompanyTests(unittest.TestCase):
    def test_none_ref_returns_none(self):
        self.assertIsNone(m.fetch_existing_company(None, "7203"))

    def test_read_failure_falls_back_to_none(self):
        class BrokenRef:
            def document(self, _code):
                raise RuntimeError("unavailable")

        self.assertIsNone(m.fetch_existing_company(BrokenRef(), "7203"))

    def test_missing_document_returns_none(self):
        class Snap:
            exists = False

            def to_dict(self):
                return {}

        class Ref:
            def document(self, _code):
                class Doc:
                    def get(self):
                        return Snap()

                return Doc()

        self.assertIsNone(m.fetch_existing_company(Ref(), "7203"))


if __name__ == "__main__":
    unittest.main()
