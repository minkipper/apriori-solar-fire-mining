"""호우 탭 근거: 산림청 산사태 발생 이력을 시도·시군구·호우 사건별로 묶는다.

데이터: 공공데이터포털 '산림청_최근 5년간 전국 산사태 발생 이력' (파일데이터, 키 불필요, 2021~2025년)
- 받은 zip 안의 '전국 산사태 발생 이력(21년~25년).csv'를 data/ 아래에 두면 된다 (이름에 '산사태'가 들어가면 찾는다).
- 한 행 = 산사태 1곳. 항목: 연도, 재난구분(호우 기간 또는 태풍 이름), 시설구분, 시도, 시군구, 읍면동, 리, 피해물량(ha)

폭염·산불과 달리 PCY 규칙은 만들지 않는다. 원인 항목이 없고 거의 모든 산사태가 몇 번의 큰 호우 때 한꺼번에 나서
(2025년 7월 16-20일 하루에 절반), 조건 쌍보다 '어느 시도·시군구가 어느 비에 많이 무너졌나'가 쓸모 있다.
결과(data/landslide_summary.json)는 호우 탭에서 시도별 근거로 보인다 (forecast_hazards.landslide_context).

표준 라이브러리만 사용한다.  실행: python scripts/summarize_landslides.py [--csv 경로]
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

try:
    from scripts.korea_regions import normalize_sido
except ImportError:  # python scripts/summarize_landslides.py 로 바로 실행할 때
    from korea_regions import normalize_sido

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
OUT_PATH = DATA_DIR / "landslide_summary.json"
CSV_GLOB = "*산사태*"
NEEDED_COLUMNS = ("연도", "재난구분", "상세주소_시도")


def read_rows(path: Path, limit: int | None = None) -> list[dict[str, str]]:
    """공공데이터포털 CSV는 UTF-8 또는 CP949라 차례로 시도한다."""
    for enc in ("utf-8-sig", "cp949"):
        try:
            with path.open(encoding=enc, newline="") as f:
                out = []
                for row in csv.DictReader(f):
                    out.append({(k or "").strip(): (v or "").strip() for k, v in row.items()})
                    if limit and len(out) >= limit:
                        break
                return out
        except UnicodeDecodeError:
            continue
    raise SystemExit(f"인코딩을 알 수 없습니다: {path}")


def find_csv() -> Path:
    for f in sorted(DATA_DIR.rglob(CSV_GLOB)):
        if f.suffix.lower() == ".csv":
            rows = read_rows(f, limit=1)
            if rows and all(c in rows[0] for c in NEEDED_COLUMNS):
                return f
    raise SystemExit("data/ 아래에서 산사태 CSV(상세주소_시도 열이 있는 파일)를 찾지 못했습니다. --csv 로 경로를 주세요.")


def event_month(label: str) -> int | None:
    """'2023-07-09~07-19 호우' → 7. 태풍 이름만 있으면 None."""
    m = re.search(r"\d{4}-(\d{2})-\d{2}", label)
    return int(m.group(1)) if m else None


def summarize(rows: list[dict[str, str]]) -> dict[str, Any]:
    """산사태 행 목록 → 시도별·사건별 요약. 파일 읽기와 분리해서 시험하기 쉽게 했다."""
    n = 0
    area_total = 0.0
    by_sido: dict[str, Counter] = defaultdict(Counter)  # 시도 → 시군구 건수
    sido_area: Counter = Counter()
    sido_event: dict[str, Counter] = defaultdict(Counter)
    events: dict[str, dict[str, Any]] = {}
    months: Counter = Counter()
    years: set[int] = set()
    for row in rows:
        sido = normalize_sido(row.get("상세주소_시도", ""))
        if not sido:
            continue
        try:
            area = float(row.get("피해물량(ha)", "") or 0)
        except ValueError:
            area = 0.0
        year = row.get("연도", "")
        label = row.get("재난구분", "")
        key = f"{year} {label}" if year and year not in label else label
        n += 1
        area_total += area
        if year.isdigit():
            years.add(int(year))
        by_sido[sido][row.get("상세주소_시군구", "") or "(미상)"] += 1
        sido_area[sido] += area
        sido_event[sido][key] += 1
        ev = events.setdefault(key, {"label": key, "kind": "태풍" if "태풍" in label else "호우", "count": 0, "area_ha": 0.0})
        ev["count"] += 1
        ev["area_ha"] += area
        month = event_month(label)
        months[month if month else "태풍"] += 1

    event_list = sorted(events.values(), key=lambda e: -e["count"])
    for e in event_list:
        e["area_ha"] = round(e["area_ha"], 2)
        e["share"] = round(e["count"] / n, 3) if n else 0
    sidos = {}
    for sido, sgg in sorted(by_sido.items(), key=lambda kv: -sum(kv[1].values())):
        total = sum(sgg.values())
        top_event, top_count = sido_event[sido].most_common(1)[0]
        sidos[sido] = {
            "count": total,
            "area_ha": round(sido_area[sido], 2),
            "top_sigungu": sgg.most_common(3),
            "biggest_event": {"label": top_event, "count": top_count},
        }
    return {
        "n_landslides": n,
        "period": f"{min(years)}~{max(years)}년" if years else "",
        "area_ha": round(area_total, 2),
        "month_share": {str(k): round(v / n, 3) for k, v in sorted(months.items(), key=lambda kv: str(kv[0]))} if n else {},
        "events": event_list,
        "by_sido": sidos,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="산림청 산사태 발생 이력 요약 (호우 탭 근거)")
    ap.add_argument("--csv", type=Path, default=None)
    args = ap.parse_args()
    path = args.csv or find_csv()
    rows = read_rows(path)
    out = {
        "hazard": "landslide",
        "source": "산림청_최근 5년간 전국 산사태 발생 이력 (공공데이터포털 파일데이터)",
        "file": path.name,
        **summarize(rows),
    }
    print(f"{path.name}: {out['n_landslides']:,}곳, {out['period']}, 피해 {out['area_ha']:,}ha")
    for e in out["events"][:5]:
        print(f"  {e['label']}: {e['count']:,}곳 ({e['share']:.0%})")
    for sido, v in list(out["by_sido"].items())[:5]:
        print(f"  {sido}: {v['count']:,}곳, 많은 시군구 {v['top_sigungu']}")
    OUT_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"저장: {OUT_PATH}")


if __name__ == "__main__":
    main()
