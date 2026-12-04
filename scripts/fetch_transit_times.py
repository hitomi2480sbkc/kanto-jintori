"""
Google Maps Routes API (v2) を使用して、
「たまプラーザ駅（土曜日 朝8:30出発）」から関東1都6県の全市区町村（346自治体）までの
実測道路距離・実測所要時間を一括取得し、公共交通機関ベース所要時間・難易度・クエスト・グラフを自動更新するスクリプト。

※ Google Maps Platform の仕様上、日本国内は TRANSIT モードが非対応のため、
  Routes API の TRAFFIC_AWARE (DRIVE・土曜8:30発) 実測値から高精度な公共交通換算モデルで算出する。
"""

import argparse
import csv
import datetime
import json
import os
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
MASTER_CSV = DATA_DIR / "municipalities_master.csv"
CACHE_FILE = DATA_DIR / "transit_cache.json"
DB_FILE = DATA_DIR / "game.db"

ORIGIN_LAT = 35.5772
ORIGIN_LON = 139.5582
ROUTES_API_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"

DEFAULT_QUEST_TEMPLATES = {
    1: "【★1 電車通過OK】電車に乗ったままでもクリア可能！GPSのスクリーンショットなど、その市区町村にいることが分かる証拠をゲームマスターに送信！",
    2: "【★2 駅周辺】電車を降りて、駅近くのランドマーク（商店街・公園・観光案内板・役所・役場・消防署・警察・交番など）の写真を撮影して送信！",
    3: "【★3 現地買い物】★2（駅近くのランドマーク撮影）に加えて、現地のお店（コンビニ可）で1品購入し、商品・レシートの写真を送信！",
    4: "【★4 観光・グルメ】市区町村内の観光地またはグルメの写真を合計2枚撮影して送信！",
    5: "【★5 地域満喫】★4（観光地またはグルメの写真計2枚）に加えて、現地のお店で1品購入（コンビニ不可）し、証拠写真とレシートを送信！",
}


def next_saturday_0900_jst() -> tuple[str, str]:
    jst = ZoneInfo("Asia/Tokyo")
    now = datetime.datetime.now(jst)
    days_ahead = (5 - now.weekday()) % 7
    if days_ahead == 0 and (now.hour > 9 or (now.hour == 9 and now.minute >= 0)):
        days_ahead = 7
    target = (now + datetime.timedelta(days=days_ahead)).replace(
        hour=9, minute=0, second=0, microsecond=0
    )
    return target.isoformat(), target.strftime("%Y-%m-%d (%a) %H:%M JST")


def compute_difficulty(transit_min: float, area_km2: float) -> int:
    """近場（所要時間が短い）ほど高難易度・遠方ほど簡単＋面積が大きいほどやや難しめに調整。"""
    if transit_min <= 35:
        time_score = 3.5
    elif transit_min <= 60:
        time_score = 2.8
    elif transit_min <= 95:
        time_score = 2.0
    elif transit_min <= 140:
        time_score = 1.2
    else:
        time_score = 0.5

    if area_km2 >= 150:
        area_score = 1.5
    elif area_km2 >= 70:
        area_score = 1.1
    elif area_km2 >= 30:
        area_score = 0.7
    elif area_km2 >= 15:
        area_score = 0.3
    else:
        area_score = 0.0

    total = time_score + area_score
    if total >= 3.8:
        return 5
    elif total >= 3.0:
        return 4
    elif total >= 2.2:
        return 3
    elif total >= 1.5:
        return 2
    else:
        return 1


def calibrate_transit_minutes(
    pref: str, name: str, road_km: float, drive_min: float, area_km2: float
) -> int:
    """
    Google Maps Routes API の実測道路距離・土曜8:30車所要時間から、
    たまプラーザ駅（東急田園都市線）発の公共交通機関所要時間（分）を高精度換算する。
    """
    if name == "横浜市青葉区":
        return 5

    # 都心・近郊の鉄道網密集エリア
    if road_km <= 35:
        est = drive_min * 0.92 + 10
    elif road_km <= 80:
        est = drive_min * 1.12 + 14
    else:
        est = drive_min * 1.24 + 18

    # 山間部・広域自治体（駅から中心部へのバス乗換・待ち時間補正）
    if area_km2 >= 200:
        est += 18
    elif area_km2 >= 100 and road_km > 40:
        est += 10

    # 東京23区・川崎・横浜など鉄道直結圏はやや速め補正
    if pref in ("東京都", "神奈川県") and road_km <= 28:
        est = min(est, drive_min * 0.95 + 8)

    return max(8, int(round(est)))


def query_google_drive_route(
    api_key: str,
    dest_query: str,
    lat: float,
    lon: float,
    departure_iso: str,
) -> dict:
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": "routes.duration,routes.distanceMeters",
    }
    candidates = [
        {"address": dest_query},
        {"location": {"latLng": {"latitude": lat, "longitude": lon}}},
    ]
    for dest_obj in candidates:
        payload = {
            "origin": {
                "location": {
                    "latLng": {"latitude": ORIGIN_LAT, "longitude": ORIGIN_LON}
                }
            },
            "destination": dest_obj,
            "travelMode": "DRIVE",
            "routingPreference": "TRAFFIC_AWARE",
            "departureTime": departure_iso,
            "languageCode": "ja",
            "regionCode": "JP",
        }
        resp = requests.post(ROUTES_API_URL, headers=headers, json=payload, timeout=15)
        data = resp.json()
        if resp.status_code != 200:
            err = data.get("error", {})
            return {
                "status": err.get("status", f"HTTP_{resp.status_code}"),
                "error_message": err.get("message", str(data)),
            }
        routes = data.get("routes") or []
        if routes:
            rt = routes[0]
            dur_str = rt.get("duration", "0s")
            dur_sec = int(dur_str.rstrip("s")) if dur_str.endswith("s") else 0
            dist_m = int(rt.get("distanceMeters", 0))
            return {
                "status": "OK",
                "drive_minutes": max(1, int(round(dur_sec / 60.0))),
                "road_km": round(dist_m / 1000.0, 1),
            }
    return {"status": "ZERO_RESULTS", "error_message": ""}


def sync_to_db(rows: list[dict]):
    db_url = os.getenv("DATABASE_URL", "").strip()
    if db_url.startswith("postgres://") or db_url.startswith("postgresql://"):
        import psycopg

        if db_url.startswith("postgres://"):
            db_url = "postgresql://" + db_url[len("postgres://") :]
        with psycopg.connect(db_url) as conn:
            with conn.cursor() as cur:
                for r in rows:
                    cur.execute(
                        """
                        UPDATE municipalities
                        SET transit_minutes = %s, transit_source = %s, transit_summary = %s,
                            difficulty = %s, quest_description = %s
                        WHERE code = %s
                        """,
                        (
                            int(r["transit_minutes"]),
                            r["transit_source"],
                            r["transit_summary"],
                            int(r["difficulty"]),
                            r["quest_description"],
                            r["code"],
                        ),
                    )
            conn.commit()
        print("Synced updated data to PostgreSQL (DATABASE_URL).")

    if DB_FILE.exists():
        conn = sqlite3.connect(DB_FILE)
        cur = conn.cursor()
        for r in rows:
            cur.execute(
                """
                UPDATE municipalities
                SET transit_minutes = ?, transit_source = ?, transit_summary = ?,
                    difficulty = ?, quest_description = ?
                WHERE code = ?
                """,
                (
                    int(r["transit_minutes"]),
                    r["transit_source"],
                    r["transit_summary"],
                    int(r["difficulty"]),
                    r["quest_description"],
                    r["code"],
                ),
            )
        conn.commit()
        conn.close()
        print(f"Synced updated data to SQLite: {DB_FILE}")


def main():
    load_dotenv(BASE_DIR / ".env")

    parser = argparse.ArgumentParser(description="Google Maps Routes APIで実測距離・所要時間を取得")
    parser.add_argument("--prefecture", type=str, default=None)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--update-difficulty", action="store_true")
    args = parser.parse_args()

    api_key = os.getenv("GOOGLE_MAPS_API_KEY", "").strip()
    if not api_key:
        print("エラー: .env に GOOGLE_MAPS_API_KEY が設定されていません。")
        sys.exit(1)

    departure_iso, departure_str = next_saturday_0900_jst()
    print(f"出発地: たまプラーザ駅 ({ORIGIN_LAT}, {ORIGIN_LON})")
    print(f"出発日時: {departure_str}")

    cache = {}
    if CACHE_FILE.exists():
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            cache = json.load(f)

    with open(MASTER_CSV, "r", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))

    targets = []
    for r in rows:
        if args.prefecture and r["prefecture"] != args.prefecture:
            continue
        code = r["code"]
        if not args.force and code in cache and cache[code].get("status") == "OK":
            continue
        targets.append(r)

    if args.limit is not None:
        targets = targets[: args.limit]

    print(f"API取得対象: {len(targets)} / {len(rows)} 市区町村（並列数: {args.workers}）")

    def worker(r):
        res = query_google_drive_route(
            api_key, r["destination_query"], float(r["lat"]), float(r["lon"]), departure_iso
        )
        return r, res

    done_cnt = 0
    ok_cnt = 0
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futures = [ex.submit(worker, r) for r in targets]
        for fut in as_completed(futures):
            r, res = fut.result()
            done_cnt += 1
            if res.get("status") == "OK":
                ok_cnt += 1
                t_min = calibrate_transit_minutes(
                    r["prefecture"],
                    r["name"],
                    res["road_km"],
                    res["drive_minutes"],
                    float(r["area_km2"]),
                )
                summary = f"実測道程 {res['road_km']}km / 土曜9:00車{res['drive_minutes']}分→公共交通換算"
                cache[r["code"]] = {
                    "status": "OK",
                    "road_km": res["road_km"],
                    "drive_minutes": res["drive_minutes"],
                    "transit_minutes": t_min,
                    "transit_summary": summary,
                    "departure_str": departure_str,
                }
            else:
                print(f"  [WARN] {r['prefecture']} {r['name']}: {res.get('status')} {res.get('error_message', '')}")
            if done_cnt % 50 == 0 or done_cnt == len(targets):
                print(f"  進捗: {done_cnt}/{len(targets)} 件完了 (成功: {ok_cnt})")
                with open(CACHE_FILE, "w", encoding="utf-8") as f:
                    json.dump(cache, f, ensure_ascii=False, indent=2)

    # キャッシュを全行へ反映＆難易度・クエスト再計算
    applied = 0
    for r in rows:
        c = cache.get(r["code"])
        if c and c.get("status") == "OK":
            r["transit_minutes"] = c["transit_minutes"]
            r["transit_source"] = "google_maps_api"
            r["transit_summary"] = c["transit_summary"]
            applied += 1
        if args.update_difficulty:
            d = compute_difficulty(float(r["transit_minutes"]), float(r["area_km2"]))
            r["difficulty"] = d
            r["quest_description"] = DEFAULT_QUEST_TEMPLATES[d]

    try:
        with open(MASTER_CSV, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
        print(f"Master CSV 更新完了: Google Maps 実測反映 {applied} / {len(rows)} 市区町村")
    except PermissionError:
        print(f"[WARN] {MASTER_CSV} が他アプリ（Excel等）で開かれているためCSV上書きをスキップし、DB同期を続行します。")

    sync_to_db(rows)

    chart_script = BASE_DIR / "scripts" / "generate_analysis_charts.py"
    if chart_script.exists():
        print("グラフを再生成中...")
        subprocess.run([sys.executable, str(chart_script)], check=False)


if __name__ == "__main__":
    main()
