"""폭염 규칙에 붙일 '그날 최고기온'을 시도별로 받아 data/heat_daily_tmax.json에 저장한다.

- 출처: Open-Meteo 과거 날씨(ERA5 재분석) https://open-meteo.com  (키 불필요, 무료)
  지도 서버가 실시간 날씨를 받는 것과 같은 서비스다(vworld_service.fetch_live_weather).
- 시도마다 대표 지점 1곳(도청·시청 부근)의 하루 최고기온(°C)을 쓴다. 시험 단계라 시군구까지 나누지 않는다.
- 온열질환 데이터에는 기온이 없어서, mine_heat_rules.py가 발생일자 + 발생시도로 이 값을 찾아
  '기온:33-35도' 같은 품목으로 장바구니에 넣는다.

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

ROOT_DIR = Path(__file__).resolve().parent.parent
OUT_PATH = ROOT_DIR / "data" / "heat_daily_tmax.json"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"

# 시도 대표 지점 (도청·시청 부근, 위도·경도). 이름은 온열질환 데이터의 '발생시도'와 같게 쓴다.
SIDO_POINTS: dict[str, tuple[float, float]] = {
    "서울특별시": (37.5665, 126.9780),
    "부산광역시": (35.1796, 129.0756),
    "대구광역시": (35.8714, 128.6014),
    "인천광역시": (37.4563, 126.7052),
    "광주광역시": (35.1595, 126.8526),
    "대전광역시": (36.3504, 127.3845),
    "울산광역시": (35.5384, 129.3114),
    "세종특별자치시": (36.4800, 127.2890),
    "경기도": (37.2752, 127.0095),
    "강원특별자치도": (37.8813, 127.7298),
    "충청북도": (36.6357, 127.4917),
    "충청남도": (36.6588, 126.6728),
    "전라북도": (35.8203, 127.1088),
    "전라남도": (34.8161, 126.4629),
    "경상북도": (36.5760, 128.5056),
    "경상남도": (35.2383, 128.6924),
    "제주특별자치도": (33.4996, 126.5312),
}


def fetch_tmax(lat: float, lon: float, start: str, end: str) -> dict[str, float]:
    params = urllib.parse.urlencode({
        "latitude": lat,
        "longitude": lon,
        "start_date": start,
        "end_date": end,
        "daily": "temperature_2m_max",
        "timezone": "Asia/Seoul",
    })
    req = urllib.request.Request(f"{ARCHIVE_URL}?{params}", headers={"User-Agent": "FireRiskMapVWorld/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    daily = data.get("daily") or {}
    out = {}
    for day, val in zip(daily.get("time", []), daily.get("temperature_2m_max", [])):
        month = int(day[5:7])
        if val is not None and 5 <= month <= 9:  # 폭염대책기간(5-9월)만 저장
            out[day] = round(float(val), 1)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="시도별 하루 최고기온 받기 (Open-Meteo 과거 날씨)")
    ap.add_argument("--start", default="2024-05-01")
    ap.add_argument("--end", default="2025-09-30")
    args = ap.parse_args()

    tmax: dict[str, dict[str, float]] = {}
    for i, (sido, (lat, lon)) in enumerate(SIDO_POINTS.items(), 1):
        for attempt in range(3):
            try:
                tmax[sido] = fetch_tmax(lat, lon, args.start, args.end)
                break
            except Exception as exc:  # 네트워크 일시 오류면 잠시 뒤 다시
                if attempt == 2:
                    raise SystemExit(f"{sido} 기온을 받지 못했습니다: {exc}")
                time.sleep(2 * (attempt + 1))
        print(f"[{i:2d}/{len(SIDO_POINTS)}] {sido}: {len(tmax[sido])}일")
        time.sleep(0.3)

    OUT_PATH.write_text(
        json.dumps(
            {
                "source": "Open-Meteo Historical Weather API (ERA5), daily temperature_2m_max",
                "period": [args.start, args.end],
                "months": "5-9월",
                "points": {k: list(v) for k, v in SIDO_POINTS.items()},
                "note": "시도 대표 지점 1곳 값. 같은 시도 안 지역 차이는 반영하지 않음",
                "tmax": tmax,
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    print(f"저장: {OUT_PATH}")


if __name__ == "__main__":
    main()
