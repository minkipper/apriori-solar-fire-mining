"""건물 화재가 신고부터 큰불 잡기(초진), 완전 진화(완진)까지 걸린 시간을 센다.

12시간 시뮬레이션에 적은 '148,335건의 절반이 17분, 97%가 3시간 안에 꺼졌다'의 근거다.
사용법: final 폴더에서 python scripts/check_burn_time.py
"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.mine_pcy_rules import iter_nfds_rows, resolve_nfds_path  # noqa: E402


def minutes(row: dict[str, str], column: str) -> float:
    begun, ended = (datetime.strptime((row[c] or "")[:14], "%Y%m%d%H%M%S") for c in ("RCPT_DT", column))
    return (ended - begun).total_seconds() / 60


def main() -> None:
    fires: list[tuple[float, float]] = []
    total = 0
    for row in iter_nfds_rows(resolve_nfds_path()):
        if (row.get("FIRE_TYPE_NM") or "").strip() != "건축,구조물":
            continue
        total += 1
        try:
            under, out = minutes(row, "BGNN_POTFR_DT"), minutes(row, "PRFECT_POTFR_DT")
        except ValueError:
            continue
        if min(under, out) >= 0 and out <= 60 * 24 * 30:  # 순서가 거꾸로거나 한 달이 넘으면 입력 실수로 본다
            fires.append((under, out))
    print(f"건물 화재 {total:,}건 가운데 시각이 제대로 적힌 {len(fires):,}건")
    for i, name in enumerate(("큰불 잡기까지", "완전히 끄기까지")):
        took = sorted(f[i] for f in fires)
        shares = ", ".join(f"{h}시간 안 {sum(t <= h * 60 for t in took) / len(took):.1%}" for h in (1, 3, 6, 12))
        print(f"{name}: 절반이 {took[len(took) // 2]:.0f}분 안, {shares}")


if __name__ == "__main__":
    main()
