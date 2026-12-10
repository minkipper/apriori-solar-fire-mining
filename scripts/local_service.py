"""구 기준 홈(재난관리구): 서울의 구 하나를 기준으로 오늘 재난 상황을 모으고, 재난별 지도 데이터를 낸다.

화면 흐름 (docs/local-home.md)
  ① 홈  /api/local/home?gu=강남구   이 구의 재난 카드 (가장 나쁜 것부터), 시간표, 예방 안내
  ② 지도 /api/local/map?hazard=air&gu=강남구   25개 구 단계 + 고른 구의 자세한 설명

판단은 forecast_hazards의 HazardSpec을 그대로 쓴다. 재난을 추가하면(HAZARDS에 하나 더) 여기와 화면은
고치지 않아도 카드·지도 탭이 생긴다. 이 파일에서 바꿀 만한 것은 LOCAL_ORDER(카드 순서 기준)와
FIRE_CARD(건물 화재 지도로 가는 카드) 정도다.
"""

from __future__ import annotations

import logging
from typing import Any

from scripts import forecast_hazards as fh
from scripts import kst
from scripts import seoul_districts as sd

PLACE_SET = "seoul_gu"  # forecast_hazards.PLACE_SETS의 키
log = logging.getLogger(__name__)

# 같은 단계일 때 카드 순서. 여기 없는 재난은 뒤에 붙는다
LOCAL_ORDER = ("heat", "cold", "air", "rain", "wind", "dry")

# 화재는 예보가 아니라 건물 단위 지도(static/app.js)라서 단계 없이 지도로 가는 카드만 둔다
FIRE_CARD = {
    "key": "fire",
    "name": "화재",
    "icon": "🔥",
    "summary": "건물마다 화재 위험 점수를 지도에서 봐요 (지도를 크게 확대하면 보여요)",
}


def local_specs() -> list[fh.HazardSpec]:
    specs = {**fh.HAZARDS, "heat": fh.HEAT}
    order = [k for k in LOCAL_ORDER if k in specs] + [k for k in specs if k not in LOCAL_ORDER]
    return [specs[k] for k in order]


def _spec(key: str) -> fh.HazardSpec:
    for s in local_specs():
        if s.key == key:
            return s
    raise ValueError(f"알 수 없는 재난입니다: {key}")


def _in_season(spec: fh.HazardSpec, date: str) -> bool:
    return not spec.months or int(date[5:7]) in spec.months


def _season_text(months: tuple[int, ...]) -> str:
    return f"{months[0]}~{months[-1]}월" if months else ""


def _place_rank(spec: fh.HazardSpec, all_days: dict[str, list[dict[str, Any]]], gu: str) -> int | None:
    """오늘 primary 값으로 본 서울 25개 구 중 순위 (1 = 가장 나쁨). 값이 없으면 None."""
    if not spec.primary:
        return None

    def val(g: str) -> float | None:
        v = all_days[g][0]["values"].get(spec.primary) if all_days[g] else None
        return None if v is None else float(v)

    mine = val(gu)
    if mine is None:
        return None
    worse = [g for g in all_days if val(g) is not None and (val(g) < mine if spec.primary_lower_is_worse else val(g) > mine)]
    return len(worse) + 1


def _hazard_entry(spec: fh.HazardSpec, raw: dict[str, dict[str, Any]], days: list[str], gu: str) -> dict[str, Any]:
    """한 구·한 재난: 오늘·내일 단계, 시간별 그래프, 순위, 행동 요령."""
    all_days = {g: fh.evaluate_days(spec, raw.get(g, {}), days) for g in sd.GU_POINTS}
    today, *rest = all_days[gu] or [{"rank": -1, "level": "정보 없음", "display": "-", "values": {}}]
    season = _in_season(spec, days[0]) if days else True
    actions = []
    if today["rank"] >= 1:
        actions = spec.actions(fh.Reading(today["rank"], today["display"], today["values"], today.get("title")))
    return {
        "key": spec.key,
        "name": spec.name,
        "icon": spec.icon,
        "in_season": season,
        "season": _season_text(spec.months),
        "today": today,
        "tomorrow": rest[0] if rest else None,
        "hourly": fh.hourly_series(spec, raw.get(gu, {}), days[0]) if days else None,
        "place_rank": _place_rank(spec, all_days, gu),
        "place_count": len(sd.GU_POINTS),
        "actions": actions,
    }


def _raw(spec: fh.HazardSpec) -> dict[str, dict[str, Any]]:
    return fh.fetch_forecast(spec.api, PLACE_SET)


def _days(raw: dict[str, dict[str, Any]]) -> list[str]:
    return fh.forecast_days(next(iter(raw.values()), {}))


def get_places() -> dict[str, Any]:
    return {
        "default": sd.DEFAULT_GU,
        "sido": sd.SIDO,
        "boundaries": sd.BOUNDARY_URL,
        "places": [{"name": g, "lat": lat, "lon": lon} for g, (lat, lon) in sd.GU_POINTS.items()],
    }


def get_home(gu: str | None) -> dict[str, Any]:
    """이 구의 오늘 재난 카드. 순서: 단계가 높은 것 → LOCAL_ORDER. 철이 아니거나 낮음이면 ok 목록."""
    gu = sd.normalize_gu(gu)
    entries, errors, apis = [], [], set()
    last_exc: Exception | None = None
    for spec in local_specs():
        try:
            raw = _raw(spec)
            entries.append(_hazard_entry(spec, raw, _days(raw), gu))
            apis.add(spec.api)
        except Exception as exc:  # 대기질 서버만 안 될 때 등: 나머지 재난은 보여준다 (자세한 내용은 기록에만)
            log.warning("%s 예보 실패: %r", spec.key, exc)
            errors.append({"key": spec.key, "name": spec.name})
            last_exc = exc
    if not entries and errors:
        raise RuntimeError("모든 재난 예보를 받지 못했습니다.") from last_exc
    order = {s.key: k for k, s in enumerate(local_specs())}
    entries.sort(key=lambda e: (-(e["today"]["rank"] if e["in_season"] else -1), order[e["key"]]))
    watch = [e for e in entries if e["in_season"] and e["today"]["rank"] >= 1]
    calm = [e for e in entries if e not in watch]
    date = next((e["today"].get("date") for e in entries if e["today"].get("date")), None)
    return {
        "gu": gu,
        "sido": sd.SIDO,
        "date": date,
        "generated_at": kst.text(),
        "forecast": fh.forecast_info(PLACE_SET, *sorted(apis)),
        "top": watch[0]["key"] if watch else None,
        "watch": watch,
        "calm": calm,
        "fire": FIRE_CARD,
        "lat": sd.GU_POINTS[gu][0],
        "lon": sd.GU_POINTS[gu][1],
        "errors": errors,
        "footer": fh.FIXED_FOOTER,
    }


def get_map(key: str, gu: str | None) -> dict[str, Any]:
    """재난 하나의 서울 25개 구 단계 + 고른 구의 자세한 설명 (근거·주변 구 포함)."""
    spec = _spec(key)
    gu = sd.normalize_gu(gu)
    raw = _raw(spec)
    days = _days(raw)
    places = []
    for g, (lat, lon) in sd.GU_POINTS.items():
        per_day = fh.evaluate_days(spec, raw.get(g, {}), days)
        places.append({"name": g, "lat": lat, "lon": lon, "days": per_day})
    by_name = {p["name"]: p for p in places}
    detail = _hazard_entry(spec, raw, days, gu)
    worst = max(by_name[gu]["days"], key=lambda d: d["rank"]) if by_name[gu]["days"] else {}
    ctx = spec.context(sd.SIDO, worst) if spec.context and worst else {}
    detail.update(
        evidence=ctx.get("evidence"),
        facts=ctx.get("facts", []),
        context_title=spec.context_title if ctx else None,
        neighbors=[{"name": g, **by_name[g]["days"][0]} for g in sd.nearest(gu) if by_name[g]["days"]],
    )
    return {
        "hazard": spec.key,
        "name": spec.name,
        "icon": spec.icon,
        "gu": gu,
        "days": days,
        "levels": [{"rank": k, "level": spec.level_names[k], "rule": spec.level_rules[k]} for k in range(4)],
        "places": places,
        "detail": detail,
        "source": {"weather": spec.data_source, "basis": spec.basis},
        "note": spec.note,
        "footer": spec.footer,
        "forecast": fh.forecast_info(PLACE_SET, spec.api),
    }
