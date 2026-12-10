"""구 기준 홈(재난관리구)이 쓰는 서울 25개 구 목록, 대표 지점, 경계 파일.

- 대표 지점: 구 경계(data/seoul_gu.geojson)의 무게중심. 예보는 구마다 이 1곳으로 받는다.
  경계 파일을 바꾸면 tests/test_local.py가 '지점이 자기 구 안에 있는지'를 확인해 준다.
- 경계: 통계청 2013 센서스용 행정구역경계(서울 시군구, 단순화본)를
  github.com/southkorea/seoul-maps (Apache-2.0)에서 받아 좌표를 소수 5자리로 줄인 것.
  서울 25개 구 경계는 1995년 이후 바뀌지 않았다.
- 다른 도시로 넓힐 때는 이 파일과 같은 모양(이름 → (위도, 경도), 경계 GeoJSON)을 하나 더 만들고
  scripts/local_service.py의 PLACE_SET만 바꾸면 된다 (docs/local-home.md).
"""

from __future__ import annotations

import math
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
BOUNDARY_PATH = ROOT_DIR / "data" / "seoul_gu.geojson"
BOUNDARY_URL = "data/seoul_gu.geojson"  # 화면이 받는 주소 (server.py PUBLIC_DATA에 들어 있어 공개됨)

SIDO = "서울특별시"  # 시도 단위 근거(산불·산사태 통계)를 찾을 때 쓰는 이름
DEFAULT_GU = "강남구"  # 처음 열 때 기준 구. 화면에서 바꾸면 브라우저에 저장된다

# 구 대표 지점 (위도, 경도): 행정구역 코드 순서
GU_POINTS: dict[str, tuple[float, float]] = {
    "종로구": (37.5915, 126.9798),
    "중구": (37.5573, 126.9979),
    "용산구": (37.5296, 126.9823),
    "성동구": (37.5485, 127.0434),
    "광진구": (37.5438, 127.0888),
    "동대문구": (37.5792, 127.0574),
    "중랑구": (37.5952, 127.0951),
    "성북구": (37.6030, 127.0201),
    "강북구": (37.6407, 127.0132),
    "도봉구": (37.6664, 127.0345),
    "노원구": (37.6493, 127.0774),
    "은평구": (37.6170, 126.9310),
    "서대문구": (37.5746, 126.9411),
    "마포구": (37.5555, 126.9119),
    "양천구": (37.5220, 126.8583),
    "강서구": (37.5583, 126.8266),
    "구로구": (37.4918, 126.8589),
    "금천구": (37.4577, 126.9034),
    "영등포구": (37.5174, 126.9121),
    "동작구": (37.4968, 126.9544),
    "관악구": (37.4644, 126.9481),
    "서초구": (37.4710, 127.0332),
    "강남구": (37.4945, 127.0648),
    "송파구": (37.5023, 127.1174),
    "강동구": (37.5484, 127.1490),
}


def normalize_gu(name: str | None) -> str:
    """'강남', '강남구', ' 강남구 ' → '강남구'. 모르는 이름이면 ValueError."""
    n = (name or "").strip()
    if not n:
        return DEFAULT_GU
    if n in GU_POINTS:
        return n
    if n + "구" in GU_POINTS:
        return n + "구"
    raise ValueError(f"서울의 구 이름이 아닙니다: {n}")


def _km(a: tuple[float, float], b: tuple[float, float]) -> float:
    dlat = (a[0] - b[0]) * 111.0
    dlon = (a[1] - b[1]) * 111.0 * math.cos(math.radians((a[0] + b[0]) / 2))
    return math.hypot(dlat, dlon)


def nearest(gu: str, k: int = 3) -> list[str]:
    """대표 지점이 가까운 구 k곳 (자기 자신 제외). '주변 구' 비교에 쓴다."""
    here = GU_POINTS[gu]
    others = sorted((g for g in GU_POINTS if g != gu), key=lambda g: _km(here, GU_POINTS[g]))
    return others[:k]
