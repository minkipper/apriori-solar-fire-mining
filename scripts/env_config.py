"""설정값 읽기: 환경변수가 먼저, 없으면 저장소 맨 위 .env 파일 (.env는 git에 올리지 않는다, .env.example 참고)."""

from __future__ import annotations

import os
from pathlib import Path

ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


def read_env_file(path: Path | None = None) -> dict[str, str]:
    """'이름=값' 줄을 읽는다 (기본은 ENV_PATH). 빈 줄과 #로 시작하는 줄은 건너뛴다."""
    path = path or ENV_PATH
    values: dict[str, str] = {}
    if path.exists():
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, value = line.split("=", 1)
            values[name.strip()] = value.strip()
    return values


def env_value(name: str, default: str = "") -> str:
    """환경변수 name, 없으면 .env의 name, 둘 다 없으면 default."""
    return os.environ.get(name) or read_env_file().get(name, default)
