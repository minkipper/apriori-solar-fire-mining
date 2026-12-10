"""산불 규칙에 붙일 '그날 실효습도'를 계산하려고 시도별 하루 습도·풍속을 받아 data/fire_daily_weather.json에 저장한다.

- 출처: Open-Meteo 과거 날씨(ERA5 재분석). 받는 일은 scripts/archive_weather.py (폭염과 같은 도구, 같은 시도 대표 지점)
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
from pathlib import Path
from typing import Any

try:
    from scripts import archive_weather
except ImportError:  # python scripts/fetch_fire_weather.py 로 바로 실행할 때
    import archive_weather

ROOT_DIR = Path(__file__).resolve().parent.parent
OUT_PATH = ROOT_DIR / "data" / "fire_daily_weather.json"
VARIABLES = ("relative_humidity_2m_mean", "wind_speed_10m_max")


def build(by_sido: dict[str, archive_weather.Series], start: str, end: str) -> dict[str, Any]:
    """archive_weather.fetch_sido_daily 결과 → 저장할 모양 {"daily": {변수: {시도: {날짜: 값}}}}."""
    return {
        "source": "Open-Meteo Historical Weather API (ERA5), daily " + ", ".join(VARIABLES),
        "period": [start, end],
        "points": archive_weather.points(),
        "note": "시도 대표 지점 1곳 값. 실효습도는 mine_wildfire_rules.py가 이 습도로 계산한다",
        "daily": {v: {sido: got[v] for sido, got in by_sido.items()} for v in VARIABLES},
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="시도별 하루 습도·풍속 받기 (Open-Meteo 과거 날씨)")
    ap.add_argument("--start", default="2021-12-28")
    ap.add_argument("--end", default="2025-09-30")
    args = ap.parse_args()

    by_sido = archive_weather.fetch_sido_daily(args.start, args.end, VARIABLES, wind_speed_unit="ms")
    OUT_PATH.write_text(json.dumps(build(by_sido, args.start, args.end), ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"저장: {OUT_PATH}")


if __name__ == "__main__":
    main()
