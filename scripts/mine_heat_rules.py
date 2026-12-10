"""두 번째 재난(폭염) 시험: 온열질환 감시 데이터에서 PCY(k=2)로 '함께 잘 나타나는 조건 쌍'을 찾는다.

재난 시스템 설계 3단계('공통 코드 수정 없이 재난 추가')를 미리 시험해 보는 스크립트다.
공통 마이닝(basket_rules.py: 화재의 PCY·이항 검정을 그대로 씀)을 부르고,
재난마다 달라지는 '장바구니 만드는 함수'만 여기 있다. 산불(mine_wildfire_rules.py)도 같은 구조다.

데이터: 공공데이터포털 '질병관리청_온열질환 감시 데이터' (파일데이터, 키 불필요)
- 한 행 = 온열질환자 1명. 항목: 발생일자, 성별, 나이, 발생시도, 발생시군구, 실내외구분, 발생장소
- 장바구니 1개 = 환자 1명, 품목 = 월·나이대·성별·실내외·장소·시도

화재와 다른 점
- 피해 정도(결과) 항목이 없어서 '조건 → 대형 피해' 규칙 대신, 두 조건이 우연보다 얼마나 자주
  함께 나타나는지(향상도 = P(A∩B) / (P(A)·P(B)), 교재 6장)를 본다.
- 위치가 시군구 단위라 건물 점수가 아니라 시군구 집계로 지도에 쓴다.
- 기온 항목이 없어서, fetch_heat_weather.py로 받은 시도별 하루 최고기온을 발생일자 + 발생시도로 붙인다
  (파일이 없으면 기온 품목 없이 진행).

시험 단계라 기본값은 2024-2025년 행만 쓴다 (--years 로 바꿀 수 있음).
표준 라이브러리만 사용한다.  실행: python scripts/mine_heat_rules.py [--csv 경로] [--years 2024,2025]
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path

import basket_rules
import mine_pcy_rules as miner

OUT_PATH = miner.DATA_DIR / "heat_rules_sample.json"
TMAX_PATH = miner.DATA_DIR / "heat_daily_tmax.json"  # fetch_heat_weather.py가 만든 시도별 하루 최고 체감온도·최고기온

# 온도 구간 경계. 33도는 폭염주의보, 35도는 폭염경보 기준 (일 최고 체감온도). 30도는 '관심' 자체 기준.
# heat_service.band_for와 같은 경계·이름이어야 한다 (tests/test_hazards.py가 확인)
TEMP_EDGES = (30, 33, 35)


def temp_item(value: float | None, prefix: str = "체감") -> str | None:
    """온도 → 품목 이름 ('체감:33-35도'). 옛 파일(체감온도 없음)은 prefix '기온'으로 최고기온을 쓴다."""
    if value is None:
        return None
    lo, mid, hi = TEMP_EDGES
    if value < lo:
        return f"{prefix}:{lo}도미만"
    if value < mid:
        return f"{prefix}:{lo}-{mid}도"
    if value < hi:
        return f"{prefix}:{mid}-{hi}도"
    return f"{prefix}:{hi}도이상"


def temp_labels(prefix: str) -> list[str]:
    lo, mid, hi = TEMP_EDGES
    return [f"{prefix}:{lo}도미만", f"{prefix}:{lo}-{mid}도", f"{prefix}:{mid}-{hi}도", f"{prefix}:{hi}도이상"]


def load_temps() -> tuple[str, dict[str, dict[str, float]]]:
    """(구간 이름 앞말, 시도별 하루 온도). 체감온도가 있으면 체감온도, 없으면 최고기온. 파일이 없으면 ('체감', {})."""
    if not TMAX_PATH.exists():
        return "체감", {}
    data = json.loads(TMAX_PATH.read_text(encoding="utf-8"))
    if data.get("feels"):
        return "체감", data["feels"]
    return "기온", data.get("tmax", {})
CSV_GLOB = "*온열질환*"  # 확장자 .csv/.CSV 모두


def find_csv() -> Path:
    found = sorted(f for f in miner.DATA_DIR.rglob(CSV_GLOB) if f.suffix.lower() == ".csv")
    if not found:
        raise SystemExit(f"data/ 아래에서 {CSV_GLOB} 파일을 찾지 못했습니다. --csv 로 경로를 주세요.")
    return found[0]


def read_rows(path: Path) -> list[dict[str, str]]:
    """공공데이터포털 CSV는 CP949인 경우가 많아서 UTF-8로 먼저 읽고 안 되면 CP949로 읽는다."""
    for enc in ("utf-8-sig", "cp949"):
        try:
            with path.open(encoding=enc, newline="") as f:
                return [{(k or "").strip(): (v or "").strip() for k, v in row.items()} for row in csv.DictReader(f)]
        except UnicodeDecodeError:
            continue
    raise SystemExit(f"인코딩을 알 수 없습니다: {path}")


def age_band(raw: str) -> str | None:
    m = re.search(r"\d+", raw)
    if not m:
        return None
    age = int(m.group())
    if age < 20:
        return "나이:0-19"
    if age < 40:
        return "나이:20-39"
    if age < 65:
        return "나이:40-64"
    if age < 80:
        return "나이:65-79"
    return "나이:80+"


def build_heat_basket(
    row: dict[str, str], tmax: dict[str, dict[str, float]] | None = None, prefix: str = "체감"
) -> tuple[int | None, set[str]]:
    """온열질환자 1명 → (연도, 장바구니). 재난마다 바꿔 끼우는 부분은 이 함수뿐이다."""
    items: set[str] = set()
    year = None
    m = re.match(r"(\d{4})\D?(\d{1,2})", row.get("발생일자", ""))
    if m:
        year = int(m.group(1))
        items.add(f"월:{int(m.group(2))}월")
        if tmax:
            t_item = temp_item(tmax.get(row.get("발생시도", ""), {}).get(row.get("발생일자", "")[:10]), prefix)
            if t_item:
                items.add(t_item)
    band = age_band(row.get("나이", ""))
    if band:
        items.add(band)
    for key, prefix in (("성별", "성별"), ("실내외구분", "실내외"), ("발생장소", "장소"), ("발생시도", "시도")):
        val = row.get(key, "")
        if val and val not in miner.SKIP_VALUES:
            items.add(f"{prefix}:{val}")
    return year, items


def main() -> None:
    ap = argparse.ArgumentParser(description="온열질환 감시 데이터 PCY(k=2) 시험")
    ap.add_argument("--csv", type=Path, default=None)
    ap.add_argument("--years", default="2024,2025", help="쓸 연도 (쉼표). 'all'이면 전체")
    ap.add_argument("--min-support", type=float, default=0.01)
    args = ap.parse_args()

    path = args.csv or find_csv()
    rows = read_rows(path)
    years = None if args.years == "all" else {int(y) for y in args.years.split(",")}
    print(f"[1/3] {path.name}: {len(rows):,}행, 항목 {list(rows[0].keys()) if rows else []}")

    prefix, tmax = load_temps()
    what = "하루 최고 체감온도" if prefix == "체감" else "하루 최고기온 (체감온도 없음: fetch_heat_weather.py를 다시 실행하세요)"
    print(f"      온도: {'시도 ' + str(len(tmax)) + '곳 ' + what if tmax else '파일 없음 (python scripts/fetch_heat_weather.py 먼저 실행)'}")
    records = []
    for row in rows:
        year, basket = build_heat_basket(row, tmax, prefix)
        if years is not None and year not in years:
            continue
        if len(basket) >= 2:
            records.append({
                "year": year,
                "basket": basket,
                "unit": (row.get("발생시도", ""), row.get("발생일자", "")[:10]),  # 시도-날 (구간별 하루 환자 수에 씀)
                "sigungu": f"{row.get('발생시도', '')} {row.get('발생시군구', '')}".strip(),
            })
    n = len(records)
    if n == 0:
        raise SystemExit("조건에 맞는 행이 없습니다. --years 를 확인하세요.")
    print(f"      사용: {n:,}명 ({'전체' if years is None else ','.join(map(str, sorted(years)))}년)")

    print(f"[2/3] PCY (k=2), 최소 지지도 {args.min_support:.0%} ...")
    # 장소는 실내외의 하위 분류라 둘이 겹치는 건 정의상 당연함 (화재의 장소대·장소중과 같은 이유)
    rules, stats, n_tests, item_counts = basket_rules.mine_pairs(
        [r["basket"] for r in records], args.min_support, skip_kinds=[frozenset({"실내외", "장소"})]
    )
    print(f"      품목 {stats['c1_items']}개 → 빈발 품목 {stats['l1_frequent_items']}개, 후보 쌍 {stats['c2_candidates']:,}, 빈발 쌍 {stats['l2_frequent_pairs']:,}")
    print(f"[3/3] 본페로니(유의수준 0.05/{n_tests:,}) + 향상도 {miner.MIN_LIFT} 이상: 규칙 {len(rules)}개")
    basket_rules.print_rules(rules, "명")

    # 온도 구간별 '하루 환자 수': 시도-날마다 그날 온도 구간을 정하고, 구간별 하루 평균 환자 수를 전체 평균과
    # 비교한다 (95% 구간 포함, basket_rules.band_rates). 예보 온도로 알림을 낼 때 '이 구간은 평소의 몇 배' 근거.
    temp_rate = {}
    if tmax:
        units = {
            (sido, day): temp_item(val, prefix)
            for sido, days in tmax.items()
            for day, val in days.items()
            if years is None or int(day[:4]) in years
        }
        patients = Counter(r["unit"] for r in records)
        temp_rate = basket_rules.band_rates(units, patients, temp_labels(prefix))
        print(f"      {prefix} 구간별 시도 하루 평균 환자 수 (평균 대비, 95% 구간):")
        for label, v in temp_rate.items():
            print(f"        {label}: {v['cases_per_sido_day']}명 ({v['vs_average']}배 {v['ci95']}, {v['sido_days']:,}시도-일)")

    sigungu = Counter(r["sigungu"] for r in records)
    out = {
        "hazard": "heat",
        "source": "질병관리청_온열질환 감시 데이터 (공공데이터포털 파일데이터)",
        "file": path.name,
        "years": "all" if years is None else sorted(years),
        "n_cases": n,
        "note": "시험용 일부 데이터. 결과 항목이 없어 '조건 쌍의 동시 출현 향상도'를 본다. 인구 대비 발생률이 아니라 환자 수 기준이다.",
        "pcy": stats,
        "bonferroni_tests": n_tests,
        "temperature_basis": prefix,
        "temperature_rate": temp_rate,
        "rules": rules,
        "sigungu_counts_top20": sigungu.most_common(20),
    }
    OUT_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"      저장: {OUT_PATH}")


if __name__ == "__main__":
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    main()
