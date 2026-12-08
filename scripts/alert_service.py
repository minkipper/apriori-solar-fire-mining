"""알림 초안 → 담당자 승인 (재난 시스템 설계 2단계의 시험판, 지금은 폭염만).

설계 원칙 (설계 문서 7장)
- 알림은 자동으로 나가지 않는다. 모두 '초안(draft)'으로 만들고 담당자가 승인해야 '승인됨(approved)'이 된다.
  실제 발송(문자·메일)은 아직 없다.
- 공식 재난문자가 아니라 '예방 안내'임을 문구에 밝힌다.
- 같은 시도·같은 날짜·같은 단계는 초안을 하나만 만든다 (중복 방지). 단계가 오르면 새 초안.
- 문구에는 계산된 숫자(기온, 배수, 패턴)만 쓴다. 나중에 Solar로 문구를 다듬더라도 숫자는 여기서 넘긴 것만 쓰게 한다.

승인 상태는 data/alerts_state.json에 저장한다 (git에 올리지 않음).
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
STATE_PATH = ROOT_DIR / "data" / "alerts_state.json"
MIN_RANK = 2  # '주의'(33도) 이상만 초안을 만든다

ACTIONS = {
    "경고": ["한낮(12-17시) 논밭·야외 작업 쉬기", "홀로 사는 어르신께 안부 전화·방문", "물을 자주 마시고 시원한 곳(무더위쉼터)에서 쉬기"],
    "주의": ["야외 작업은 이른 아침·저녁으로 옮기기", "어르신·어린이는 한낮 외출 줄이기", "어지럽거나 두통이 있으면 바로 그늘에서 쉬고 119"],
}

_lock = threading.Lock()


def _load_state() -> dict[str, Any]:
    if STATE_PATH.exists():
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    return {}


def _save_state(state: dict[str, Any]) -> None:
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def _pattern_text(items: list[str]) -> str:
    return " + ".join(i.split(":", 1)[1] if i.split(":", 1)[0] in ("장소", "시도", "실내외") else i.replace(":", " ") for i in items)


def draft_text(region: dict[str, Any], day: dict[str, Any], past: bool = False) -> str:
    """계산된 값만으로 만드는 알림 문구 (템플릿)."""
    when = day["date"]
    lines = [
        f"[폭염 {day['level']} 예방 안내] {when} {region['sido']} 낮 최고 {day['tmax']:.1f}도 {'기록 (과거 날짜로 시험)' if past else '예상'}",
    ]
    if day.get("vs_average"):
        lines.append(f"과거 기록에서 이 기온대의 하루 온열질환자는 평균의 {day['vs_average']}배였습니다.")
    pats = [p for p in region.get("patterns", []) if not any(i.startswith("시도:") for i in p["items"])][:2]
    if pats:
        lines.append("특히 " + ", ".join(_pattern_text(p["items"]) for p in pats) + " 조합에서 환자가 많았습니다.")
    lines += [f"- {a}" for a in ACTIONS.get(day["level"], [])]
    lines.append("※ 공식 재난문자가 아닌 예방 안내입니다.")
    return "\n".join(lines)


def build_drafts(overview: dict[str, Any]) -> list[dict[str, Any]]:
    """시도별 단계(heat_service.get_overview 결과)에서 '주의' 이상인 날마다 초안을 만든다."""
    with _lock:
        state = _load_state()
        drafts = []
        for region in overview.get("regions", []):
            for day in region["days"]:
                if day["rank"] < MIN_RANK or day["tmax"] is None:
                    continue
                aid = f"heat:{region['sido']}:{day['date']}:{day['level']}"
                saved = state.get(aid, {})
                drafts.append({
                    "id": aid,
                    "hazard": "heat",
                    "sido": region["sido"],
                    "date": day["date"],
                    "level": day["level"],
                    "rank": day["rank"],
                    "tmax": day["tmax"],
                    "text": saved.get("text") or draft_text(region, day, overview.get("mode") == "past"),
                    "status": saved.get("status", "draft"),
                    "decided_at": saved.get("decided_at"),
                })
        drafts.sort(key=lambda d: (d["status"] != "draft", -d["rank"], d["date"], d["sido"]))
        return drafts


def decide(alert_id: str, status: str, text: str | None = None) -> dict[str, Any]:
    """담당자 결정: approved(승인) 또는 dismissed(보류). 승인 때 고친 문구가 있으면 함께 저장."""
    if status not in ("approved", "dismissed", "draft"):
        raise ValueError("status는 approved, dismissed, draft 중 하나여야 합니다.")
    if not alert_id.startswith("heat:"):
        raise ValueError("알 수 없는 알림입니다.")
    with _lock:
        state = _load_state()
        entry = state.get(alert_id, {})
        entry.update(status=status, decided_at=time.strftime("%Y-%m-%d %H:%M"))
        if text:
            entry["text"] = text[:2000]
        state[alert_id] = entry
        _save_state(state)
        return {"id": alert_id, **entry}
