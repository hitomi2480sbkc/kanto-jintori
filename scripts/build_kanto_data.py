"""
関東1都6県（政令指定都市は区単位・東京都島嶼部除外）の
国土数値情報GeoJSONをダウンロード・統合し、面積・代表座標・初期推定所要時間・
難易度ランク付きマスタCSVおよびGeoJSONを生成するスクリプト。
"""

import csv
import json
import math
import urllib.request
from pathlib import Path
from shapely.geometry import shape, mapping, Polygon, MultiPolygon
from shapely.ops import unary_union

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

# 関東1都6県の都道府県コードと名称
KANTO_PREFS = [
    ("08", "茨城県"),
    ("09", "栃木県"),
    ("10", "群馬県"),
    ("11", "埼玉県"),
    ("12", "千葉県"),
    ("13", "東京都"),
    ("14", "神奈川県"),
]

# 東京都島嶼部の全国地方公共団体コード（除外対象）
TOKYO_ISLAND_CODES = {
    "13361",  # 大島町
    "13362",  # 利島村
    "13363",  # 新島村
    "13364",  # 神津島村
    "13381",  # 三宅村
    "13382",  # 御蔵島村
    "13401",  # 八丈町
    "13402",  # 青ヶ島村
    "13421",  # 小笠原村
}

# たまプラーザ駅（東急田園都市線）の座標
TAMA_PLAZA_LAT = 35.5772
TAMA_PLAZA_LON = 139.5582

GEOJSON_URL_TEMPLATE = (
    "https://raw.githubusercontent.com/smartnews-smri/japan-topography/"
    "main/data/municipality/geojson/s0010/N03-21_{pref_code}_210101.json"
)

# 難易度ごとのデフォルトクエスト例（近場ほど高難度・遠方ほど簡単）
DEFAULT_QUEST_TEMPLATES = {
    1: "【★1 電車通過OK】電車に乗ったままでもクリア可能！GPSのスクリーンショットなど、その市区町村にいることが分かる証拠をゲームマスターに送信！",
    2: "【★2 駅周辺】電車を降りて、駅近くのランドマーク（商店街・公園・観光案内板・役所・役場・消防署・警察・交番など）の写真を撮影して送信！",
    3: "【★3 現地買い物】★2（駅近くのランドマーク撮影）に加えて、現地のお店（コンビニ可）で1品購入し、商品・レシートの写真を送信！",
    4: "【★4 観光・グルメ】市区町村内の観光地またはグルメの写真を合計2枚撮影して送信！",
    5: "【★5 地域満喫】★4（観光地またはグルメの写真計2枚）に加えて、現地のお店で1品購入（コンビニ不可）し、証拠写真とレシートを送信！",
}


def ring_geodesic_area_m2(coords) -> float:
    """WGS84楕円体近似に基づくポリゴンリングの面積（m²）を計算する。"""
    if len(coords) < 4:
        return 0.0
    # 関東付近（緯度約35.8度）のWGS84局所メートル換算
    lat_avg = math.radians(sum(c[1] for c in coords[:-1]) / (len(coords) - 1))
    # WGS84パラメータ
    a = 6378137.0
    e2 = 0.00669437999014
    sin_lat = math.sin(lat_avg)
    denom = math.sqrt(1.0 - e2 * sin_lat * sin_lat)
    # 緯度1度・経度1度あたりのメートル
    m_per_rad_lat = a * (1.0 - e2) / (denom ** 3)
    m_per_rad_lon = a * math.cos(lat_avg) / denom

    area = 0.0
    for i in range(len(coords) - 1):
        lon1, lat1 = math.radians(coords[i][0]), math.radians(coords[i][1])
        lon2, lat2 = math.radians(coords[i + 1][0]), math.radians(coords[i + 1][1])
        x1, y1 = lon1 * m_per_rad_lon, lat1 * m_per_rad_lat
        x2, y2 = lon2 * m_per_rad_lon, lat2 * m_per_rad_lat
        area += x1 * y2 - x2 * y1
    return abs(area) / 2.0


def geometry_area_km2(geom) -> float:
    """Shapely Polygon / MultiPolygon の面積を km² で返す。"""
    def poly_area(p: Polygon) -> float:
        a = ring_geodesic_area_m2(list(p.exterior.coords))
        for interior in p.interiors:
            a -= ring_geodesic_area_m2(list(interior.coords))
        return max(a, 0.0)

    if isinstance(geom, Polygon):
        return poly_area(geom) / 1e6
    elif isinstance(geom, MultiPolygon):
        return sum(poly_area(p) for p in geom.geoms) / 1e6
    return 0.0


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """2点間の直線距離（km）を計算する。"""
    r = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlon / 2) ** 2
    )
    return 2 * r * math.asin(math.sqrt(a))


def estimate_transit_minutes(pref: str, name: str, dist_km: float, area_km2: float) -> int:
    """
    Google Maps API取得前の初期ベースライン推定所要時間（分）。
    たまプラーザ駅（横浜市青葉区）起点・土曜朝8:30出発を想定した簡易モデル。
    実測値は scripts/fetch_transit_times.py で上書きされる。
    """
    if name == "横浜市青葉区":
        return 5
    # 都心・沿線近接補正
    if dist_km < 8:
        base = 12 + dist_km * 2.2
    elif dist_km < 25:
        base = 18 + dist_km * 1.95
    elif dist_km < 60:
        base = 28 + dist_km * 1.55
    else:
        base = 38 + dist_km * 1.38

    # 面積が大きい山間部・郊外自治体は駅から中心部/バス乗換のペナルティを加算
    if area_km2 > 200:
        base += 22
    elif area_km2 > 100:
        base += 12
    elif area_km2 > 50 and dist_km > 40:
        base += 8

    # 房総半島・北関東遠隔地の乗換補正
    if pref in ("茨城県", "栃木県", "群馬県") and dist_km > 85:
        base += 10
    if pref == "千葉県" and dist_km > 55:
        base += 12

    return max(5, int(round(base)))


def compute_difficulty(transit_min: float, area_km2: float) -> int:
    """
    近場（所要時間が短い）ほど高難易度・遠方ほど簡単＋面積が大きいほどやや難しめに調整。
    """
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


def get_office_query(pref: str, name: str) -> str:
    """Google Maps APIの目的地検索に使う代表地点名（役所・役場）。"""
    if name.endswith("区"):
        return f"{pref}{name}役所"
    elif name.endswith("市"):
        return f"{pref}{name}役所"
    elif name.endswith("町") or name.endswith("村"):
        return f"{pref}{name}役場"
    return f"{pref}{name}"


def main():
    grouped = {}  # code -> {pref, city_group, name, geoms: []}

    for pref_code, pref_name in KANTO_PREFS:
        url = GEOJSON_URL_TEMPLATE.format(pref_code=pref_code)
        print(f"Downloading {pref_name} ({pref_code})...")
        with urllib.request.urlopen(url, timeout=30) as resp:
            raw = json.loads(resp.read().decode("utf-8"))

        for feat in raw["features"]:
            props = feat.get("properties") or {}
            code = props.get("N03_007")
            if not code:
                continue
            if code in TOKYO_ISLAND_CODES:
                continue
            geom_raw = feat.get("geometry")
            if not geom_raw:
                continue

            n03_003 = props.get("N03_003") or ""
            n03_004 = props.get("N03_004") or ""

            # 政令指定都市は「横浜市青葉区」のように市名＋区名にする
            if n03_003.endswith("市") and n03_004.endswith("区"):
                full_name = f"{n03_003}{n03_004}"
            else:
                full_name = n03_004 or n03_003

            if code not in grouped:
                grouped[code] = {
                    "code": code,
                    "prefecture": pref_name,
                    "name": full_name,
                    "geoms": [],
                }
            grouped[code]["geoms"].append(shape(geom_raw))

    print(f"Total Kanto municipalities (excluding Tokyo islands): {len(grouped)}")

    features = []
    rows = []

    for code in sorted(grouped.keys()):
        item = grouped[code]
        merged = unary_union(item["geoms"])
        area_km2 = round(geometry_area_km2(merged), 2)

        # 代表座標（ポリゴン内部に入る点を保証）
        centroid = merged.centroid
        rep_pt = centroid if merged.contains(centroid) else merged.representative_point()
        lat = round(rep_pt.y, 6)
        lon = round(rep_pt.x, 6)

        dist_km = round(haversine_km(TAMA_PLAZA_LAT, TAMA_PLAZA_LON, lat, lon), 2)
        est_min = estimate_transit_minutes(item["prefecture"], item["name"], dist_km, area_km2)
        diff = compute_difficulty(est_min, area_km2)
        office_query = get_office_query(item["prefecture"], item["name"])

        row = {
            "code": code,
            "prefecture": item["prefecture"],
            "name": item["name"],
            "area_km2": area_km2,
            "lat": lat,
            "lon": lon,
            "distance_km": dist_km,
            "transit_minutes": est_min,
            "transit_source": "estimated",
            "transit_summary": "推定値（Google Maps API未取得）",
            "destination_query": office_query,
            "difficulty": diff,
            "quest_title": f"{item['name']}クエスト",
            "quest_description": DEFAULT_QUEST_TEMPLATES[diff],
        }
        rows.append(row)

        features.append(
            {
                "type": "Feature",
                "properties": {
                    "code": code,
                    "prefecture": item["prefecture"],
                    "name": item["name"],
                    "area_km2": area_km2,
                    "lat": lat,
                    "lon": lon,
                },
                "geometry": mapping(merged),
            }
        )

    # GeoJSON保存
    geojson_out = DATA_DIR / "kanto_municipalities.geojson"
    with open(geojson_out, "w", encoding="utf-8") as f:
        json.dump(
            {"type": "FeatureCollection", "features": features},
            f,
            ensure_ascii=False,
            separators=(",", ":"),
        )
    print(f"Saved GeoJSON: {geojson_out} ({geojson_out.stat().st_size / 1024:.1f} KB)")

    # マスタCSV保存
    csv_out = DATA_DIR / "municipalities_master.csv"
    fieldnames = list(rows[0].keys())
    with open(csv_out, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Saved Master CSV: {csv_out} ({len(rows)} rows)")

    # 都県別集計を表示
    by_pref = {}
    for r in rows:
        p = r["prefecture"]
        by_pref.setdefault(p, [0, 0.0])
        by_pref[p][0] += 1
        by_pref[p][1] += r["area_km2"]
    for p, (cnt, area) in by_pref.items():
        print(f"  {p}: {cnt} 市区町村, 総面積 {area:,.1f} km²")


if __name__ == "__main__":
    main()
