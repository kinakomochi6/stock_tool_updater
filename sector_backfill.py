"""JPXで業種が決まらない銘柄をEDINET DBで補完する。

python sector_backfill.py --codes 1234,123A --dry-run
python sector_backfill.py --file codes.txt --limit 90

通常実行はJST日別にAPI呼出枠を予約する。失敗・不採用も当日分に含め、
翌日以降に再試行する。ドライランは保存せず実行単位で上限を適用する。
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.request

from firebase_admin import firestore

from firebase_master_test import (
    get_all_listed_codes, initialize_firebase, load_edinet_code_map,
)
from sectors import SUPPLEMENT, valid_sector

JST = timezone(timedelta(hours=9))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("EDINET DB redirect refused")


def company_request(edinet_code):
    request = urllib.request.Request(
        f"https://edinetdb.jp/v1/companies/{edinet_code}",
        headers={"Accept": "application/json"},
    )
    key = os.getenv("EDINETDB_API_KEY")
    if key:
        request.add_header("X-API-Key", key)
        return request, json.load
    sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
    try:
        from dynamic_credentials import add_surrogate_to_request, read_json_response
        add_surrogate_to_request(request, "custom.edinetdb", allowed_hosts=["edinetdb.jp"])
        return request, read_json_response
    except Exception:
        raise SystemExit("EDINET DB 認証不可。EDINETDB_API_KEY を設定してください") from None
    finally:
        sys.path.pop(0)


def fetch_industry(request, decode):
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=60) as response:
        payload = decode(response)
    data = payload.get("data", payload)
    return data.get("industry") if isinstance(data, dict) else None


def reserve(transaction, ref, code, limit):
    """同日の並行実行でも同一コードの二重取得と上限超過を防ぐ。"""
    codes = (ref.get(transaction=transaction).to_dict() or {}).get("codes", [])
    if len(codes) >= limit:
        return "full"
    if code in codes:
        return "done"
    transaction.set(ref, {"codes": [*codes, code]})
    return "reserved"


def backfill(codes, listed, mapping, db, limit):
    known = {row["code"] for row in listed if valid_sector(row["sector"])}
    attempted = 0
    for code in dict.fromkeys(codes):
        if attempted >= limit:
            print("取得上限に到達。残りは次回に処理します")
            break
        if code in known:
            print(code, "対象外: JPX業種あり")
            continue
        matches = mapping.get(code, set())
        if len(matches) != 1 or not re.fullmatch(r"E[0-9]{5}", next(iter(matches))):
            print(code, "対象外: EDINETコードを一意に特定できません")
            continue
        if db is not None:
            doc = db.collection(SUPPLEMENT).document(code)
            if valid_sector((doc.get().to_dict() or {}).get("sector")):
                print(code, "補完済み")
                continue
        request, decode = company_request(next(iter(matches)))
        if db is not None:
            day = datetime.now(JST).date().isoformat()
            usage = db.collection("private_sector_usage").document(day)
            status = firestore.transactional(reserve)(db.transaction(), usage, code, limit)
            if status == "full":
                print("本日の取得上限に到達。残りは次回に処理します")
                break
            if status == "done":
                print(code, "本日取得試行済み")
                continue
        attempted += 1
        try:
            sector = fetch_industry(request, decode)
        except urllib.error.HTTPError as exc:
            print(code, "取得失敗 HTTP", exc.code)
            if exc.code == 429:
                break
            if exc.code in (401, 403):
                raise SystemExit("EDINET DB 認証エラー") from None
            continue
        except Exception as exc:
            print(code, "取得失敗", type(exc).__name__)
            continue
        if not valid_sector(sector):
            reason = "industry欠落" if sector is None else "JPX33業種と完全一致せず"
            if db is None and isinstance(sector, str):
                key = request.get_header("X-api-key")
                if key:
                    sector = sector.replace(key, "[REDACTED]")
                print(code, repr(sector), "不採用:", reason)
            else:
                print(code, "不採用:", reason)
            continue
        if db is not None:
            doc.set({"sector": sector, "source": "edinetdb",
                     "fetched_at": firestore.SERVER_TIMESTAMP})
        print(code, sector, "採用")
    print(f"今回の取得試行: {attempted}件")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codes", nargs="+", default=[])
    parser.add_argument("--file", type=Path, help="UTF-8、カンマまたは空白・改行区切り")
    parser.add_argument("--limit", type=int, default=90)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.file:
        args.codes.append(args.file.read_text(encoding="utf-8-sig"))
    codes = " ".join(args.codes).upper().replace(",", " ").split()
    if not codes or any(not re.fullmatch("[0-9A-Z]{4}", c) for c in codes):
        parser.error("--codes または --file で4桁の証券コードを指定してください")
    if args.limit < 1:
        parser.error("--limit は正の整数を指定してください")
    listed = get_all_listed_codes()
    mapping = load_edinet_code_map()
    if not mapping:
        parser.error("EDINETコード一覧が空です")
    db = None if args.dry_run else initialize_firebase()
    backfill(codes, listed, mapping, db, args.limit)


if __name__ == "__main__":
    main()
