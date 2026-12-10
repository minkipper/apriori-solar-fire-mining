"""한국 시간(KST, UTC+9). 서버 컴퓨터의 시간대와 상관없이 화면과 기록의 시각을 한국 시간으로 쓴다.

zoneinfo("Asia/Seoul") 대신 고정 오프셋을 쓴다: 한국은 서머타임이 없고, Windows에는 시간대 자료(tzdata)가 없을 수 있다.
"""

from __future__ import annotations

import datetime as dt

KST = dt.timezone(dt.timedelta(hours=9), "KST")


def now() -> dt.datetime:
    return dt.datetime.now(KST)


def text(timestamp: float | None = None) -> str:
    """'2026-12-10 14:05' 꼴. timestamp(time.time() 값)가 없으면 지금."""
    moment = now() if timestamp is None else dt.datetime.fromtimestamp(timestamp, KST)
    return moment.strftime("%Y-%m-%d %H:%M")
