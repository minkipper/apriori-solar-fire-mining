"""브이월드 키 없이 지도를 띄우는 데모 모드용 데이터.

`python server.py --demo`로 실행하면 브이월드 대신 레포에 저장된 조치원읍 건물 스냅샷
(`data/jochiwon_buildings.geojson`, 브이월드에서 미리 받아 둔 8,490동)과 소방 거점
(`data/jochiwon_infra.geojson`)을 화면 영역(bbox)만큼 잘라서 돌려준다.
점수 계산(PCY 장바구니, 정적 위험도)은 스냅샷을 만들 때 이미 끝나 있고,
번짐 위험(개인화 PageRank)만 실제 모드처럼 화면 안 건물로 다시 계산한다.
"""

from __future__ import annotations

import copy
import json
import threading
import time
from pathlib import Path
from typing import Any

from scripts import vworld_service

ROOT_DIR = Path(__file__).resolve().parent.parent
BUILDINGS_PATH = ROOT_DIR / "data" / "jochiwon_buildings.geojson"
INFRA_PATH = ROOT_DIR / "data" / "jochiwon_infra.geojson"

# 데모 데이터가 있는 곳: 조치원읍 중심
DEMO_CENTER = {"lat": 36.6035, "lon": 127.2915, "zoom": 17}

# 브이월드 배경지도 대신 쓰는 키 없는 타일 ({z}/{x}/{y} 순서는 아래 tile_redirect_url에서 맞춘다)
_DEMO_TILES = {
    "Base": "https://a.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}.png",
    "white": "https://a.basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png",
    "midnight": "https://a.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}.png",
    "Satellite": "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    "Hybrid": "https://a.basemaps.cartocdn.com/rastertiles/voyager_only_labels/{z}/{x}/{y}.png",
}

_LOCK = threading.Lock()
_DATA: dict[str, Any] | None = None


def _load() -> dict[str, Any]:
    global _DATA
    with _LOCK:
        if _DATA is not None:
            return _DATA
        buildings = json.loads(BUILDINGS_PATH.read_text(encoding="utf-8"))
        infra = json.loads(INFRA_PATH.read_text(encoding="utf-8"))
        stations = []
        for feat in infra.get("features", []):
            p = feat.get("properties") or {}
            if p.get("kind") != "fire_station":
                continue
            lon, lat = feat["geometry"]["coordinates"]
            stations.append({
                "name": p.get("name", ""),
                "type": p.get("station_type", "119안전센터"),
                "lat": lat,
                "lon": lon,
                "address": p.get("address", ""),
                "source": p.get("source", "OSM 실측"),
            })
        _DATA = {
            "features": buildings.get("features", []),
            "metadata": buildings.get("metadata", {}),
            "stations": stations,
        }
        return _DATA


def tile_redirect_url(layer: str, z: str, y: str, x: str) -> str | None:
    """브이월드 WMTS 경로(/{layer}/{z}/{y}/{x})를 키 없는 공개 타일 주소로 바꾼다."""
    tpl = _DEMO_TILES.get(layer)
    if not tpl:
        return None
    return tpl.format(z=z, y=y, x=x)


def get_demo_viewport(min_lon: float, min_lat: float, max_lon: float, max_lat: float) -> dict[str, Any]:
    """저장된 조치원읍 스냅샷에서 화면 영역 안 건물만 골라 실제 모드와 같은 형식으로 돌려준다."""
    t0 = time.perf_counter()
    data = _load()

    features: list[dict[str, Any]] = []
    for feat in data["features"]:
        p = feat["properties"]
        if min_lon <= p["centroid_lon"] <= max_lon and min_lat <= p["centroid_lat"] <= max_lat:
            f = copy.deepcopy(feat)
            fp = f["properties"]
            # 화기업소 POI는 브이월드 검색이 필요해서 데모에서는 비워 둔다.
            fp.setdefault("fire_poi_count", 0)
            fp.setdefault("fire_poi_score", 0)
            fp.setdefault("fire_poi_types", [])
            fp.setdefault("fire_poi_names", [])
            features.append(f)

    spread_stats = vworld_service.compute_spread_pagerank([f["properties"] for f in features])
    elapsed = round(time.perf_counter() - t0, 2)
    ledger = sum(1 for f in features if f["properties"].get("has_real_ledger"))

    return {
        "buildings": {
            "type": "FeatureCollection",
            "metadata": {
                "source_mode": "데모: 저장된 조치원읍 스냅샷 (" + data["metadata"].get("source_mode", "") + ")",
                "building_count": len(features),
                "ledger_matched": ledger,
                "elapsed_sec": elapsed,
                "bbox": [min_lon, min_lat, max_lon, max_lat],
            },
            "features": features,
        },
        "stations": data["stations"],
        "meta": {
            "total_buildings": len(features),
            "spread_pagerank": spread_stats,
            "ledger_matched": ledger,
            "fire_poi_total": 0,
            "elapsed_sec": elapsed,
            "station_count": len(data["stations"]),
            "demo": True,
        },
    }


def search_demo_places(query: str, size: int = 8) -> list[dict[str, Any]]:
    """데모 모드 검색: 저장된 건물의 이름·주소·리 이름에서 찾는다."""
    q = query.strip()
    if not q:
        return []
    data = _load()
    results: list[dict[str, Any]] = []
    seen: set[str] = set()

    # 리 이름이면 그 리 건물들의 가운데로 이동
    ri_points: dict[str, list[tuple[float, float]]] = {}
    for feat in data["features"]:
        p = feat["properties"]
        ri = p.get("subdistrict") or ""
        if ri and q in ri:
            ri_points.setdefault(ri, []).append((p["centroid_lat"], p["centroid_lon"]))
    for ri, pts in ri_points.items():
        results.append({
            "title": f"조치원읍 {ri}",
            "address": f"세종특별자치시 조치원읍 {ri} (건물 {len(pts):,}동)",
            "category": "리",
            "lat": round(sum(a for a, _ in pts) / len(pts), 6),
            "lon": round(sum(b for _, b in pts) / len(pts), 6),
        })
        seen.add(f"조치원읍 {ri}")

    for st in data["stations"]:
        if len(results) >= size:
            break
        if q in st["name"] and st["name"] not in seen:
            seen.add(st["name"])
            results.append({"title": st["name"], "address": st["address"], "category": "소방", "lat": st["lat"], "lon": st["lon"]})

    for feat in data["features"]:
        if len(results) >= size:
            break
        p = feat["properties"]
        name = p.get("name") or ""
        addr = p.get("address") or ""
        if (p.get("has_real_name") and q in name) or q in addr:
            title = name if p.get("has_real_name") and name else addr
            if title in seen:
                continue
            seen.add(title)
            results.append({
                "title": title,
                "address": addr,
                "category": p.get("usage", ""),
                "lat": p["centroid_lat"],
                "lon": p["centroid_lon"],
            })
    return results[:size]
