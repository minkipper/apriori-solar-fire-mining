"""알림 초안 → 담당자 승인 (재난 시스템 설계 2단계의 시험판). 전국 재난 탭의 모든 재난이 같은 흐름을 쓴다.

설계 원칙 (설계 문서 7장)
- 알림은 자동으로 나가지 않는다. 모두 '초안(draft)'으로 만들고 담당자가 승인해야 '승인됨(approved)'이 된다.
  실제 발송(문자·메일)은 아직 없다.
- 공식 재난문자가 아니라 '예방 안내'임을 문구에 밝힌다.
- 같은 재난·시도·날짜·단계는 초안을 하나만 만든다 (중복 방지). 단계가 오르면 새 초안.
- 문구에는 계산된 숫자(기온, 배수, 패턴)만 쓴다. 나중에 Solar로 문구를 다듬더라도 숫자는 여기서 넘긴 것만 쓰게 한다.
- 문구 템플릿은 재난마다 다르다: 폭염은 heat_service.alert_text, 나머지는 forecast_hazards의 설정.
  이 파일은 재난 종류를 모른다 (hazard_registry를 통해 부른다).

승인 상태는 data/alerts_state.json에 저장한다 (git에 올리지 않음).
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from scripts import hazard_registry, kst

ROOT_DIR = Path(__file__).resolve().parent.parent
STATE_PATH = ROOT_DIR / "data" / "alerts_state.json"
MIN_RANK = 2  # 단계 rank 2(주의·나쁨) 이상만 초안을 만든다
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

_lock = threading.Lock()
log = logging.getLogger(__name__)


def _load_state() -> dict[str, Any]:
    if not STATE_PATH.exists():
        return {}
    try:
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        if isinstance(state, dict):
            return state
    except (ValueError, OSError):
        pass
    # 깨진 파일: 지우지 않고 옆에 옮겨 두고(사람이 살펴볼 수 있게) 빈 상태로 시작한다
    broken = STATE_PATH.with_name(f"{STATE_PATH.stem}.broken-{int(time.time())}.json")
    STATE_PATH.replace(broken)
    log.warning("알림 승인 상태 파일이 깨져 %s로 옮기고 새로 시작합니다", broken.name)
    return {}


def _save_state(state: dict[str, Any]) -> None:
    # 임시 파일에 다 쓴 뒤 바꿔 끼운다: 쓰는 도중 꺼져도 원래 파일이 반쯤 쓰인 채로 남지 않는다
    tmp = STATE_PATH.with_name(STATE_PATH.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, STATE_PATH)


def build_drafts(overview: dict[str, Any]) -> list[dict[str, Any]]:
    """재난 개요(hazard_registry.get_overview 결과)에서 '주의' 이상인 시도·날짜마다 초안을 만든다."""
    hazard = overview.get("hazard", "heat")
    with _lock:
        state = _load_state()
        drafts = []
        for region in overview.get("regions", []):
            for day in region["days"]:
                if day["rank"] < MIN_RANK:
                    continue
                aid = f"{hazard}:{region['sido']}:{day['date']}:{day['level']}"
                saved = state.get(aid, {})
                drafts.append({
                    "id": aid,
                    "hazard": hazard,
                    "sido": region["sido"],
                    "date": day["date"],
                    "level": day["level"],
                    "rank": day["rank"],
                    "display": day.get("display", ""),
                    "text": saved.get("text") or hazard_registry.alert_text(hazard, region, day, overview.get("mode") == "past"),
                    "status": saved.get("status", "draft"),
                    "decided_at": saved.get("decided_at"),
                })
        drafts.sort(key=lambda d: (d["status"] != "draft", -d["rank"], d["date"], d["sido"]))
        return drafts


def decide(alert_id: str, status: str, text: str | None = None) -> dict[str, Any]:
    """담당자 결정: approved(승인) 또는 dismissed(보류). 승인 때 고친 문구가 있으면 함께 저장."""
    if status not in ("approved", "dismissed", "draft"):
        raise ValueError("status는 approved, dismissed, draft 중 하나여야 합니다.")
    parts = alert_id.split(":")  # build_drafts가 만든 '재난:시도:날짜:단계'
    if len(parts) != 4 or parts[0] not in hazard_registry.keys() or not DATE_RE.fullmatch(parts[2]):
        raise ValueError("알 수 없는 알림입니다.")
    with _lock:
        state = _load_state()
        entry = state.get(alert_id, {})
        entry.update(status=status, decided_at=kst.text())  # 한국 시간
        if text:
            entry["text"] = text[:2000]
        state[alert_id] = entry
        _save_state(state)
        return {"id": alert_id, **entry}
