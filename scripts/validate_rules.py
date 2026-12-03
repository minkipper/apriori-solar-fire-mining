"""PCY(k=2) 위험 규칙 점수가 실제 대형 피해를 맞히는지 시간 분할로 검증한다 (교재 12장 결정 트리 비교).

절차
1. 2020-2023년 화재만으로 mine_pcy_rules.derive_rules()를 다시 돌려 규칙을 만든다 (미래 정보 차단).
2. 2024-2025년 화재 각각에 지도와 같은 공식(app.js evaluateBuilding의 PCY 부분, 0-60점)으로 점수를 매긴다.
3. 같은 장바구니 품목으로 결정 트리(CART, 지니 불순도)를 2020-2023년에 학습해 같은 시험 데이터에서 비교한다.
4. ROC AUC와 '점수 상위 10% 화재의 대형 피해 비율'을 data/validation_report.json에 저장한다.

지도 점수 중 물리·공간(40점)과 기상 보정은 화재 기록에 해당 값이 없어 검증 대상에서 빠진다.
표준 라이브러리만 사용한다.  실행: python scripts/validate_rules.py
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mine_pcy_rules as miner  # noqa: E402

TRAIN_YEARS = (2020, 2021, 2022, 2023)
TEST_YEARS = (2024, 2025)
REPORT_OUT = miner.DATA_DIR / "validation_report.json"

# app.js와 같은 점수 상수
PCY_TOP_POINTS = 45.0
MULTI_RULE_WEIGHT = 2.5
MULTI_RULE_CAP = 12.0

# 결정 트리 설정 (과적합을 막기 위해 얕게, 잎에 최소 300건)
TREE_MAX_DEPTH = 4
TREE_MIN_LEAF = 300


# ───────────────────── 평가 지표 ─────────────────────
def roc_auc(scores: list[float], labels: list[bool]) -> float:
    """Mann-Whitney 순위합으로 구한 AUC. 같은 점수는 평균 순위를 준다."""
    order = sorted(range(len(scores)), key=lambda i: scores[i])
    ranks = [0.0] * len(scores)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and scores[order[j + 1]] == scores[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    n_pos = sum(labels)
    n_neg = len(labels) - n_pos
    if n_pos == 0 or n_neg == 0:
        return float("nan")
    rank_sum = sum(r for r, y in zip(ranks, labels) if y)
    return (rank_sum - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg)


def top_share_hit_rate(scores: list[float], labels: list[bool], share: float = 0.10) -> float:
    """점수 상위 share(10%) 화재 중 대형 피해 비율. 경계에 걸린 동점 묶음은 비율만큼 나눠 센다."""
    n_take = len(scores) * share
    pairs = sorted(zip(scores, labels), key=lambda t: -t[0])
    taken = hits = 0.0
    i = 0
    while i < len(pairs) and taken < n_take:
        j = i
        while j + 1 < len(pairs) and pairs[j + 1][0] == pairs[i][0]:
            j += 1
        group = pairs[i : j + 1]
        g_hits = sum(1 for _, y in group if y)
        room = n_take - taken
        if len(group) <= room:
            taken += len(group)
            hits += g_hits
        else:
            hits += g_hits * room / len(group)
            taken = n_take
        i = j + 1
    return hits / n_take if n_take else 0.0


def summarize(scores: list[float], labels: list[bool], base_rate: float) -> dict[str, float]:
    hit10 = top_share_hit_rate(scores, labels, 0.10)
    return {
        "auc": round(roc_auc(scores, labels), 4),
        "top10_hit_rate": round(hit10, 4),
        "top10_lift": round(hit10 / base_rate, 2) if base_rate else 0.0,
    }


# ───────────────────── PCY 규칙 점수 (app.js와 동일) ─────────────────────
def pcy_points(basket: set[str], rules: list[dict[str, Any]], coef: float, key: str = "max_lift") -> float:
    """key="max_lift"는 지도와 같은 통합 점수, "lift_prop"/"lift_cas"는 결과별로 나눈 점수."""
    matched = [r for r in rules if all(item in basket for item in r["items"])]
    if not matched:
        return 0.0
    matched.sort(key=lambda r: (-r[key], -r["total_fires"]))
    top = matched[0][key]
    if top <= 1.0:
        return 0.0
    extra = sum(math.log2(r[key]) for r in matched[1:4] if r[key] > 1.0)
    pts = math.log2(top) * coef + min(MULTI_RULE_CAP, extra * MULTI_RULE_WEIGHT)
    return float(max(0, min(60, round(pts))))


# ───────────────────── 결정 트리 (CART, 비트셋으로 구현) ─────────────────────
def gini(pos: int, n: int) -> float:
    if n == 0:
        return 0.0
    p = pos / n
    return 2.0 * p * (1.0 - p)


class Node:
    __slots__ = ("feature", "yes", "no", "n", "pos")

    def __init__(self, n: int, pos: int) -> None:
        self.feature: int | None = None
        self.yes: Node | None = None
        self.no: Node | None = None
        self.n = n
        self.pos = pos

    @property
    def rate(self) -> float:
        return self.pos / self.n if self.n else 0.0


def fit_tree(feature_bits: list[int], label_bits: int, all_bits: int, depth: int = 0) -> Node:
    """각 품목을 '있다/없다'로 나누는 이진 분할만 쓰는 CART. 행 집합은 정수 비트셋으로 표현한다."""
    n = all_bits.bit_count()
    pos = (all_bits & label_bits).bit_count()
    node = Node(n, pos)
    if depth >= TREE_MAX_DEPTH or pos == 0 or pos == n:
        return node

    parent_impurity = gini(pos, n)
    best = (0.0, -1, 0, 0)
    for f, bits in enumerate(feature_bits):
        yes_bits = all_bits & bits
        n_yes = yes_bits.bit_count()
        n_no = n - n_yes
        if n_yes < TREE_MIN_LEAF or n_no < TREE_MIN_LEAF:
            continue
        pos_yes = (yes_bits & label_bits).bit_count()
        pos_no = pos - pos_yes
        child = (n_yes * gini(pos_yes, n_yes) + n_no * gini(pos_no, n_no)) / n
        gain = parent_impurity - child
        if gain > best[0]:
            best = (gain, f, yes_bits, all_bits & ~bits)
    if best[1] < 0 or best[0] <= 1e-7:
        return node

    node.feature = best[1]
    node.yes = fit_tree(feature_bits, label_bits, best[2], depth + 1)
    node.no = fit_tree(feature_bits, label_bits, best[3], depth + 1)
    return node


def predict(node: Node, basket: set[str], vocab: list[str]) -> float:
    while node.feature is not None:
        node = node.yes if vocab[node.feature] in basket else node.no  # type: ignore[assignment]
    return node.rate


def leaf_paths(node: Node, vocab: list[str], path: tuple[str, ...] = ()) -> list[tuple[tuple[str, ...], Node]]:
    if node.feature is None:
        return [(path, node)]
    item = vocab[node.feature]
    return leaf_paths(node.yes, vocab, path + (item,)) + leaf_paths(node.no, vocab, path + (f"NOT {item}",))  # type: ignore[arg-type]


def tree_size(node: Node) -> int:
    return 1 if node.feature is None else 1 + tree_size(node.yes) + tree_size(node.no)  # type: ignore[arg-type]


# ───────────────────── 실행 ─────────────────────
def main() -> None:
    nfds_path = miner.resolve_nfds_path()
    print(f"[1/4] 소방청 데이터 로딩: {nfds_path}")
    all_fires, records = miner.load_records(nfds_path)

    train = [r for r in records if r["year"] in TRAIN_YEARS]
    test = [r for r in records if r["year"] in TEST_YEARS]
    # 대형 재산피해 기준(95백분위수)도 학습 기간 화재로만 정한다.
    p95_train = miner.p95_threshold([p for y, p in all_fires if y in TRAIN_YEARS])
    print(f"      학습 {len(train):,}건 ({TRAIN_YEARS[0]}-{TRAIN_YEARS[-1]}) / 시험 {len(test):,}건 ({TEST_YEARS[0]}-{TEST_YEARS[-1]})")

    print("[2/4] 학습 기간으로 PCY 규칙 재생성 ...")
    rules, info = miner.derive_rules(train, p95_train, verbose=False)
    top_lift = max((r["max_lift"] for r in rules), default=1.0)
    coef = PCY_TOP_POINTS / math.log2(top_lift) if top_lift > 1.0 else 17.0
    print(f"      규칙 {len(rules)}개 (최대 향상도 {top_lift}, log2 계수 {coef:.2f})")

    labels = {
        "property": [r["prop"] >= p95_train and p95_train > 0 for r in test],
        "casualty": [r["cas"] > 0 for r in test],
    }
    train_labels = {
        "property": [r["prop"] >= p95_train and p95_train > 0 for r in train],
        "casualty": [r["cas"] > 0 for r in train],
    }

    print("[3/4] 시험 기간 점수 계산 (PCY 규칙 점수) ...")
    pcy_scores = [pcy_points(r["basket"], rules, coef) for r in test]
    matched_share = sum(1 for s in pcy_scores if s > 0) / len(test)

    print("[4/4] 결정 트리 학습·평가 ...")
    vocab = sorted({i for r in train for i in r["basket"]})
    feature_bits = [0] * len(vocab)
    index = {item: k for k, item in enumerate(vocab)}
    for row_i, r in enumerate(train):
        bit = 1 << row_i
        for item in r["basket"]:
            feature_bits[index[item]] |= bit
    all_bits = (1 << len(train)) - 1

    targets: dict[str, Any] = {}
    for key, name in (("property", "대형 재산피해"), ("casualty", "인명피해")):
        y = labels[key]
        base = sum(y) / len(y)
        label_bits = 0
        for row_i, flag in enumerate(train_labels[key]):
            if flag:
                label_bits |= 1 << row_i
        tree = fit_tree(feature_bits, label_bits, all_bits)
        tree_scores = [predict(tree, r["basket"], vocab) for r in test]
        lift_key = "lift_prop" if key == "property" else "lift_cas"
        split_scores = [pcy_points(r["basket"], rules, coef, lift_key) for r in test]

        # 학습 기간 기준 위험도가 높은 잎 5개를 시험 기간 비율과 함께 기록
        leaves = []
        for path, leaf in leaf_paths(tree, vocab):
            in_test = [yy for r, yy in zip(test, y) if all(
                (c[4:] not in r["basket"]) if c.startswith("NOT ") else (c in r["basket"]) for c in path
            )]
            leaves.append(
                {
                    "conditions": list(path),
                    "n_train": leaf.n,
                    "rate_train": round(leaf.rate, 4),
                    "n_test": len(in_test),
                    "rate_test": round(sum(in_test) / len(in_test), 4) if in_test else None,
                }
            )
        leaves.sort(key=lambda l: -l["rate_train"])

        targets[key] = {
            "name": name,
            "n_test_positive": sum(y),
            "base_rate_test": round(base, 4),
            "pcy": {**summarize(pcy_scores, y, base), "matched_share": round(matched_share, 4)},
            # 지도처럼 두 결과를 섞지 않고, 이 결과의 향상도만으로 매긴 점수
            "pcy_target_only": summarize(split_scores, y, base),
            "tree": {
                **summarize(tree_scores, y, base),
                "max_depth": TREE_MAX_DEPTH,
                "min_leaf": TREE_MIN_LEAF,
                "n_nodes": tree_size(tree),
                "top_leaves": leaves[:5],
            },
        }
        pc, ps, tr = targets[key]["pcy"], targets[key]["pcy_target_only"], targets[key]["tree"]
        print(
            f"      {name}: 기본 비율 {base:.1%} | PCY AUC {pc['auc']:.3f}, 상위10% {pc['top10_hit_rate']:.1%} "
            f"| PCY(결과별) AUC {ps['auc']:.3f}, 상위10% {ps['top10_hit_rate']:.1%} "
            f"| 결정 트리 AUC {tr['auc']:.3f}, 상위10% {tr['top10_hit_rate']:.1%}"
        )

    report = {
        "method": "시간 분할 검증: 앞 4년으로 규칙·트리를 만들고 뒤 2년 화재에서 대형 피해를 얼마나 맞히는지 측정",
        "train_years": list(TRAIN_YEARS),
        "test_years": list(TEST_YEARS),
        "n_train": len(train),
        "n_test": len(test),
        "p95_property_damage_krw_train": round(p95_train),
        "rule_count_train": len(rules),
        "pcy_score": "app.js evaluateBuilding의 PCY 부분(0-60점)과 같은 공식",
        "excluded": "물리·공간 40점과 기상 보정은 화재 기록에 값이 없어 검증하지 못함",
        "metrics_note": "AUC 0.5는 무작위, 1.0은 완벽. 상위 10% 적중률은 점수 상위 10% 화재 중 실제 대형 피해 비율",
        "targets": targets,
    }
    REPORT_OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"      저장: {REPORT_OUT}")


if __name__ == "__main__":
    main()
