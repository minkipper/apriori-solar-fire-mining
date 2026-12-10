"""Open-Meteo 과거 날씨(ERA5 재분석)를 시도 대표 지점마다 받는 공용 도구. https://open-meteo.com (키 불필요, 무료)

폭염(fetch_heat_weather.py)과 산불(fetch_fire_weather.py)이 함께 쓴다. 시도 대표 지점은 scripts/korea_regions.py.
새 재난에 과거 날씨가 필요하면 fetch_sido_daily(시작, 끝, [변수...])를 부르고 저장 모양만 정하면 된다.
"""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from collections.abc import Sequence

try:
    from scripts.korea_regions import SIDO_POINTS
except ImportError:  # python scripts/fetch_*.py 로 바로 실행할 때
    from korea_regions import SIDO_POINTS

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
RETRIES = 3
PAUSE_SEC = 0.3  # 무료 서비스라 지점 사이에 잠깐 쉰다

Series = dict[str, dict[str, float]]  # 변수 → {날짜: 값}


def fetch_daily(lat: float, lon: float, start: str, end: str, variables: Sequence[str], **extra: str) -> Series:
    """한 지점의 하루 값. extra는 Open-Meteo 추가 설정 (예: wind_speed_unit="ms"). 빈 값(None)은 뺀다."""
    params = urllib.parse.urlencode({
        "latitude": lat,
        "longitude": lon,
        "start_date": start,
        "end_date": end,
        "daily": ",".join(variables),
        **extra,
        "timezone": "Asia/Seoul",
    })
    req = urllib.request.Request(f"{ARCHIVE_URL}?{params}", headers={"User-Agent": "FireRiskMapVWorld/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        daily = json.loads(resp.read().decode("utf-8")).get("daily") or {}
    days = daily.get("time", [])
    return {v: {d: round(float(x), 1) for d, x in zip(days, daily.get(v, [])) if x is not None} for v in variables}


def fetch_sido_daily(start: str, end: str, variables: Sequence[str], **extra: str) -> dict[str, Series]:
    """시도마다 fetch_daily (일시 오류면 RETRIES번까지 다시). 결과: 시도 → 변수 → {날짜: 값}."""
    out: dict[str, Series] = {}
    for i, (sido, (lat, lon)) in enumerate(SIDO_POINTS.items(), 1):
        for attempt in range(RETRIES):
            try:
                out[sido] = fetch_daily(lat, lon, start, end, variables, **extra)
                break
            except Exception as exc:  # 네트워크 일시 오류면 잠시 뒤 다시
                if attempt == RETRIES - 1:
                    raise SystemExit(f"{sido} 날씨를 받지 못했습니다: {exc}")
                time.sleep(2 * (attempt + 1))
        print(f"[{i:2d}/{len(SIDO_POINTS)}] {sido}: {len(out[sido][variables[0]])}일")
        time.sleep(PAUSE_SEC)
    return out


def points() -> dict[str, list[float]]:
    """저장 파일에 남기는 시도 대표 지점."""
    return {k: list(v) for k, v in SIDO_POINTS.items()}
