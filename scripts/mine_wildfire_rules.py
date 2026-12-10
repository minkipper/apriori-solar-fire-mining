"""세 번째 재난(산불): 산림청 산불통계에서 PCY(k=2)로 '함께 잘 나타나는 원인·시기·지역'을 찾는다.

폭염(mine_heat_rules.py)과 같은 구조다. 공통 마이닝은 basket_rules.py가 하고, 여기는 '산불 1건 → 장바구니'만 만든다.

데이터: 공공데이터포털 '산림청_산불통계데이터' (파일데이터, 키 불필요, 2022년 ~ 2025년 9월)
- 받은 zip 안의 '산불발생통계(날짜).csv'를 data/ 아래 아무 곳에 두면 된다 (이름에 '산불'이 들어가면 찾는다).
- 한 행 = 산불 1건. 쓰는 항목: 발생일시(년·월·일·시간·요일), 발생장소_시도, 발생원인_세부원인·기타, 피해면적_합계(ha)
- 장바구니 품목: 월, 시간대, 주말/평일, 시도, 원인(아래 CAUSE_RULES로 묶음), 피해 규모, (있으면) 실효습도 구간

원인은 '기타(직접입력)' 뒤에 자유롭게 적힌 글이 많아서(480가지 이상) 낱말로 묶는다. 묶는 규칙은 CAUSE_RULES 하나뿐이고
위에서부터 처음 맞는 것을 쓴다. 원인미상·기타는 품목에서 뺀다 (규칙으로 쓸 수 없는 값).

실효습도: fetch_fire_weather.py로 받은 시도별 하루 습도가 있으면 발생일 + 시도로 붙이고,
실효습도 구간별 '시도 하루 산불 수'도 낸다 (폭염의 기온 구간별 환자 수와 같은 방식). 파일이 없으면 빼고 진행.

표준 라이브러리만 사용한다.  실행: python scripts/mine_wildfire_rules.py [--csv 경로] [--years 2022,2023,2024,2025]
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import basket_rules
import mine_pcy_rules as miner
from korea_regions import normalize_sido

OUT_PATH = miner.DATA_DIR / "wildfire_rules.json"
WEATHER_PATH = miner.DATA_DIR / "fire_daily_weather.json"  # fetch_fire_weather.py 결과
CSV_GLOB = "*산불*"
NEEDED_COLUMNS = ("발생일시_년", "발생일시_월", "발생장소_시도")

# 원인 묶기: (묶음 이름, 이 낱말 중 하나가 들어가면). 위에서부터 처음 맞는 것. 묶음 이름도 자기 규칙에 맞게 지었다.
CAUSE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("입산자 실화", ("입산자", "등산")),
    ("성묘객 실화", ("성묘",)),
    ("담뱃불 실화", ("담배", "담뱃")),
    ("논밭두렁·영농부산물 소각", ("논밭", "밭두렁", "논두렁", "밭주렁", "농산", "영농", "부산물", "잡풀")),
    ("쓰레기 소각", ("쓰레기",)),
    ("건축물·차량 화재 비화", ("비화", "주택화재", "건축물", "공장", "비닐하우스", "차량", "농막")),
    ("작업장 실화", ("작업", "산업", "사업장", "공사", "용접")),
    ("화목보일러·불씨 부주의", ("화목", "불씨", "재처리", "보일러", "재투기", "아궁이", "화기")),
    ("전기 요인", ("전기", "전선", "누전", "합선", "단락", "스파크", "발전기")),
    ("방화", ("방화",)),
    ("낙뢰", ("낙뢰",)),
    ("어린이 불장난", ("불장난",)),
    ("원인미상", ("미상", "조사중", "불명")),
)
UNUSABLE_CAUSES = {"원인미상", "기타"}

# 피해면적(ha) 구간. 2022-2025년 중앙값 0.15ha, 상위 10%가 2ha 정도라 1ha 이상을 '큰 산불'로 본다.
AREA_BANDS: tuple[tuple[float, str], ...] = ((0.1, "피해:0.1ha미만"), (1.0, "피해:0.1-1ha"))
AREA_TOP = "피해:1ha이상"

# 실효습도(%) 구간. 35는 건조주의보, 25는 건조경보 기준.
HUMIDITY_BANDS: tuple[tuple[float, str], ...] = ((25.0, "실효습도:25이하"), (35.0, "실효습도:25-35"), (50.0, "실효습도:35-50"))
HUMIDITY_TOP = "실효습도:50초과"
EFFECTIVE_HUMIDITY_R = 0.7  # forecast_hazards.effective_humidity와 같은 식


def cause_of(detail: str, other: str) -> str:
    text = f"{detail} {other}"
    for name, words in CAUSE_RULES:
        if any(w in text for w in words):
            return name
    return "기타"


def time_band(hhmm: str) -> str | None:
    try:
        hour = int(hhmm.split(":")[0])
    except ValueError:
        return None
    if hour < 6:
        return "시간대:새벽(0-6시)"
    if hour < 12:
        return "시간대:오전(6-12시)"
    if hour < 18:
        return "시간대:오후(12-18시)"
    return "시간대:저녁(18-24시)"


def area_item(raw: str) -> str | None:
    try:
        ha = float(raw)
    except ValueError:
        return None
    for upper, label in AREA_BANDS:
        if ha < upper:
            return label
    return AREA_TOP


def humidity_item(he: float | None) -> str | None:
    if he is None:
        return None
    for upper, label in HUMIDITY_BANDS:
        if he <= upper:
            return label
    return HUMIDITY_TOP


def effective_humidity_by_day(rh: dict[str, float]) -> dict[str, float]:
    """{날짜: 일평균 습도} → {날짜: 실효습도}. 앞선 4일 값이 모두 있는 날만."""
    out = {}
    for day in rh:
        d0 = date.fromisoformat(day)
        hist = [rh.get((d0 - timedelta(days=k)).isoformat()) for k in range(5)]
        if all(h is not None for h in hist):
            out[day] = round((1 - EFFECTIVE_HUMIDITY_R) * sum(h * EFFECTIVE_HUMIDITY_R**k for k, h in enumerate(hist)), 1)
    return out


def load_humidity() -> dict[str, dict[str, float]]:
    """시도 → {날짜: 실효습도}. 파일이 없으면 빈 사전."""
    if not WEATHER_PATH.exists():
        return {}
    rh = json.loads(WEATHER_PATH.read_text(encoding="utf-8")).get("daily", {}).get("relative_humidity_2m_mean", {})
    return {sido: effective_humidity_by_day(days) for sido, days in rh.items()}


def find_csv() -> Path:
    """data/ 아래 이름에 '산불'이 들어간 CSV 중 산불 발생 목록(발생장소_시도 열이 있는 것)."""
    for f in sorted(miner.DATA_DIR.rglob(CSV_GLOB)):
        if f.suffix.lower() == ".csv":
            rows = read_rows(f, limit=1)
            if rows and all(c in rows[0] for c in NEEDED_COLUMNS):
                return f
    raise SystemExit("data/ 아래에서 산불 발생 CSV(발생장소_시도 열이 있는 파일)를 찾지 못했습니다. --csv 로 경로를 주세요.")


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


def fire_date(row: dict[str, str]) -> str | None:
    """발생 날짜 'YYYY-MM-DD' (일자가 비었거나 틀리면 None)."""
    try:
        return date(int(row["발생일시_년"]), int(row["발생일시_월"]), int(row.get("발생일시_일", ""))).isoformat()
    except (KeyError, ValueError):
        return None


def build_fire_basket(row: dict[str, str], humidity: dict[str, dict[str, float]] | None = None) -> tuple[int | None, str | None, set[str]]:
    """산불 1건 → (연도, 시도, 장바구니). 재난마다 바꿔 끼우는 부분은 이 함수뿐이다."""
    items: set[str] = set()
    try:
        year, month = int(row["발생일시_년"]), int(row["발생일시_월"])
    except (KeyError, ValueError):
        return None, None, items
    items.add(f"월:{month}월")
    sido = normalize_sido(row.get("발생장소_시도", ""))
    if sido:
        items.add(f"시도:{sido}")
    for item in (time_band(row.get("발생일시_시간", "")), area_item(row.get("피해면적_합계", ""))):
        if item:
            items.add(item)
    weekday = row.get("발생일시_요일", "")
    if weekday:
        items.add("요일:주말" if weekday in ("토", "일") else "요일:평일")
    cause = cause_of(row.get("발생원인_세부원인", ""), row.get("발생원인_기타", ""))
    if cause not in UNUSABLE_CAUSES:
        items.add(f"원인:{cause}")
    if humidity and sido:
        h_item = humidity_item(humidity.get(sido, {}).get(fire_date(row) or ""))
        if h_item:
            items.add(h_item)
    return year, sido, items


def main() -> None:
    ap = argparse.ArgumentParser(description="산림청 산불통계 PCY(k=2)")
    ap.add_argument("--csv", type=Path, default=None)
    ap.add_argument("--years", default="all", help="쓸 연도 (쉼표). 기본 all")
    ap.add_argument("--min-support", type=float, default=0.01)
    args = ap.parse_args()

    path = args.csv or find_csv()
    rows = read_rows(path)
    years = None if args.years == "all" else {int(y) for y in args.years.split(",")}
    print(f"[1/3] {path.name}: {len(rows):,}건")

    humidity = load_humidity()
    print(f"      습도: {'시도 ' + str(len(humidity)) + '곳 실효습도 사용' if humidity else '파일 없음 (python scripts/fetch_fire_weather.py 를 실행하면 실효습도 품목이 붙음)'}")
    records = []
    for row in rows:
        year, sido, basket = build_fire_basket(row, humidity)
        if year is None or (years is not None and year not in years):
            continue
        records.append({"year": year, "sido": sido, "date": fire_date(row), "basket": basket})
    n = len(records)
    if n == 0:
        raise SystemExit("조건에 맞는 행이 없습니다. --years 를 확인하세요.")
    year_list = sorted({r["year"] for r in records})
    period = f"{year_list[0]}~{year_list[-1]}년"
    print(f"      사용: {n:,}건 ({period})")
    causes = Counter(i.split(":", 1)[1] for r in records for i in r["basket"] if i.startswith("원인:"))
    print(f"      원인 묶음: {', '.join(f'{c} {k}' for c, k in causes.most_common())} (미상·기타 {n - sum(causes.values())}건 제외)")

    print(f"[2/3] PCY (k=2), 최소 지지도 {args.min_support:.0%} ...")
    rules, stats, n_tests, item_counts = basket_rules.mine_pairs([r["basket"] for r in records if len(r["basket"]) >= 2], args.min_support)
    print(f"      품목 {stats['c1_items']}개 → 빈발 품목 {stats['l1_frequent_items']}개, 후보 쌍 {stats['c2_candidates']:,}, 빈발 쌍 {stats['l2_frequent_pairs']:,}")
    print(f"[3/3] 본페로니(유의수준 0.05/{n_tests:,}) + 향상도 {miner.MIN_LIFT} 이상: 규칙 {len(rules)}개")
    basket_rules.print_rules(rules, "건", limit=10)

    # 단위는 '시도-날'. 그날 산불 수를 세서 구간(달, 실효습도)별 하루 평균을 전체 평균과 비교하고 95% 구간을 붙인다.
    # 기간은 첫해 1월 1일 ~ 마지막 산불 날 (2025년은 9월까지만 있어 10-12월은 3년치로 계산된다).
    fires_per_unit = Counter((r["sido"], r["date"]) for r in records if r["sido"] and r["date"])
    last = max(r["date"] for r in records if r["date"])
    span = [date(year_list[0], 1, 1) + timedelta(days=k) for k in range((date.fromisoformat(last) - date(year_list[0], 1, 1)).days + 1)]
    all_sido = sorted({r["sido"] for r in records if r["sido"]})
    month_units = {(s, d.isoformat()): f"월:{d.month}월" for s in all_sido for d in span}
    month_rate = basket_rules.band_rates(month_units, fires_per_unit, [f"월:{m}월" for m in range(1, 13)])
    print("      달별 시도 하루 산불 수 (평균 대비, 95% 구간):")
    for label, v in month_rate.items():
        print(f"        {label}: {v['vs_average']}배 {v['ci95']} {'평균과 다름' if v['clear'] else '평균과 구별 안 됨'}")

    humidity_rate = {}
    if humidity:
        he_units = {
            (sido, day): humidity_item(he)
            for sido, days in humidity.items()
            for day, he in days.items()
            if years is None or int(day[:4]) in years
        }
        humidity_rate = basket_rules.band_rates(he_units, fires_per_unit, [b for _, b in HUMIDITY_BANDS] + [HUMIDITY_TOP])
        print("      실효습도 구간별 시도 하루 산불 수 (평균 대비, 95% 구간):")
        for label, v in humidity_rate.items():
            print(f"        {label}: {v['cases_per_sido_day']}건 ({v['vs_average']}배 {v['ci95']}, {v['sido_days']:,}시도-일)")

    # 시도별 원인 상위 3개와 비율 (원인미상·기타 제외한 건수 기준). 알림 문구의 '이 지역은 무엇을 조심' 근거.
    sido_causes = {}
    for sido in sorted({r["sido"] for r in records if r["sido"]}):
        cnt = Counter(i.split(":", 1)[1] for r in records if r["sido"] == sido for i in r["basket"] if i.startswith("원인:"))
        total = sum(cnt.values())
        sido_causes[sido] = {"known": total, "top": [{"cause": c, "fires": k, "share": round(k / total, 2)} for c, k in cnt.most_common(3)]}

    out = {
        "hazard": "wildfire",
        "source": "산림청_산불통계데이터 (공공데이터포털 파일데이터)",
        "file": path.name,
        "years": year_list,
        "period": period,
        "n_fires": n,
        "note": "결과 항목이 없어 '조건 쌍의 동시 출현 향상도'를 본다. 원인은 CAUSE_RULES로 묶었고 원인미상·기타는 뺐다.",
        "pcy": stats,
        "bonferroni_tests": n_tests,
        "month_rate": month_rate,
        "humidity_rate": humidity_rate,
        "sido_counts": dict(Counter(r["sido"] for r in records if r["sido"]).most_common()),
        "cause_counts": dict(causes.most_common()),
        "sido_causes": sido_causes,
        "rules": rules,
    }
    OUT_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"      저장: {OUT_PATH}")


if __name__ == "__main__":
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    main()
