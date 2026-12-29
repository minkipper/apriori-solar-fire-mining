"""이 컴퓨터에 저장된 조치원읍 지도를 함께 배포할 폴더(data/map_home)로 옮겨 담는다.

사용법: 서버를 켜 "조치원읍 저장을 마쳤습니다"가 나온 뒤, final 폴더에서
    python scripts/share_home_map.py
를 실행하고 data/map_home을 git에 올린다. API 키는 담기지 않으며, 가게 이름은 빼고 담는다.
"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import building_tiles as tiles  # noqa: E402


def main() -> int:
    ready = {tile: tiles.read_tile_file(tiles._tile_file(tile)) for tile in tiles.home_tiles()}
    missing = [tile for tile, data in ready.items() if data is None]
    if missing:
        print(f"아직 저장되지 않은 칸이 {len(missing)}개 있습니다. 서버를 켜서 '조치원읍 저장을 마쳤습니다'가 나온 뒤 다시 실행해 주세요.")
        return 1

    tiles.HOME_DIR.mkdir(parents=True, exist_ok=True)
    total = buildings = 0
    for (ix, iy), data in ready.items():
        for feat in data["features"]:
            feat["properties"]["fire_poi_names"] = []
        data["digest"] = tiles._digest(data["features"])
        data["code"] = tiles.CODE_VERSION
        body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        packed = gzip.compress(body, 9, mtime=0)  # 내용이 같으면 파일도 같게 해서 git에 헛변경이 생기지 않게 한다
        (tiles.HOME_DIR / f"{ix}_{iy}.json.gz").write_bytes(packed)
        total += len(packed)
        buildings += len(data["features"])
    print(f"조치원읍 {len(ready)}칸, 건물 {buildings:,}채를 data/map_home에 담았습니다. ({total / 1048576:.1f}MB)")
    partial = sum(not data["complete"] for data in ready.values())
    if partial:
        print(f"다만 {partial}칸은 가게나 건축물대장(지붕) 정보가 빠져 있습니다. python scripts/check_keys.py로 이유를 볼 수 있습니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
