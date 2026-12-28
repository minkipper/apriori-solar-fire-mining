"""지도에 쓰는 API가 하나씩 되는지 확인하고, 안 되면 이유를 알려 준다. 키는 화면에 보여 주지 않는다.

사용법: final 폴더에서 python scripts/check_keys.py
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import bldg_hub_service as hub  # noqa: E402
from scripts import building_tiles as tiles  # noqa: E402
from scripts import vworld_service as vworld  # noqa: E402

BOX = (127.297, 36.600, 127.301, 36.603)  # 조치원역 근처
HUB_PAGE = "https://www.data.go.kr/data/15134735/openapi.do"


def check(name: str, run: Callable[[], str]) -> bool:
    try:
        print(f"[됨]    {name}: {run()}")
        return True
    except Exception as exc:
        text = str(exc)
        for key in (vworld.load_vworld_config()[0], hub.load_bldg_hub_key()):
            if key:
                text = text.replace(key, "(키)")
        print(f"[안 됨] {name}: {text}")
        return False


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    if not tiles.has_key():
        print("[안 됨] .env에 VWORLD_API_KEY가 없습니다.")
        return 1
    key, domain = vworld.load_vworld_config()
    box = ",".join(map(str, BOX))
    dongs: set[tuple[str, str]] = set()

    def layer(code: str) -> str:
        features, _ = vworld._fetch_data_layer_bbox_checked(code, box, key, domain, 8)
        for feat in features:
            sn = str((feat.get("properties") or {}).get("bd_mgt_sn") or "")
            if len(sn) >= 19 and sn[:10].isdigit():
                dongs.add((hub.OLD_SIGUNGU_REMAP.get(sn[:5], sn[:5]), sn[5:10]))
        return f"{len(features)}채"

    def stations() -> str:
        found, ok = vworld.fetch_nearby_fire_stations(127.3, 36.6, key)
        if not ok:
            raise RuntimeError("검색에 응답이 없습니다")
        return f"{len(found)}곳"

    ok = [
        check("브이월드 건물 도형", lambda: layer("LT_C_SPBD")),
        check("브이월드 건물 정보", lambda: layer("LT_C_BLDGINFO")),
        check("브이월드 가게 검색", lambda: f"{len(vworld.fetch_fire_prone_pois(*BOX, key))}곳"),
        check("브이월드 119안전센터", stations),
    ]

    hub_key = hub.load_bldg_hub_key()
    if not hub_key:
        print("[없음]  건축물대장: .env에 BLDG_HUB_API_KEY가 없습니다. 없어도 지도는 되지만 지붕은 추정값으로 나옵니다.")
        return 0 if all(ok) else 1

    def dong(cd: tuple[str, str]) -> str:
        records: tuple[list[dict[str, Any]], int] = hub._fetch_dong_page(cd[0], cd[1], hub_key, 1)
        return f"전체 {records[1]:,}건"

    hub_ok = [check(f"건축물대장 (법정동 {cd[0]}{cd[1]})", lambda cd=cd: dong(cd)) for cd in sorted(dongs)[:4]]
    if not all(hub_ok):
        print(f"\n건축물대장은 공공데이터포털에서 따로 활용신청을 해야 합니다: {HUB_PAGE}")
        print("이미 했다면 마이페이지의 인증키가 .env의 BLDG_HUB_API_KEY와 같은지 확인해 주세요.")
    return 0 if all(ok + hub_ok) else 1


if __name__ == "__main__":
    sys.exit(main())
