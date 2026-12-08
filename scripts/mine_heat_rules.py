"""두 번째 재난(폭염) 시험: 온열질환 감시 데이터에서 PCY(k=2)로 '함께 잘 나타나는 조건 쌍'을 찾는다.

재난 시스템 설계 3단계('공통 코드 수정 없이 재난 추가')를 미리 시험해 보는 스크립트다.
화재 마이너(mine_pcy_rules.py)의 PCY·이항 검정 함수를 그대로 가져다 쓰고,
재난마다 달라지는 '장바구니 만드는 함수'만 새로 쓴다.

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

import mine_pcy_rules as miner

OUT_PATH = miner.DATA_DIR / "heat_rules_sample.json"
TMAX_PATH = miner.DATA_DIR / "heat_daily_tmax.json"  # fetch_heat_weather.py가 만든 시도별 하루 최고기온

# 최고기온 구간. 33도는 폭염주의보, 35도는 폭염경보 기준 (일 최고 체감온도 기준이지만 시험용으로 기온에 맞춤)
TEMP_BANDS: tuple[tuple[float, str], ...] = ((30.0, "기온:30도미만"), (33.0, "기온:30-33도"), (35.0, "기온:33-35도"))
TEMP_TOP = "기온:35도이상"


def temp_item(tmax: float | None) -> str | None:
    if tmax is None:
        return None
    for upper, label in TEMP_BANDS:
        if tmax < upper:
            return label
    return TEMP_TOP


def load_tmax() -> dict[str, dict[str, float]]:
    """시도별 하루 최고기온. 파일이 없으면 빈 사전 (기온 품목 없이 진행)."""
    if not TMAX_PATH.exists():
        return {}
    return json.loads(TMAX_PATH.read_text(encoding="utf-8")).get("tmax", {})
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


def build_heat_basket(row: dict[str, str], tmax: dict[str, dict[str, float]] | None = None) -> tuple[int | None, set[str]]:
    """온열질환자 1명 → (연도, 장바구니). 재난마다 바꿔 끼우는 부분은 이 함수뿐이다."""
    items: set[str] = set()
    year = None
    m = re.match(r"(\d{4})\D?(\d{1,2})", row.get("발생일자", ""))
    if m:
        year = int(m.group(1))
        items.add(f"월:{int(m.group(2))}월")
        if tmax:
            t_item = temp_item(tmax.get(row.get("발생시도", ""), {}).get(row.get("발생일자", "")[:10]))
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

    tmax = load_tmax()
    print(f"      기온: {'시도 ' + str(len(tmax)) + '곳 하루 최고기온 사용' if tmax else '파일 없음 (python scripts/fetch_heat_weather.py 먼저 실행)'}")
    records = []
    for row in rows:
        year, basket = build_heat_basket(row, tmax)
        if years is not None and year not in years:
            continue
        if len(basket) >= 2:
            records.append({"year": year, "basket": basket, "sigungu": f"{row.get('발생시도', '')} {row.get('발생시군구', '')}".strip()})
    n = len(records)
    if n == 0:
        raise SystemExit("조건에 맞는 행이 없습니다. --years 를 확인하세요.")
    print(f"      사용: {n:,}명 ({'전체' if years is None else ','.join(map(str, sorted(years)))}년)")

    item_counts = Counter(i for r in records for i in r["basket"])
    vocab = sorted(item_counts)
    idx = {name: k for k, name in enumerate(vocab)}
    baskets = [tuple(sorted(idx[i] for i in r["basket"])) for r in records]

    print(f"[2/3] PCY (k=2), 최소 지지도 {args.min_support:.0%} ...")
    min_count = max(2, int(n * args.min_support))
    frequent, stats = miner.pcy(baskets, min_count)
    pairs = {k: v for k, v in frequent.items() if len(k) == 2}
    print(f"      품목 {len(vocab)}개 → 빈발 품목 {stats['l1_frequent_items']}개, 후보 쌍 {stats['c2_candidates']:,}, 빈발 쌍 {len(pairs):,}")

    # 우연 기준선(본페로니): 독립이라면 기대되는 동시 출현 수보다 유의하게 많은 쌍만 남긴다.
    n_tests = max(1, stats["naive_c2_pairs"])
    alpha = miner.BONFERRONI_ALPHA / n_tests
    rules = []
    for (a, b), cnt in pairs.items():
        pa, pb = item_counts[vocab[a]] / n, item_counts[vocab[b]] / n
        if vocab[a].split(":")[0] == vocab[b].split(":")[0]:
            continue  # 같은 종류(예: 나이끼리)는 함께 나올 수 없으니 건너뜀
        if {vocab[a].split(":")[0], vocab[b].split(":")[0]} == {"실내외", "장소"}:
            continue  # 장소는 실내외의 하위 분류라 둘이 겹치는 건 정의상 당연함 (화재의 장소대·장소중과 같은 이유)
        lift = (cnt / n) / (pa * pb)
        p_value = miner.binom_upper_tail(cnt, n, pa * pb)
        if lift >= miner.MIN_LIFT and p_value < alpha:
            rules.append({
                "items": [vocab[a], vocab[b]],
                "count": cnt,
                "support": round(cnt / n, 4),
                "lift": round(lift, 2),
                "conf_a_to_b": round(cnt / item_counts[vocab[a]], 3),
                "conf_b_to_a": round(cnt / item_counts[vocab[b]], 3),
                "p_value": p_value,
            })
    rules.sort(key=lambda r: (-r["lift"], -r["count"]))
    print(f"[3/3] 본페로니(유의수준 0.05/{n_tests:,}) + 향상도 {miner.MIN_LIFT} 이상: 규칙 {len(rules)}개")
    for r in rules[:8]:
        print(f"      {' + '.join(r['items'])}: {r['count']:,}명, 향상도 {r['lift']}")

    # 기온 구간별 '하루 환자 수': 시도-날짜마다 그날 기온 구간을 정하고, 구간별로 (환자 수 / 해당 시도-날짜 수)를 낸다.
    # 화재의 향상도처럼 '이 조건인 날은 평소의 몇 배'를 보여줘서, 예보 기온으로 알림을 판단할 때 쓴다.
    temp_rate = {}
    if tmax:
        day_counts: Counter = Counter()
        for sido, days in tmax.items():
            for day, val in days.items():
                if years is None or int(day[:4]) in years:
                    day_counts[temp_item(val)] += 1
        case_counts = Counter(i for r in records for i in r["basket"] if i.startswith("기온:"))
        total_days = sum(day_counts.values())
        total_cases = sum(case_counts.values())
        base = total_cases / total_days if total_days else 0
        for label in [b for _, b in TEMP_BANDS] + [TEMP_TOP]:
            d, c = day_counts.get(label, 0), case_counts.get(label, 0)
            temp_rate[label] = {
                "sido_days": d,
                "cases": c,
                "cases_per_sido_day": round(c / d, 2) if d else None,
                "vs_average": round((c / d) / base, 2) if d and base else None,
            }
        print("      기온 구간별 시도 하루 평균 환자 수 (평균 대비):")
        for label, v in temp_rate.items():
            print(f"        {label}: {v['cases_per_sido_day']}명 ({v['vs_average']}배, {v['sido_days']:,}시도-일)")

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
