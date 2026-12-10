"""폭염 탭용 서버 로직: 시도별 체감온도(예보 또는 과거 날짜) → 단계, 여기에 온열질환 패턴을 근거로 붙인다.

- 단계 판단은 forecast_hazards.eval_heat 한 곳에서 한다 (구 기준 홈과 같은 판단).
  기상청 폭염특보 기준: 일 최고 체감온도 33℃(주의보)·35℃(경보)가 2일 이상, 중대경보는 체감 38℃·기온 39℃.
- 예보: forecast_hazards.fetch_forecast("weather") (다른 재난과 같은 요청, 30분 캐시)
- 과거 날짜: data/heat_daily_tmax.json (fetch_heat_weather.py). 체감온도("feels")가 없는 옛 파일이면 최고기온으로 대신한다.
- 근거: data/heat_rules_sample.json (mine_heat_rules.py) 의 체감온도 구간별 환자 수 배수, 조건 쌍 패턴.

시도 17곳을 대표 지점 하나씩으로 본다 (scripts/korea_regions.py).
"""

from __future__ import annotations

import json
from datetime import date as Date, timedelta
from pathlib import Path
from typing import Any

from scripts import forecast_hazards as fh
from scripts.korea_regions import SIDO_POINTS

ROOT_DIR = Path(__file__).resolve().parent.parent
RULES_PATH = ROOT_DIR / "data" / "heat_rules_sample.json"
TMAX_PATH = ROOT_DIR / "data" / "heat_daily_tmax.json"

# 근거(환자 수 배수)를 찾을 온도 구간. mine_heat_rules.TEMP_EDGES와 같은 경계여야 한다 (tests/test_hazards.py가 확인)
BAND_EDGES = fh.HEAT_THRESHOLDS  # 30, 33, 35


def band_for(value: float | None, prefix: str) -> str | None:
    """온도 → 구간 이름 ('체감:33-35도'). prefix는 규칙 파일의 temperature_basis ('체감' 또는 옛 파일의 '기온')."""
    if value is None:
        return None
    lo, mid, hi = (int(t) for t in BAND_EDGES)
    if value < lo:
        return f"{prefix}:{lo}도미만"
    if value < mid:
        return f"{prefix}:{lo}-{mid}도"
    if value < hi:
        return f"{prefix}:{mid}-{hi}도"
    return f"{prefix}:{hi}도이상"


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _patterns_for(sido: str, band: str | None, rules: list[dict[str, Any]], limit: int = 3) -> list[dict[str, Any]]:
    """이 시도·기온 구간에서 보여줄 패턴: 기온 구간이 들어간 규칙 → 이 시도 규칙 → 지역과 무관한 규칙 순."""
    def has(rule, prefix):
        return any(i.startswith(prefix) for i in rule["items"])

    picked: list[dict[str, Any]] = []
    groups = [
        [r for r in rules if band and band in r["items"]],
        [r for r in rules if f"시도:{sido}" in r["items"]],
        [r for r in rules if not has(r, "시도:") and not has(r, "기온:") and not has(r, "체감:")],
    ]
    for group in groups:
        for r in sorted(group, key=lambda r: -r["lift"]):
            if len(picked) >= limit:
                return picked
            if r not in picked:
                picked.append({"items": r["items"], "lift": r["lift"], "count": r["count"]})
    return picked


def _archive() -> dict[str, Any]:
    return _load_json(TMAX_PATH)


def hottest_day() -> str | None:
    """과거 기록에서 시도 평균 (체감)온도가 가장 높았던 날 (발표·시험용 기본 날짜)."""
    data = _archive()
    series = data.get("feels") or data.get("tmax") or {}
    totals: dict[str, list[float]] = {}
    for days in series.values():
        for d, v in days.items():
            totals.setdefault(d, []).append(v)
    if not totals:
        return None
    return max(totals, key=lambda d: sum(totals[d]) / len(totals[d]))


def _archive_raw(sido: str, day: str) -> dict[str, Any]:
    """과거 기록 파일에서 그날 앞뒤 하루씩을 Open-Meteo 응답 모양으로 (eval_heat에 그대로 넣으려고)."""
    data = _archive()
    d0 = Date.fromisoformat(day)
    dates = [(d0 + timedelta(days=k)).isoformat() for k in (-1, 0, 1)]
    daily: dict[str, list] = {"time": dates}
    for key, var in (("feels", "apparent_temperature_max"), ("tmax", "temperature_2m_max")):
        series = (data.get(key) or {}).get(sido)
        if series:
            daily[var] = [series.get(d) for d in dates]
    return {"daily": daily}


def get_overview(date: str | None = None) -> dict[str, Any]:
    """date가 없으면 오늘·내일 예보, 있으면 그 날짜의 과거 기록으로 시도별 단계를 낸다."""
    rules_data = _load_json(RULES_PATH)
    rules = rules_data.get("rules", [])
    rate = rules_data.get("temperature_rate", {})
    basis = rules_data.get("temperature_basis", "기온")  # 옛 규칙 파일은 최고기온 구간

    if date == "hottest":  # 과거 기록에서 가장 더웠던 날
        date = hottest_day()
        if not date:
            raise RuntimeError("과거 기온 파일이 없습니다. python scripts/fetch_heat_weather.py 를 먼저 실행하세요.")
    if date:
        if not _archive():
            raise RuntimeError("과거 기온 파일이 없습니다. python scripts/fetch_heat_weather.py 를 먼저 실행하세요.")
        raws = {s: _archive_raw(s, date) for s in SIDO_POINTS}
        days = [date]
        mode = "past"
    else:
        raws = fh.fetch_forecast("weather", "sido")
        days = fh.forecast_days(next(iter(raws.values()), {}))
        mode = "forecast"

    regions = []
    for sido, (lat, lon) in SIDO_POINTS.items():
        per_day = fh.evaluate_days(fh.HEAT, raws.get(sido, {}), days)
        for d in per_day:
            v = d["values"]
            band = band_for(v.get("feels") if basis == "체감" else v.get("tmax"), basis)
            r = rate.get(band or "", {})
            d.update(band=band, vs_average=r.get("vs_average"), rate=r if r.get("clear") else None)
        worst = max(per_day, key=lambda x: (x["rank"], x["values"].get("feels") or x["values"].get("tmax") or -99))
        regions.append({
            "sido": sido,
            "lat": lat,
            "lon": lon,
            "days": per_day,
            "worst": worst,
            # 95% 구간이 1배를 포함하면 근거로 말하지 않는다 (basket_rules.band_rates의 clear)
            "evidence": f"이 {'체감온도' if basis == '체감' else '기온'} 구간에서 시도 하루 환자 수는 {fh.rate_text(worst['rate'])}였어요"
            if worst.get("rate")
            else None,
            "patterns": _patterns_for(sido, worst.get("band"), rules),
        })
    regions.sort(key=lambda r: (-r["worst"]["rank"], -(r["worst"]["values"].get("feels") or r["worst"]["values"].get("tmax") or -99)))

    names = fh.HEAT.level_names
    return {
        "hazard": "heat",
        "name": "폭염",
        "mode": mode,
        "days": days,
        "levels": [
            {
                "rank": k,
                "level": names[k],
                "rule": fh.HEAT.level_rules[k],
            }
            for k in range(4)
        ],
        "patterns_title": "주의할 사람·장소",
        "pattern_unit": "명",
        "regions": regions,
        "hottest_day": hottest_day(),
        "has_temperature_rules": bool(rate) and basis == "체감",
        "source": {
            "cases": rules_data.get("source"),
            "years": rules_data.get("years"),
            "n_cases": rules_data.get("n_cases"),
            "weather": "Open-Meteo 예보" if mode == "forecast" else "Open-Meteo 과거 날씨 (ERA5)",
            "basis": fh.HEAT.basis,
        },
        "note": "시도 대표 지점 1곳 기준. " + fh.HEAT.note + " 배수는 그 체감온도 구간에서 시도 하루 환자 수가 평균의 몇 배였는지다.",
        "forecast": fh.forecast_info("sido", "weather") if mode == "forecast" else None,
    }


# ── 알림 문구 (alert_service가 부른다) ──


def _pattern_text(items: list[str]) -> str:
    return " + ".join(i.split(":", 1)[1] if i.split(":", 1)[0] in ("장소", "시도", "실내외") else i.replace(":", " ") for i in items)


def alert_text(region: dict[str, Any], day: dict[str, Any], past: bool = False) -> str:
    """계산된 값(체감온도, 배수, 패턴)만으로 만드는 폭염 알림 문구 (템플릿)."""
    reading = fh.Reading(day["rank"], day["display"], day["values"], day.get("title"))
    title = reading.title or "폭염"
    lines = [
        f"[{title} {day['level']} 예방 안내] {day['date']} {region['sido']} {fh.describe_heat(reading)} {'기록 (과거 날짜로 시험)' if past else '예상'}",
    ]
    if day.get("rate"):
        lines.append(f"과거 기록에서 이 온도대의 하루 온열질환자는 {fh.rate_text(day['rate'])}였습니다.")
    pats = [p for p in region.get("patterns", []) if not any(i.startswith("시도:") for i in p["items"])][:2]
    if pats:
        lines.append("특히 " + ", ".join(_pattern_text(p["items"]) for p in pats) + " 조합에서 환자가 많았습니다.")
    lines += [f"- {a}" for a in fh.actions_heat(reading)]
    lines.append(fh.FIXED_FOOTER)
    return "\n".join(lines)
