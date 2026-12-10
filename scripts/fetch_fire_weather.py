"""산불 규칙에 붙일 '그날 실효습도'를 계산하려고 시도별 하루 습도·풍속을 받아 data/fire_daily_weather.json에 저장한다.

- 출처: Open-Meteo 과거 날씨(ERA5 재분석) https://open-meteo.com  (키 불필요, 무료)
  폭염의 fetch_heat_weather.py와 같은 서비스, 같은 시도 대표 지점(scripts/korea_regions.py)이다.
- 변수: 일평균 상대습도(relative_humidity_2m_mean), 하루 최대 풍속(wind_speed_10m_max, m/s)
- 실효습도는 최근 5일 습도로 계산하므로 산불 통계 시작일(2022-01-01)보다 4일 앞부터 받는다.
- mine_wildfire_rules.py가 발생일 + 시도로 실효습도를 찾아 '실효습도:25-35' 같은 품목으로 붙인다.

PC에서 한 번만 실행하면 된다 (인터넷 필요, 17번 요청, 1분 이내).
실행: python scripts/fetch_fire_weather.py [--start 2021-12-28] [--end 2025-09-30]
그다음: python scripts/mine_wildfire_rules.py
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

try:
    from scripts.korea_regions import SIDO_POINTS
except ImportError:  # python scripts/fetch_fire_weather.py 로 바로 실행할 때
    from korea_regions import SIDO_POINTS

ROOT_DIR = Path(__file__).resolve().parent.parent
OUT_PATH = ROOT_DIR / "data" / "fire_daily_weather.json"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
VARIABLES = ("relative_humidity_2m_mean", "wind_speed_10m_max")


def fetch_daily(lat: float, lon: float, start: str, end: str) -> dict[str, dict[str, float]]:
    """변수 → {날짜: 값}."""
    params = urllib.parse.urlencode({
        "latitude": lat,
        "longitude": lon,
        "start_date": start,
        "end_date": end,
        "daily": ",".join(VARIABLES),
        "wind_speed_unit": "ms",
        "timezone": "Asia/Seoul",
    })
    req = urllib.request.Request(f"{ARCHIVE_URL}?{params}", headers={"User-Agent": "FireRiskMapVWorld/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        daily = json.loads(resp.read().decode("utf-8")).get("daily") or {}
    days = daily.get("time", [])
    return {v: {d: round(float(x), 1) for d, x in zip(days, daily.get(v, [])) if x is not None} for v in VARIABLES}


def main() -> None:
    ap = argparse.ArgumentParser(description="시도별 하루 습도·풍속 받기 (Open-Meteo 과거 날씨)")
    ap.add_argument("--start", default="2021-12-28")
    ap.add_argument("--end", default="2025-09-30")
    args = ap.parse_args()

    out: dict[str, dict[str, dict[str, float]]] = {v: {} for v in VARIABLES}
    for i, (sido, (lat, lon)) in enumerate(SIDO_POINTS.items(), 1):
        for attempt in range(3):
            try:
                got = fetch_daily(lat, lon, args.start, args.end)
                break
            except Exception as exc:  # 네트워크 일시 오류면 잠시 뒤 다시
                if attempt == 2:
                    raise SystemExit(f"{sido} 날씨를 받지 못했습니다: {exc}")
                time.sleep(2 * (attempt + 1))
        for v in VARIABLES:
            out[v][sido] = got[v]
        print(f"[{i:2d}/{len(SIDO_POINTS)}] {sido}: {len(got[VARIABLES[0]])}일")
        time.sleep(0.3)

    OUT_PATH.write_text(
        json.dumps(
            {
                "source": "Open-Meteo Historical Weather API (ERA5), daily " + ", ".join(VARIABLES),
                "period": [args.start, args.end],
                "points": {k: list(v) for k, v in SIDO_POINTS.items()},
                "note": "시도 대표 지점 1곳 값. 실효습도는 mine_wildfire_rules.py가 이 습도로 계산한다",
                "daily": out,
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    print(f"저장: {OUT_PATH}")


if __name__ == "__main__":
    main()
