"""재난 데이터 공통 마이닝: 장바구니 목록 → PCY(k=2) → 향상도 + 본페로니로 유의한 조건 쌍.

화재(mine_pcy_rules.py)의 PCY·이항 검정 함수를 그대로 쓰고, 폭염(mine_heat_rules.py)과
산불(mine_wildfire_rules.py)처럼 '결과 항목 없이 두 조건이 함께 잘 나타나는지'를 보는 재난이 같이 쓴다.
재난마다 다른 부분은 '한 건 → 장바구니(품목 집합)' 함수뿐이다.

품목 이름은 '종류:값' (예: 월:4월, 시도:경상북도). 같은 종류끼리는 한 장바구니에 함께 들어갈 수 없으니 건너뛴다.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Callable, Iterable

try:
    import mine_pcy_rules as miner  # python scripts/mine_*.py 로 실행할 때
except ImportError:
    from scripts import mine_pcy_rules as miner


def kind(item: str) -> str:
    return item.split(":", 1)[0]


def mine_pairs(
    baskets: list[set[str]],
    min_support: float,
    skip_kinds: Iterable[frozenset[str]] = (),
) -> tuple[list[dict[str, Any]], dict[str, Any], int, Counter]:
    """유의한 조건 쌍 규칙, PCY 통계, 검정 수(본페로니 분모), 품목별 건수.

    skip_kinds: 함께 나오는 게 정의상 당연한 종류 쌍 (예: {"실내외", "장소"}). 검정에서 뺀다.
    """
    n = len(baskets)
    skip = {frozenset(k) for k in skip_kinds}
    item_counts: Counter = Counter(i for b in baskets for i in b)
    vocab = sorted(item_counts)
    idx = {name: k for k, name in enumerate(vocab)}
    coded = [tuple(sorted(idx[i] for i in b)) for b in baskets]

    min_count = max(2, int(n * min_support))
    frequent, stats = miner.pcy(coded, min_count)
    pairs = {k: v for k, v in frequent.items() if len(k) == 2}

    # 우연 기준선(본페로니): 독립이라면 기대되는 동시 출현 수보다 유의하게 많은 쌍만 남긴다.
    n_tests = max(1, stats["naive_c2_pairs"])
    alpha = miner.BONFERRONI_ALPHA / n_tests
    rules = []
    for (a, b), cnt in pairs.items():
        ka, kb = kind(vocab[a]), kind(vocab[b])
        if ka == kb or frozenset((ka, kb)) in skip:
            continue
        pa, pb = item_counts[vocab[a]] / n, item_counts[vocab[b]] / n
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
    stats["min_count"] = min_count
    return rules, stats, n_tests, item_counts


def band_rates(unit_days: Counter, cases: Counter, labels: list[str]) -> dict[str, dict[str, Any]]:
    """구간별 '하루 발생 수'와 평균 대비 배수.

    unit_days: 구간 → (시도-날짜) 수, cases: 구간 → 발생 건수. 폭염의 기온 구간, 산불의 실효습도 구간에 쓴다.
    """
    total_days, total_cases = sum(unit_days.values()), sum(cases.values())
    base = total_cases / total_days if total_days else 0
    out = {}
    for label in labels:
        d, c = unit_days.get(label, 0), cases.get(label, 0)
        out[label] = {
            "sido_days": d,
            "cases": c,
            "cases_per_sido_day": round(c / d, 2) if d else None,
            "vs_average": round((c / d) / base, 2) if d and base else None,
        }
    return out


def print_rules(rules: list[dict[str, Any]], unit: str, limit: int = 8, log: Callable[[str], None] = print) -> None:
    for r in rules[:limit]:
        log(f"      {' + '.join(r['items'])}: {r['count']:,}{unit}, 향상도 {r['lift']}")
