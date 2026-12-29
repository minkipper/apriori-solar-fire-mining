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


def fetch_area() -> dict:
    """Fetch every tile and merge; a building on a tile border is kept once."""
    west, south, east, north = BBOX
    dx, dy = (east - west) / COLUMNS, (north - south) / ROWS
    features: dict[tuple, dict] = {}
    stations: dict[str, dict] = {}
    for col in range(COLUMNS):
        for row in range(ROWS):
            tile = vworld_service.get_viewport_dataset(
                west + col * dx, south + row * dy, west + (col + 1) * dx, south + (row + 1) * dy
            )
            if tile.get("too_many"):
                sys.exit("A tile has too many buildings; increase COLUMNS or ROWS. Nothing was saved.")
            for f in tile["buildings"]["features"]:
                p = f["properties"]
                features.setdefault((p["bd_mgt_sn"], p["centroid_lat"], p["centroid_lon"]), f)
            stations.update({s["name"]: s for s in tile["stations"]})
    merged = [features[k] for k in sorted(features, key=str)]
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
