"""Save the buildings around Jochiwon station so that the map opens without a V-World key.

    python scripts/save_demo_snapshot.py    # needs VWORLD_API_KEY; writes data/demo_jochiwon.json.gz

Building data: MOLIT GIS building data via V-World (KOGL type 1, attribution required).
"""

from __future__ import annotations

import gzip
import json
import sys
from datetime import date
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts import vworld_service  # noqa: E402

BBOX = (127.2860, 36.5940, 127.3060, 36.6080)  # about 1.8 km x 1.6 km around the station
COLUMNS, ROWS = 4, 3  # one request may return at most 8,000 shapes, so the area is fetched in tiles


def _feature_quality(feat: dict) -> tuple[int, int, str]:
    p = feat["properties"]
    sn = str(p.get("bd_mgt_sn") or "")
    has_real_sn = 1 if (len(sn) >= 19 and sn[:19].isdigit()) else 0
    real_cnt = sum(bool(p.get(k)) for k in ("has_real_usage", "has_real_struct", "has_real_floors", "has_real_year", "has_real_roof"))
    return (has_real_sn, real_cnt, sn)


def _recompute_merged_neighbors_and_risk(merged: list[dict]) -> None:
    """타일 병합·중복 제거 후 최종 건물 집합 기준으로 인접 동수(20m)·출동조건·물리위험점수를 일괄 재계산한다."""
    if not merged:
        return
    geo_recs = [
        {"geom": f["geometry"], "lat": f["properties"]["centroid_lat"], "lon": f["properties"]["centroid_lon"]}
        for f in merged
    ]
    nb_counts = vworld_service.compute_polygon_neighbor_counts(geo_recs, radius_m=20.0)
    for f, nb_cnt in zip(merged, nb_counts):
        p = f["properties"]
        p["neighbor_count_30m"] = nb_cnt
        dist_st = float(p.get("dist_fire_station_m") or 0.0)
        dispatch_item = (
            "출동도착:7분이상" if (dist_st >= 2800 or (dist_st >= 2200 and nb_cnt >= 6)) else "출동도착:7분미만"
        )
        basket = list(p.get("static_basket") or [])
        if any(it.startswith("출동도착:") for it in basket):
            basket = [dispatch_item if it.startswith("출동도착:") else it for it in basket]
        else:
            basket.append(dispatch_item)
        p["static_basket"] = basket
        risk = vworld_service.compute_fire_risk(
            built_year=p.get("built_year") if p.get("has_real_year") else None,
            structure=str(p.get("structure") or ""),
            usage=str(p.get("usage") or ""),
            floors=int(p.get("floors") or 1),
            has_sprinkler=bool(p.get("has_sprinkler")),
            neighbor_count_30m=nb_cnt,
            dist_fire_station_m=dist_st,
            dist_hydrant_m=p.get("dist_hydrant_m"),
            fire_poi_count=int(p.get("fire_poi_count") or 0),
            fire_poi_score=int(p.get("fire_poi_score") or 0),
            sprinkler_tier=str(p.get("sprinkler_tier") or "none"),
        )
        p.update(risk)


def fetch_area() -> dict:
    """Fetch every tile and merge; duplicate polygons across tiles keep the richest real-ledger record once."""
    west, south, east, north = BBOX
    dx, dy = (east - west) / COLUMNS, (north - south) / ROWS
    features: dict[str, dict] = {}
    stations: dict[str, dict] = {}
    for col in range(COLUMNS):
        for row in range(ROWS):
            tile = vworld_service.get_viewport_dataset(
                west + col * dx, south + row * dy, west + (col + 1) * dx, south + (row + 1) * dy
            )
            if tile.get("too_many"):
                sys.exit("A tile has too many buildings; increase COLUMNS or ROWS. Nothing was saved.")
            for f in tile["buildings"]["features"]:
                gk = vworld_service.canonical_geometry_key(f["geometry"])
                prev = features.get(gk)
                if prev is None or _feature_quality(f) > _feature_quality(prev):
                    features[gk] = f
            stations.update({s["name"]: s for s in tile["stations"]})
    merged = sorted(
        features.values(),
        key=lambda f: (str(f["properties"]["bd_mgt_sn"]), f["properties"]["centroid_lat"], f["properties"]["centroid_lon"]),
    )
    _recompute_merged_neighbors_and_risk(merged)
    for i, f in enumerate(merged, 1):
        f["properties"]["id"] = i
    return {
        "buildings": {"type": "FeatureCollection", "metadata": {"building_count": len(merged), "bbox": list(BBOX)}, "features": merged},
        "stations": list(stations.values()),
        "meta": {"station_count": len(stations)},
    }


def main() -> None:
    data = fetch_area()
    features = data["buildings"]["features"]
    if not features:
        sys.exit("No buildings received; the existing snapshot was not changed.")
    data["buildings"]["metadata"].update(
        source_mode="저장된 데모", saved_on=date.today().isoformat(), source="국토교통부 GIS건물통합정보 · 브이월드 (공공누리 제1유형)"
    )
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    vworld_service.DEMO_SNAPSHOT_PATH.write_bytes(gzip.compress(raw, mtime=0))
    real = {k: sum(1 for f in features if f["properties"][k]) for k in ("has_real_usage", "has_real_struct", "has_real_floors", "has_real_year")}
    print(f"saved {len(features):,} buildings, {len(data['stations'])} stations; with real values: {real}")


if __name__ == "__main__":
    main()
