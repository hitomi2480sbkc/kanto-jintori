"""
OpenStreetMap (Overpass API) から関東1都6県の鉄道路線と駅を取得し、
以下の4カテゴリに分類して超軽量な地図表示用データを生成するスクリプト。
  - jr:            JR（JR東日本・JR東海・新幹線等）
  - subway:        地下鉄（東京メトロ・都営地下鉄・横浜市営地下鉄・埼玉高速鉄道等）
  - major_private: 大手私鉄（東急・小田急・京王・京急・西武・東武・京成・相鉄）
  - other_private: その他私鉄（TX・りんかい線・モノレール・地方私鉄等）

出力:
  - data/kanto_railways.geojson  (カテゴリ別4本の最適化済みMultiLineString)
  - data/kanto_stations.json     ([[lat, lon, category], ...] のコンパクト配列)
"""

import json
from pathlib import Path

import requests
from shapely.geometry import LineString, mapping
from shapely.ops import linemerge, unary_union

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

# 関東1都6県をカバーするバウンディングボックス (south, west, north, east)
BBOX = "34.85,138.35,37.15,140.95"

OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]

SUBWAY_KEYWORDS = [
    "東京メトロ", "東京地下鉄", "tokyo metro",
    "東京都交通局", "都営", "toei",
    "横浜市交通局", "横浜市営", "yokohama municipal",
    "埼玉高速鉄道", "saitama railway",
]

JR_KEYWORDS = [
    "jr東日本", "jr東海", "jr east", "jr central", "jr ",
    "東日本旅客鉄道", "東海旅客鉄道", "east japan railway", "central japan railway",
    "新幹線", "shinkansen",
]

MAJOR_PRIVATE_KEYWORDS = [
    "東急", "tokyu",
    "小田急", "odakyu",
    "京王", "keio",
    "京浜急行", "京急", "keikyu",
    "西武", "seibu",
    "東武", "tobu",
    "京成", "keisei",
    "相模鉄道", "相鉄", "sotetsu",
]


def classify_railway(tags: dict) -> str:
    railway_type = (tags.get("railway") or "").lower()
    blob = " ".join(
        str(tags.get(k, ""))
        for k in ("operator", "operator:en", "operator:ja", "network", "network:en", "name", "name:en")
    ).lower()

    # 1. 地下鉄（都営・東京メトロ・横浜市営・埼玉高速、または railway=subway）
    if railway_type == "subway":
        return "subway"
    for kw in SUBWAY_KEYWORDS:
        if kw in blob:
            # 東京都交通局の都電荒川線・日暮里舎人ライナーはその他私鉄扱い
            if "荒川" in blob or "さくらトラム" in blob or "舎人" in blob or railway_type in ("tram", "light_rail"):
                return "other_private"
            return "subway"

    # 2. JR
    for kw in JR_KEYWORDS:
        if kw in blob:
            return "jr"

    # 3. 大手私鉄（関東8社）
    for kw in MAJOR_PRIVATE_KEYWORDS:
        if kw in blob:
            return "major_private"

    # 4. その他私鉄
    return "other_private"


def query_overpass(ql: str) -> dict:
    last_err = None
    headers = {
        "User-Agent": "KantoJintoriMapBuilder/1.0 (contact: local-dev)",
        "Accept": "application/json",
    }
    for url in OVERPASS_ENDPOINTS:
        try:
            print(f"Querying {url} ...")
            resp = requests.post(url, data={"data": ql}, headers=headers, timeout=120)
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            print(f"  Failed on {url}: {e}")
            last_err = e
    raise RuntimeError(f"All Overpass endpoints failed: {last_err}")


def round_coords(obj, ndigits=4):
    if isinstance(obj, list):
        if obj and isinstance(obj[0], (int, float)):
            return [round(x, ndigits) for x in obj]
        return [round_coords(x, ndigits) for x in obj]
    return obj


def build_railways():
    # 旅客鉄道路線（側線・車庫・貨物専用線を除外）
    ql_ways = f"""
    [out:json][timeout:90];
    (
      way["railway"~"^(rail|subway|light_rail|monorail)$"]["service"!~"^(yard|siding|spur|crossover)$"]["usage"!~"^(freight|industrial|military)$"]({BBOX});
    );
    out tags geom;
    """
    data = query_overpass(ql_ways)
    elements = data.get("elements", [])
    print(f"Fetched {len(elements)} railway way segments.")

    by_cat: dict[str, list[LineString]] = {
        "jr": [],
        "subway": [],
        "major_private": [],
        "other_private": [],
    }

    for el in elements:
        geom = el.get("geometry")
        if not geom or len(geom) < 2:
            continue
        tags = el.get("tags") or {}
        cat = classify_railway(tags)
        coords = [(pt["lon"], pt["lat"]) for pt in geom]
        by_cat[cat].append(LineString(coords))

    features = []
    for cat in ("other_private", "major_private", "subway", "jr"):
        lines = by_cat[cat]
        if not lines:
            continue
        print(f"Merging & simplifying {cat}: {len(lines)} raw segments...")
        merged = linemerge(unary_union(lines))
        simplified = merged.simplify(0.00045, preserve_topology=True)
        geom_dict = mapping(simplified)
        geom_dict["coordinates"] = round_coords(geom_dict["coordinates"], 4)
        features.append(
            {
                "type": "Feature",
                "properties": {"category": cat},
                "geometry": geom_dict,
            }
        )

    out_path = DATA_DIR / "kanto_railways.geojson"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(
            {"type": "FeatureCollection", "features": features},
            f,
            ensure_ascii=False,
            separators=(",", ":"),
        )
    print(f"Saved railways GeoJSON: {out_path} ({out_path.stat().st_size / 1024:.1f} KB)")


def build_stations():
    ql_nodes = f"""
    [out:json][timeout:60];
    (
      node["railway"="station"]({BBOX});
    );
    out body;
    """
    data = query_overpass(ql_nodes)
    elements = data.get("elements", [])
    print(f"Fetched {len(elements)} station nodes.")

    # カテゴリ別・近接重複（約120mグリッド）を統合して軽量化
    seen = set()
    stations = []
    for el in elements:
        lat = el.get("lat")
        lon = el.get("lon")
        if lat is None or lon is None:
            continue
        tags = el.get("tags") or {}
        # 貨物駅を除外
        if tags.get("station") == "freight" or tags.get("usage") == "freight":
            continue
        cat = classify_railway(tags)
        grid_key = (round(lat / 0.0012), round(lon / 0.0012), cat)
        if grid_key in seen:
            continue
        seen.add(grid_key)
        stations.append([round(lat, 4), round(lon, 4), cat])

    out_path = DATA_DIR / "kanto_stations.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(stations, f, ensure_ascii=False, separators=(",", ":"))
    print(f"Saved stations JSON: {out_path} ({len(stations)} stations, {out_path.stat().st_size / 1024:.1f} KB)")


if __name__ == "__main__":
    build_railways()
    build_stations()
