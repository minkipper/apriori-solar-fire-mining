"""전국 재난 탭의 목록과 진입점. 서버(server.py)와 알림(alert_service.py)은 이 파일만 부른다.

- 폭염: 환자 데이터 패턴 + 과거 날짜 보기가 있어서 따로 만든 heat_service를 쓴다.
- 나머지(한파·대설, 미세먼지, 호우, 강풍, 건조·산불): forecast_hazards.HAZARDS의 설정 하나씩.

탭 순서는 HAZARD_ORDER를 따른다. 새 재난은 forecast_hazards.HAZARDS에 추가하면 여기서 자동으로 뒤에 붙는다.
"""

from __future__ import annotations

from typing import Any

from scripts import forecast_hazards, heat_service

HEAT_META = {"key": "heat", "name": "폭염", "icon": "🌡️", "has_past": True, "past_label": "가장 더웠던 날"}


def list_hazards() -> list[dict[str, Any]]:
    return [HEAT_META] + [spec.meta() for spec in forecast_hazards.HAZARDS.values()]


def keys() -> set[str]:
    return {h["key"] for h in list_hazards()}


def get_overview(key: str, date: str | None = None) -> dict[str, Any]:
    if key == "heat":
        data = heat_service.get_overview(date)
        data["icon"] = HEAT_META["icon"]
        return data
    data = forecast_hazards.get_overview(key, date)
    data["icon"] = forecast_hazards.HAZARDS[key].icon
    return data


def alert_text(key: str, region: dict[str, Any], day: dict[str, Any], past: bool = False) -> str:
    if key == "heat":
        return heat_service.alert_text(region, day, past)
    return forecast_hazards.alert_text(key, region, day, past)
