"""Offline triage of PublicDoc HTML in EDINET type-1 archives."""
import argparse
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path
from zipfile import ZipFile, BadZipFile

from bs4 import BeautifulSoup

MARKER = re.compile(r"賃貸(?:等|用)?不動産|投資(?:用)?不動産|投資物件")
BOOK = re.compile(r"帳簿価額|簿価|(?:貸借対照表|財政状態計算書)計上額|期末残高")
FAIR = re.compile(r"時価|公正価値")
AMOUNT = re.compile(r"(?<![0-9,])[0-9][0-9,]*(?:\.\d+)?(?![0-9,年月日%])")
EXEMPT = re.compile(r"対象外|開示義務(?:が|は)?な[いし]|該当事項は?ありません|保有しておりません")
OMIT = re.compile(r"省略|重要性が乏し|重要性が低い")


def scan(path):
    evidence = []
    document = []
    with ZipFile(path) as archive:
        for item in archive.infolist():
            if not re.search(r"(?:^|/)PublicDoc/.*\.x?html?$", item.filename, re.I):
                continue
            raw = archive.read(item)
            try:
                html = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                html = raw.decode("cp932")
            soup = BeautifulSoup(html, "lxml")
            for tag in soup.find_all(["script", "style", "ix:hidden", "ix:header"]):
                tag.decompose()
            text = unicodedata.normalize("NFKC", soup.get_text(" ", strip=True))
            # Preserve numeric cell boundaries while joining split Japanese headings.
            text = re.sub(r"(?<=\d)\s+(?=\d)", "|", text)
            text = re.sub(r"\s+", "", text)
            document.append(text)
            for match in MARKER.finditer(text):
                snippet = text[match.start():match.end() + 450]
                lead = snippet[:100].split("。")[0]
                if EXEMPT.search(lead):
                    signal = "not_applicable"
                elif OMIT.search(lead):
                    signal = "omitted"
                elif BOOK.search(snippet) and FAIR.search(snippet) and len(AMOUNT.findall(snippet)) >= 2:
                    signal = "miss"
                else:
                    signal = "mention"
                evidence.append(dict(file=item.filename, offset=match.start(),
                                     signal=signal, excerpt=snippet))
    return "".join(document), evidence


def investigate(path):
    try:
        text, evidence = scan(path)
    except (OSError, BadZipFile, UnicodeError, RuntimeError, ValueError) as exc:
        return dict(outcome="unknown", reason=type(exc).__name__, evidence=[])
    signals = {e["signal"] for e in evidence} - {"mention"}
    if len(signals) == 1:
        signal = signals.pop()
        outcome = "absent" if signal == "omitted" else signal
        reason = signal
    elif evidence:
        outcome, reason = "unknown", "conflict_or_mention_only"
    elif "有価証券報告書" in text and "財務諸表" in text and "注記事項" in text:
        outcome, reason = "absent", "no_marker"
    else:
        outcome, reason = "unknown", "insufficient_publicdoc"
    return dict(outcome=outcome, reason=reason, evidence=evidence)


def survey(sample, directory):
    codes = [row["code"] for row in sample]
    if len(set(codes)) != len(codes) or not all(re.fullmatch("[A-Z0-9]{4}", c) for c in codes):
        raise ValueError("expected unique four-character codes")
    rows = [dict(row, **investigate(directory / (row["code"] + ".zip"))) for row in sample]
    return dict(counts=Counter(r["outcome"] for r in rows), records=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sample", type=Path)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    sample = json.loads(args.sample.read_text(encoding="utf8"))
    print(json.dumps(survey(sample, args.directory), ensure_ascii=False, indent=2))
