"""폭염 규칙에 붙일 '그날 최고 체감온도·최고기온'을 시도별로 받아 data/heat_daily_tmax.json에 저장한다.

- 출처: Open-Meteo 과거 날씨(ERA5 재분석). 받는 일은 scripts/archive_weather.py (산불과 같은 도구, 같은 시도 대표 지점)
- 시도마다 대표 지점 1곳(도청·시청 부근)의 하루 최고 체감온도(feels)와 최고기온(tmax, °C)을 쓴다.
  기상청 폭염특보가 일 최고 체감온도 기준이라 판단·마이닝은 체감온도로 하고, 최고기온은 중대경보(39℃)와 비교용.
- 온열질환 데이터에는 기온이 없어서, mine_heat_rules.py가 발생일자 + 발생시도로 이 값을 찾아
  '체감:33-35도' 같은 품목으로 장바구니에 넣는다.

PC에서 한 번만 실행하면 된다 (인터넷 필요, 17번 요청, 1분 이내).
실행: python scripts/fetch_heat_weather.py [--start 2024-05-01] [--end 2025-09-30]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

try:
    from scripts import archive_weather
except ImportError:  # python scripts/fetch_heat_weather.py 로 바로 실행할 때
    import archive_weather

ROOT_DIR = Path(__file__).resolve().parent.parent
OUT_PATH = ROOT_DIR / "data" / "heat_daily_tmax.json"
VARIABLES = {"tmax": "temperature_2m_max", "feels": "apparent_temperature_max"}  # 저장 키 → Open-Meteo 변수
MONTHS = range(5, 10)  # 폭염대책기간(5-9월)만 저장


def build(by_sido: dict[str, archive_weather.Series], start: str, end: str) -> dict[str, Any]:
    """archive_weather.fetch_sido_daily 결과 → 저장할 모양 {"tmax": {시도: {날짜: 값}}, "feels": ...} (5-9월만)."""
    series = {
        key: {sido: {d: v for d, v in got[var].items() if int(d[5:7]) in MONTHS} for sido, got in by_sido.items()}
        for key, var in VARIABLES.items()
    }
    return {
        "source": "Open-Meteo Historical Weather API (ERA5), daily apparent_temperature_max, temperature_2m_max",
        "period": [start, end],
        "months": "5-9월",
        "points": archive_weather.points(),
        "note": "시도 대표 지점 1곳 값. 같은 시도 안 지역 차이는 반영하지 않음",
        **series,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="시도별 하루 최고 체감온도·최고기온 받기 (Open-Meteo 과거 날씨)")
    ap.add_argument("--start", default="2024-05-01")
    ap.add_argument("--end", default="2025-09-30")
    args = ap.parse_args()

    by_sido = archive_weather.fetch_sido_daily(args.start, args.end, list(VARIABLES.values()))
    OUT_PATH.write_text(json.dumps(build(by_sido, args.start, args.end), ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"저장: {OUT_PATH}")


if __name__ == "__main__":
    main()
