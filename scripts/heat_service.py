"""폭염 탭용 서버 로직: 시도별 최고기온(예보 또는 과거 날짜) × 온열질환 패턴 → 시도 위험 단계.

재난 시스템 설계의 '전국 상황판'을 폭염으로 먼저 시험한다. 화재는 건물 단위지만 온열질환 데이터는
시도·시군구 단위라, 여기서는 시도 17곳을 대표 지점 하나씩으로 본다.

- 규칙과 기온 구간별 환자 수: data/heat_rules_sample.json (mine_heat_rules.py)
- 과거 하루 최고기온: data/heat_daily_tmax.json (fetch_heat_weather.py)
- 예보: Open-Meteo 예보 API (키 불필요), 17곳을 한 번에 요청하고 30분 캐시

위험 단계는 기상청 폭염특보 기준 온도(33도 주의보, 35도 경보)를 그대로 따르고,
그 구간에서 실제로 환자가 평균의 몇 배 났는지(temperature_rate)를 근거로 함께 보여준다.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
RULES_PATH = ROOT_DIR / "data" / "heat_rules_sample.json"
TMAX_PATH = ROOT_DIR / "data" / "heat_daily_tmax.json"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
FORECAST_TTL_SEC = 1800.0

# 기온 구간 → 단계. 구간 이름은 mine_heat_rules.py의 TEMP_BANDS와 같다.
LEVELS = [
    (35.0, "기온:35도이상", "경고", 3),
    (33.0, "기온:33-35도", "주의", 2),
    (30.0, "기온:30-33도", "관심", 1),
    (-99.0, "기온:30도미만", "낮음", 0),
]

_lock = threading.Lock()
_forecast_cache: dict[str, Any] = {"at": 0.0, "data": None}


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _sido_points() -> dict[str, list[float]]:
    pts = _load_json(TMAX_PATH).get("points")
    if pts:
        return pts
    from scripts.korea_regions import SIDO_POINTS  # tmax 파일이 아직 없을 때

    return {k: list(v) for k, v in SIDO_POINTS.items()}


def level_for(tmax: float | None) -> dict[str, Any]:
    if tmax is None:
        return {"band": None, "level": "정보 없음", "rank": -1}
    for lower, band, name, rank in LEVELS:
        if tmax >= lower:
            return {"band": band, "level": name, "rank": rank}
    return {"band": "기온:30도미만", "level": "낮음", "rank": 0}


def _fetch_forecast(points: dict[str, list[float]]) -> dict[str, dict[str, float]]:
    """시도별 {날짜: 최고기온} (오늘, 내일)."""
    with _lock:
        if _forecast_cache["data"] and time.time() - _forecast_cache["at"] < FORECAST_TTL_SEC:
            return _forecast_cache["data"]
    names = list(points)
    params = urllib.parse.urlencode({
        "latitude": ",".join(str(points[n][0]) for n in names),
        "longitude": ",".join(str(points[n][1]) for n in names),
        "daily": "temperature_2m_max",
        "forecast_days": 2,
        "timezone": "Asia/Seoul",
    })
    req = urllib.request.Request(f"{FORECAST_URL}?{params}", headers={"User-Agent": "FireRiskMapVWorld/1.0"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if isinstance(data, dict):  # 지점이 하나면 리스트가 아니라 객체로 온다
        data = [data]
    out = {}
    for name, item in zip(names, data):
        daily = item.get("daily") or {}
        out[name] = {d: round(float(v), 1) for d, v in zip(daily.get("time", []), daily.get("temperature_2m_max", [])) if v is not None}
    with _lock:
        _forecast_cache.update(at=time.time(), data=out)
    return out


def _patterns_for(sido: str, band: str | None, rules: list[dict[str, Any]], limit: int = 3) -> list[dict[str, Any]]:
    """이 시도·기온 구간에서 보여줄 패턴: 기온 구간이 들어간 규칙 → 이 시도 규칙 → 지역과 무관한 규칙 순."""
    def has(rule, prefix):
        return any(i.startswith(prefix) for i in rule["items"])

    picked: list[dict[str, Any]] = []
    groups = [
        [r for r in rules if band and band in r["items"]],
        [r for r in rules if f"시도:{sido}" in r["items"]],
        [r for r in rules if not has(r, "시도:") and not has(r, "기온:")],
    ]
    for group in groups:
        for r in sorted(group, key=lambda r: -r["lift"]):
            if len(picked) >= limit:
                return picked
            if r not in picked:
                picked.append({"items": r["items"], "lift": r["lift"], "count": r["count"]})
    return picked


def hottest_day() -> str | None:
    """과거 기록에서 시도 평균 최고기온이 가장 높았던 날 (발표·시험용 기본 날짜)."""
    tmax = _load_json(TMAX_PATH).get("tmax") or {}
    totals: dict[str, list[float]] = {}
    for days in tmax.values():
        for d, v in days.items():
            totals.setdefault(d, []).append(v)
    if not totals:
        return None
    return max(totals, key=lambda d: sum(totals[d]) / len(totals[d]))


def get_overview(date: str | None = None) -> dict[str, Any]:
    """date가 없으면 오늘·내일 예보, 있으면 그 날짜의 과거 최고기온으로 시도별 단계를 낸다."""
    rules_data = _load_json(RULES_PATH)
    rules = rules_data.get("rules", [])
    rate = rules_data.get("temperature_rate", {})
    points = _sido_points()

    if date == "hottest":  # 과거 기록에서 가장 더웠던 날
        date = hottest_day()
        if not date:
            raise RuntimeError("과거 기온 파일이 없습니다. python scripts/fetch_heat_weather.py 를 먼저 실행하세요.")
    if date:
        past = _load_json(TMAX_PATH).get("tmax") or {}
        if not past:
            raise RuntimeError("과거 기온 파일이 없습니다. python scripts/fetch_heat_weather.py 를 먼저 실행하세요.")
        temps = {s: {date: past.get(s, {}).get(date)} for s in points}
        days = [date]
        mode = "past"
    else:
        temps = _fetch_forecast(points)
        days = sorted({d for v in temps.values() for d in v})[:2]
        mode = "forecast"

    regions = []
    for sido, (lat, lon) in points.items():
        per_day = []
        for d in days:
            t = temps.get(sido, {}).get(d)
            lv = level_for(t)
            r = rate.get(lv["band"] or "", {})
            per_day.append({"date": d, "tmax": t, **lv, "vs_average": r.get("vs_average"), "display": "-" if t is None else f"{t:.1f}°"})
        worst = max(per_day, key=lambda x: x["rank"])
        regions.append({
            "sido": sido,
            "lat": lat,
            "lon": lon,
            "days": per_day,
            "worst": worst,
            "evidence": f"이 기온 구간에서 시도 하루 환자 수는 평균의 {worst['vs_average']}배였어요" if worst.get("vs_average") else None,
            "patterns": _patterns_for(sido, worst["band"], rules),
        })
    regions.sort(key=lambda r: (-r["worst"]["rank"], -(r["worst"]["tmax"] or -99)))

    return {
        "hazard": "heat",
        "name": "폭염",
        "mode": mode,
        "days": days,
        "levels": [
            {
                "band": b,
                "level": n,
                "rank": k,
                "min_tmax": lo if lo > -99 else None,
                "vs_average": rate.get(b, {}).get("vs_average"),
                "rule": (f"{lo:.0f}° 이상" if lo > -99 else "30° 미만") + (f" · 환자 {rate[b]['vs_average']}배" if rate.get(b, {}).get("vs_average") else ""),
            }
            for lo, b, n, k in sorted(LEVELS, key=lambda x: x[3])
        ],
        "patterns_title": "주의할 사람·장소",
        "pattern_unit": "명",
        "regions": regions,
        "hottest_day": hottest_day(),
        "has_temperature_rules": bool(rate),
        "source": {
            "cases": rules_data.get("source"),
            "years": rules_data.get("years"),
            "n_cases": rules_data.get("n_cases"),
            "weather": "Open-Meteo 예보" if mode == "forecast" else "Open-Meteo 과거 날씨 (ERA5)",
        },
        "note": "시도 대표 지점 1곳 기준. 단계는 폭염특보 온도(33·35도)를 따르고, 배수는 그 기온 구간에서 시도 하루 환자 수가 평균의 몇 배였는지다.",
    }


# ── 알림 문구 (alert_service가 부른다) ──

ACTIONS = {
    "경고": ["한낮(12-17시) 논밭·야외 작업 쉬기", "홀로 사는 어르신께 안부 전화·방문", "물을 자주 마시고 시원한 곳(무더위쉼터)에서 쉬기"],
    "주의": ["야외 작업은 이른 아침·저녁으로 옮기기", "어르신·어린이는 한낮 외출 줄이기", "어지럽거나 두통이 있으면 바로 그늘에서 쉬고 119"],
}


def _pattern_text(items: list[str]) -> str:
    return " + ".join(i.split(":", 1)[1] if i.split(":", 1)[0] in ("장소", "시도", "실내외") else i.replace(":", " ") for i in items)


def alert_text(region: dict[str, Any], day: dict[str, Any], past: bool = False) -> str:
    """계산된 값(기온, 배수, 패턴)만으로 만드는 폭염 알림 문구 (템플릿)."""
    lines = [
        f"[폭염 {day['level']} 예방 안내] {day['date']} {region['sido']} 낮 최고 {day['tmax']:.1f}도 {'기록 (과거 날짜로 시험)' if past else '예상'}",
    ]
    if day.get("vs_average"):
        lines.append(f"과거 기록에서 이 기온대의 하루 온열질환자는 평균의 {day['vs_average']}배였습니다.")
    pats = [p for p in region.get("patterns", []) if not any(i.startswith("시도:") for i in p["items"])][:2]
    if pats:
        lines.append("특히 " + ", ".join(_pattern_text(p["items"]) for p in pats) + " 조합에서 환자가 많았습니다.")
    lines += [f"- {a}" for a in ACTIONS.get(day["level"], [])]
    lines.append("※ 공식 재난문자가 아닌 예방 안내입니다.")
    return "\n".join(lines)
