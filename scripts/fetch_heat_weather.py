"""폭염 규칙에 붙일 '그날 최고 체감온도·최고기온'을 시도별로 받아 data/heat_daily_tmax.json에 저장한다.

- 출처: Open-Meteo 과거 날씨(ERA5 재분석) https://open-meteo.com  (키 불필요, 무료)
  지도 서버가 실시간 날씨를 받는 것과 같은 서비스다(vworld_service.fetch_live_weather).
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
import time
import urllib.parse
import urllib.request
from pathlib import Path

try:
    from scripts.korea_regions import SIDO_POINTS
except ImportError:  # python scripts/fetch_heat_weather.py 로 바로 실행할 때
    from korea_regions import SIDO_POINTS

ROOT_DIR = Path(__file__).resolve().parent.parent
OUT_PATH = ROOT_DIR / "data" / "heat_daily_tmax.json"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"

# 시도 대표 지점은 재난 탭 전체가 함께 쓴다 (scripts/korea_regions.py)


VARIABLES = {"tmax": "temperature_2m_max", "feels": "apparent_temperature_max"}  # 저장 키 → Open-Meteo 변수


def fetch_daily(lat: float, lon: float, start: str, end: str) -> dict[str, dict[str, float]]:
    """{'tmax': {날짜: 값}, 'feels': {날짜: 값}} (5-9월만)."""
    params = urllib.parse.urlencode({
        "latitude": lat,
        "longitude": lon,
        "start_date": start,
        "end_date": end,
        "daily": ",".join(VARIABLES.values()),
        "timezone": "Asia/Seoul",
    })
    req = urllib.request.Request(f"{ARCHIVE_URL}?{params}", headers={"User-Agent": "FireRiskMapVWorld/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    daily = data.get("daily") or {}
    out: dict[str, dict[str, float]] = {key: {} for key in VARIABLES}
    for key, var in VARIABLES.items():
        for day, val in zip(daily.get("time", []), daily.get(var, [])):
            if val is not None and 5 <= int(day[5:7]) <= 9:  # 폭염대책기간(5-9월)만 저장
                out[key][day] = round(float(val), 1)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="시도별 하루 최고기온 받기 (Open-Meteo 과거 날씨)")
    ap.add_argument("--start", default="2024-05-01")
    ap.add_argument("--end", default="2025-09-30")
    args = ap.parse_args()

    series: dict[str, dict[str, dict[str, float]]] = {key: {} for key in VARIABLES}
    for i, (sido, (lat, lon)) in enumerate(SIDO_POINTS.items(), 1):
        for attempt in range(3):
            try:
                got = fetch_daily(lat, lon, args.start, args.end)
                for key in VARIABLES:
                    series[key][sido] = got[key]
                break
            except Exception as exc:  # 네트워크 일시 오류면 잠시 뒤 다시
                if attempt == 2:
                    raise SystemExit(f"{sido} 기온을 받지 못했습니다: {exc}")
                time.sleep(2 * (attempt + 1))
        print(f"[{i:2d}/{len(SIDO_POINTS)}] {sido}: {len(series['feels'][sido])}일")
        time.sleep(0.3)

    OUT_PATH.write_text(
        json.dumps(
            {
                "source": "Open-Meteo Historical Weather API (ERA5), daily apparent_temperature_max, temperature_2m_max",
                "period": [args.start, args.end],
                "months": "5-9월",
                "points": {k: list(v) for k, v in SIDO_POINTS.items()},
                "note": "시도 대표 지점 1곳 값. 같은 시도 안 지역 차이는 반영하지 않음",
                "tmax": series["tmax"],
                "feels": series["feels"],
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    print(f"저장: {OUT_PATH}")


if __name__ == "__main__":
    main()
