"""Recompute every number and figure used in the final report, slides and video.

    python scripts/reproduce_report.py           # writes data/report_results.json and docs/figures/*.svg
    python scripts/reproduce_report.py --check   # recomputes and compares with the committed JSON

Standard library only, Python 3.10+, fixed seed. Everything except the "timing" section is
deterministic; timings depend on the machine and are not compared by --check.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import platform
import random
import statistics
import sys
import time
from collections import Counter
from html import escape
from itertools import combinations
from pathlib import Path
from typing import Any, Callable

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import fire_pipeline  # noqa: E402
from scripts import similar_fire_lsh as lsh  # noqa: E402
from scripts import validate_scores as vs  # noqa: E402
from scripts.decision_tree import predict  # noqa: E402
from scripts.mine_pcy_rules import pcy, resolve_nfds_path  # noqa: E402

SEED = 42
BOOTSTRAP_REPS = 1000
LSH_QUERIES = 200
KEEP_RATIO = 1.15  # same threshold the miner uses to select candidate rules
RESULTS = ROOT_DIR / "data" / "report_results.json"
FIGURES = ROOT_DIR / "docs" / "figures"


def median_seconds(fn: Callable[[], Any], reps: int = 3) -> tuple[Any, float]:
    times = []
    for _ in range(reps):
        t0 = time.perf_counter()
        out = fn()
        times.append(time.perf_counter() - t0)
    return out, round(statistics.median(times), 3)


# ───────────────────── 1. Frequent pairs: direct counting vs A-Priori vs PCY ─────────────────────
def count_directly(baskets: list[tuple[int, ...]], min_count: int) -> tuple[dict, int]:
    counts: Counter = Counter()
    for b in baskets:
        counts.update(combinations(b, 2))
    return {p: c for p, c in counts.items() if c >= min_count}, len(counts)


def encode(item_sets: list[set[str]], max_support: float = 0.85) -> list[tuple[int, ...]]:
    n = len(item_sets)
    counts = Counter(i for s in item_sets for i in s)
    index = {name: k for k, name in enumerate(sorted(i for i, c in counts.items() if c / n <= max_support))}
    return [tuple(sorted(index[i] for i in s if i in index)) for s in item_sets]


def frequent_pairs(item_sets: list[set[str]]) -> tuple[dict, dict]:
    baskets = encode(item_sets)
    min_count = int(len(baskets) * 0.01)
    (direct, direct_counters), t_direct = median_seconds(lambda: count_directly(baskets, min_count))
    (f_a, s_a), t_apriori = median_seconds(lambda: fire_pipeline.apriori(baskets, min_count, 2))
    (f_p, s_p), t_pcy = median_seconds(lambda: pcy(baskets, min_count))
    pairs_a = {k: c for k, c in f_a.items() if len(k) == 2}
    pairs_p = {k: c for k, c in f_p.items() if len(k) == 2}
    result = {
        "baskets": len(baskets),
        "frequent_items": s_p["l1_frequent_items"],
        "direct_pair_counters": direct_counters,
        "apriori_candidates": s_a["c2_candidates"],
        "pcy_candidates": s_p["c2_candidates"],
        "pcy_buckets": s_p["n_buckets"],
        "candidate_reduction": round(1 - s_p["c2_candidates"] / s_a["c2_candidates"], 4),
        "frequent_pairs": len(pairs_p),
        "all_methods_identical": direct == pairs_a == pairs_p,
    }
    return result, {"direct": t_direct, "apriori": t_apriori, "pcy": t_pcy}


# ───────────────────── 2. Do 2020-2023 rules still hold in 2024-2025? ─────────────────────
def rule_stability(rules: list[dict], rejected: list[dict], test: list[dict], p95: float) -> dict:
    labels = {
        "대형 재산피해": [r["prop"] >= p95 for r in test],
        "인명피해": [r["cas"] > 0 for r in test],
    }

    def holds(rule: dict) -> bool:
        y = labels[rule["primary_target"]]
        a, b = rule["items"]
        hit = [t for r, t in zip(test, y, strict=True) if a in r["basket"] and b in r["basket"]]
        if not hit:
            return False
        base = sum(y) / len(y)
        lift = (sum(hit) / len(hit)) / base if base else 0.0
        return lift >= KEEP_RATIO

    def target_lift(rule: dict) -> float:
        return float(rule["lift_prop"] if rule["primary_target"] == "대형 재산피해" else rule["lift_cas"])

    return {
        "passed_rules": len(rules),
        "passed_kept": sum(map(holds, rules)),
        "rejected_rules": len(rejected),
        "rejected_kept": sum(map(holds, rejected)),
        # Passed rules start with larger lifts, so holding up better is not the effect of the test alone.
        "passed_mean_lift": round(sum(target_lift(r) for r in rules) / len(rules), 2) if rules else 0.0,
        "rejected_mean_lift": round(sum(target_lift(r) for r in rejected) / len(rejected), 2) if rejected else 0.0,
        "keep_lift_threshold": KEEP_RATIO,
    }


# ───────────────────── 3. Condition pairs vs the single most dangerous condition ─────────────────────
def grouped_metrics(counts: Counter, column: int, share: float = 0.10) -> tuple[float, float]:
    """(hit rate in the top share, AUC) from counts of (pair score, single score, label); ties are shared evenly."""
    groups: dict[float, list[int]] = {}
    for key, c in counts.items():
        groups.setdefault(key[column], [0, 0])[key[2]] += c
    n_neg, n_pos = (sum(g[i] for g in groups.values()) for i in (0, 1))
    room = take = (n_neg + n_pos) * share
    if take <= 0 or n_pos == 0 or n_neg == 0:
        return 0.0, float("nan")
    hits = wins = 0.0
    neg_below = n_neg
    for score in sorted(groups, reverse=True):
        neg, pos = groups[score]
        used = min(room, neg + pos)
        hits += pos * used / (neg + pos)
        room -= used
        neg_below -= neg
        wins += pos * (neg_below + neg / 2)
    return hits / take, wins / (n_pos * n_neg)


def paired_difference(a: list, b: list, y: list[bool], shares: tuple[float, ...] = (0.10,)) -> list[dict]:
    """Score a minus score b on the same fires: hit rate in each top share, and AUC, with 95% bootstrap intervals."""
    # Scores take few distinct values, so resampling (a, b, label) cells is exact and fast.
    cells = Counter(zip(a, b, y, strict=True))

    def differences(counts: Counter) -> list[tuple[float, float]]:
        pairs = [(grouped_metrics(counts, 0, k), grouped_metrics(counts, 1, k)) for k in shares]
        return [(p[0] - q[0], p[1] - q[1]) for p, q in pairs]

    rng = random.Random(SEED)
    keys = sorted(cells)
    weights = [cells[k] for k in keys]
    boots = [differences(Counter(rng.choices(keys, weights, k=len(y)))) for _ in range(BOOTSTRAP_REPS)]

    def ci(share_index: int, metric: int) -> list[float]:
        v = sorted(d[share_index][metric] for d in boots)
        return [round(v[int(len(v) * 0.025)], 4), round(v[int(len(v) * 0.975) - 1], 4)]

    out = []
    for n, (share, (hit_diff, auc_diff)) in enumerate(zip(shares, differences(cells), strict=True)):
        # Self-check: the grouped formulas must agree with validate_scores.py.
        assert abs(hit_diff - (vs.top_share_hit_rate(a, y, share) - vs.top_share_hit_rate(b, y, share))) < 1e-9
        assert abs(auc_diff - (vs.roc_auc(a, y) - vs.roc_auc(b, y))) < 1e-9
        out.append({
            "top_share": share,
            "hit_rate_difference": round(hit_diff, 4),
            "hit_rate_difference_ci95": ci(n, 0),
            "auc_difference": round(auc_diff, 4),
            "auc_difference_ci95": ci(n, 1),
        })
    return out


def score_pair_and_single(
    rules: list[dict], train: list[dict], test: list[dict], cut: float, cap: float | None = 60.0
) -> tuple[list, list, list]:
    lifts = vs.single_item_lifts(train, [r["prop"] >= cut for r in train])
    pair = [vs.pcy_points(r["basket"], rules, "lift_prop", vs.PCY_LOG_COEF_LIFT, cap=cap) for r in test]
    single = [max((lifts[i] for i in r["basket"] if i in lifts), default=1.0) for r in test]
    return pair, single, [r["prop"] >= cut for r in test]


def pair_vs_single(
    rules: list[dict], passed: list[dict], rejected: list[dict], train: list[dict], test: list[dict], p95: float
) -> dict:
    pair, single, y = score_pair_and_single(rules, train, test, p95)
    lifts = vs.single_item_lifts(train, [r["prop"] >= p95 for r in train])
    missed = [r["basket"] for r, p, t in zip(test, pair, y, strict=True) if t and p == 0]

    def matches_prop(pool: list[dict], basket: set[str], require_bonf: bool) -> bool:
        return any(
            basket.issuperset(q["items"])
            and q.get("lift_prop", 0.0) >= 1.15
            and (not require_bonf or q.get("bonf_prop", True))
            for q in pool
        )

    return {
        "test_fires": len(test),
        "test_large_loss": sum(y),
        **paired_difference(pair, single, y)[0],
        "bootstrap_reps": BOOTSTRAP_REPS,
        # The single-condition baseline: everything in its top 10% is one large tie at the highest lift.
        "single_best_condition": max(lifts, key=lambda i: lifts[i]),
        "single_top_tie_share": round(sum(s == max(single) for s in single) / len(single), 4),
        # Large losses no selected property rule describes, split by why: trimmed after passing, rejected by the test, or never tested.
        "large_loss_without_any_rule": len(missed),
        "missed_but_matching_a_passed_pair": sum(matches_prop(passed, b, require_bonf=True) for b in missed),
        "missed_but_matching_only_a_rejected_pair": sum(
            matches_prop(rejected, b, require_bonf=False) and not matches_prop(passed, b, require_bonf=True) for b in missed
        ),
    }


def alternatives(
    rules: list[dict], passed: list[dict], rejected: list[dict], train: list[dict], test: list[dict], p95: float
) -> dict:
    """Neighbours of the pair score: a depth-4 decision tree, and the dropped pairs put back."""
    shares = (0.02, 0.05, 0.10)
    pair, _, y = score_pair_and_single(rules, train, test, p95)
    tree, vocab = vs.train_tree([r["basket"] for r in train], [r["prop"] >= p95 for r in train], 4)
    scores = [predict(tree, r["basket"], vocab) for r in test]

    def hits(s: list[float]) -> dict[str, float]:
        return {f"{k:.0%}": round(vs.top_share_hit_rate(s, y, k), 4) for k in shares}

    def put_back(pool: list[dict], require_bonf: bool) -> dict:
        every = [vs.pcy_points(r["basket"], pool, "lift_prop", vs.PCY_LOG_COEF_LIFT, require_bonf=require_bonf) for r in test]
        recovered = [e for p, e, t in zip(pair, every, y, strict=True) if t and p == 0 and e > 0]
        n_take = len(every) * 0.10
        sorted_every = sorted(every, reverse=True)
        lowest_in_top10 = sorted_every[min(len(sorted_every) - 1, max(0, int(n_take) - 1))]
        strict_above = sum(s > lowest_in_top10 for s in every)
        tied_at_cut = sum(s == lowest_in_top10 for s in every)
        tie_share = max(0.0, min(1.0, (n_take - strict_above) / tied_at_cut)) if tied_at_cut else 0.0
        rec_strict = sum(e > lowest_in_top10 for e in recovered)
        rec_tied = sum(e == lowest_in_top10 for e in recovered)
        rec_in_top10 = rec_strict + rec_tied * tie_share
        return {
            "hit_rate_by_share": hits(every),
            "auc": round(vs.roc_auc(every, y), 4),
            "large_losses_recovered": len(recovered),
            "recovered_in_top10": int(rec_in_top10) if rec_tied == 0 else round(rec_in_top10, 2),
        }

    return {
        "tree_hit_rate_by_share": hits(scores),
        "tree_minus_pair": paired_difference(scores, pair, y, shares),
        "all_passed_pairs": put_back(passed, require_bonf=True),
        "all_tested_pairs": put_back(passed + rejected, require_bonf=False),
    }


def two_singles(basket: set[str], lifts: dict[str, float]) -> float:
    """Risk if the two worst conditions simply multiplied, i.e. no interaction between them."""
    return round(math.prod(sorted((lifts.get(i, 1.0) for i in basket), reverse=True)[:2]), 6)


def log_odds_interaction(train: list[dict], flags: list[bool], a: str, b: str) -> tuple[float, float, float]:
    """2x2x2 분할표의 로그-오즈 교호작용항 gamma = log(OR_11) - log(OR_10) - log(OR_01) 및 양측 p-value(Wald)."""
    # cells[(has_a, has_b)] = [neg, pos]
    cells = {(0, 0): [0, 0], (1, 0): [0, 0], (0, 1): [0, 0], (1, 1): [0, 0]}
    for r, y in zip(train, flags, strict=True):
        cells[(int(a in r["basket"]), int(b in r["basket"]))][int(y)] += 1
    # Haldane-Anscombe 0.5 보정으로 0-셀 방지
    lo = {k: math.log((v[1] + 0.5) / (v[0] + 0.5)) for k, v in cells.items()}
    gamma = lo[(1, 1)] - lo[(1, 0)] - lo[(0, 1)] + lo[(0, 0)]
    se = math.sqrt(sum(1.0 / (v[0] + 0.5) + 1.0 / (v[1] + 0.5) for v in cells.values()))
    z = gamma / se if se > 0 else 0.0
    p = math.erfc(abs(z) / math.sqrt(2.0))
    return gamma, z, p


def interaction(rules: list[dict], train: list[dict], test: list[dict], p95: float) -> dict:
    """Is a pair more than its two parts? Compare each rule with the product of its single lifts and log-odds interaction."""
    pair, single, y = score_pair_and_single(rules, train, test, p95)
    train_flags = [r["prop"] >= p95 for r in train]
    lifts = vs.single_item_lifts(train, train_flags)
    steel = [r for r in train if "구조(기둥벽):철골조" in r["basket"]]
    product = [two_singles(r["basket"], lifts) for r in test]
    prop_rules = sorted(
        (r for r in rules if r.get("bonf_prop", r["primary_target"] == "대형 재산피해")),
        key=lambda r: -r["lift_prop"],
    )
    expected = [lifts.get(r["items"][0], 1.0) * lifts.get(r["items"][1], 1.0) for r in prop_rules]
    lo_stats = [log_odds_interaction(train, train_flags, r["items"][0], r["items"][1]) for r in prop_rules]
    bonf_cut = 0.05 / len(prop_rules) if prop_rules else 0.05
    return {
        "hit_rate_by_share": {
            f"{share:.0%}": {
                "pair": round(vs.top_share_hit_rate(pair, y, share), 4),
                "two_singles_multiplied": round(vs.top_share_hit_rate(product, y, share), 4),
                "single": round(vs.top_share_hit_rate(single, y, share), 4),
            }
            for share in (0.02, 0.05, 0.10, 0.20)
        },
        "product_auc": round(vs.roc_auc(product, y), 4),
        "pair_minus_product": paired_difference(pair, product, y, (0.02, 0.05, 0.10)),
        "steel_fires_in_industrial": round(sum("장소대:산업시설" in r["basket"] for r in steel) / len(steel), 4),
        "property_rules": len(prop_rules),
        "rules_above_product": sum(r["lift_prop"] > e for r, e in zip(prop_rules, expected, strict=True)),
        "log_odds_positive_sig_p05": sum(g > 0 and p < 0.05 for g, _, p in lo_stats),
        "log_odds_positive_sig_bonf": sum(g > 0 and p < bonf_cut for g, _, p in lo_stats),
        "log_odds_negative_sig_p05": sum(g < 0 and p < 0.05 for g, _, p in lo_stats),
        "log_odds_negative_sig_bonf": sum(g < 0 and p < bonf_cut for g, _, p in lo_stats),
        "top_rules": [
            {
                "items": r["items"],
                "lift": r["lift_prop"],
                "single_lifts": [round(lifts.get(i, 1.0), 2) for i in r["items"]],
                "product_of_singles": round(e, 2),
                "log_odds_gamma": round(st[0], 3),
                "log_odds_p": round(st[2], 4),
            }
            for r, e, st in zip(prop_rules[:8], expected[:8], lo_stats[:8], strict=True)
        ],
    }


def sensitivity(all_props: list, records: list[dict]) -> list[dict]:
    """Repeat the pair-vs-single comparison for other years (strict rolling origin) and other definitions of a large loss."""
    out = []
    for train_years, test_years, quantile in (
        ((2020, 2021), (2022,), 0.95),
        ((2020, 2021, 2022), (2023,), 0.95),
        (vs.TRAIN_YEARS, (2024,), 0.95),
        ((2020, 2021, 2022, 2023, 2024), (2025,), 0.95),
        (vs.TRAIN_YEARS, vs.TEST_YEARS, 0.90),
        (vs.TRAIN_YEARS, vs.TEST_YEARS, 0.99),
    ):
        train, test = vs.split(records, train_years), vs.split(records, test_years)
        props = sorted(p for y, p in all_props if y in train_years)
        cut = props[min(len(props) - 1, int(len(props) * quantile))]
        rules, _ = vs.derive_bonferroni_rules(train, cut, verbose=False)
        pair, single, y = score_pair_and_single(rules, train, test, cut, cap=60.0)
        row: dict[str, Any] = {
            "train": f"{train_years[0]}-{train_years[-1]}",
            "test": "-".join(map(str, test_years)),
            "large_loss_top_share": round(1 - quantile, 2),
            "pair_top10": round(vs.top_share_hit_rate(pair, y), 4),
            "single_top10": round(vs.top_share_hit_rate(single, y), 4),
            "max_pair_score": max(pair),
            "at_cap60_count": sum(s >= 60.0 for s in pair),
        }
        if quantile == 0.99:
            pair_uncapped, _, _ = score_pair_and_single(rules, train, test, cut, cap=None)
            row["at_cap60_share"] = round(row["at_cap60_count"] / len(pair), 4)
            row["pair_uncapped_top10"] = round(vs.top_share_hit_rate(pair_uncapped, y, 0.10), 4)
            row["pair_uncapped_top2"] = round(vs.top_share_hit_rate(pair_uncapped, y, 0.02), 4)
            row["single_top2"] = round(vs.top_share_hit_rate(single, y, 0.02), 4)
        out.append(row)
    return out


def without_items(train: list[dict], test: list[dict], p95: float) -> dict:
    """Repeat the comparison after removing conditions that are not properties of the building."""
    out = {}
    for name, prefixes in (
        ("without_dispatch_time", ("출동도착:",)),
        ("building_items_only", ("출동도착:", "시간대:", "계절:", "습도:")),
    ):
        tr, te = ([{**r, "basket": {i for i in r["basket"] if not i.startswith(prefixes)}} for r in part] for part in (train, test))
        rules, _ = vs.derive_bonferroni_rules(tr, p95, verbose=False)
        pair, single, y = score_pair_and_single(rules, tr, te, p95)
        out[name] = {"pair_top10": round(vs.top_share_hit_rate(pair, y), 4), "single_top10": round(vs.top_share_hit_rate(single, y), 4)}
    return out


def condition_example(all_props: list, records: list[dict]) -> dict:
    """The opening example: how often a building fire of 2020-2025 became a large loss, overall and under two conditions."""
    cut = vs.p95_threshold([p for _, p in all_props])
    steel, night = "구조(기둥벽):철골조", "시간대:심야(00-06)"

    def rate(*items: str) -> float:
        losses = [r["prop"] >= cut for r in records if r["basket"].issuperset(items)]
        return sum(losses) / len(losses)

    base = rate()
    rows = {"all": rate(), "steel": rate(steel), "night": rate(night), "steel_and_night": rate(steel, night)}
    return {k: {"large_loss_rate": round(v, 4), "times_average": round(v / base, 2)} for k, v in rows.items()}


def demo_quality() -> dict:
    """How much of the saved Jochiwon map is estimated rather than recorded."""
    with gzip.open(ROOT_DIR / "data" / "demo_jochiwon.json.gz", "rt", encoding="utf-8") as f:
        props = [b["properties"] for b in json.load(f)["buildings"]["features"]]
    shops = [p for p in props if p["usage"] == "제1·2종 근린생활시설"]
    return {
        "buildings": len(props),
        "usage_or_structure_estimated": sum(not (p["has_real_usage"] and p["has_real_struct"]) for p in props),
        "any_rule_item_estimated": sum(
            not (p["has_real_usage"] and p["has_real_struct"] and p["has_real_roof"] and p["has_real_floors"]) for p in props
        ),
        "shops_treated_as_restaurants": sum("장소중:음식점" in p["static_basket"] for p in shops),
    }


# ───────────────────── 4. MinHash + LSH vs exact Jaccard ─────────────────────
def lsh_quality() -> tuple[dict, dict]:
    index = lsh.get_lsh_index()
    patterns, rows = index.pattern_sets, lsh.ROWS_PER_BAND
    queries = random.Random(SEED).sample(range(len(patterns)), LSH_QUERIES)
    recalls, shares, t_exact, t_lsh = [], [], [], []

    def top10(q: int, ids: Any) -> list[float]:
        s = patterns[q]
        # The query itself is excluded, otherwise one of the ten hits would be free.
        return sorted((len(s & patterns[i]) / len(s | patterns[i]) for i in ids if i != q), reverse=True)[:10]

    for q in queries:
        t0 = time.perf_counter()
        exact = top10(q, range(len(patterns)))
        t1 = time.perf_counter()
        sig = index._compute_minhash(patterns[q])
        cand: set[int] = set()
        for b in range(lsh.NUM_BANDS):
            cand.update(index.band_buckets[b].get(sig[b * rows : (b + 1) * rows], ()))
        found = top10(q, cand)
        t2 = time.perf_counter()
        # 동점(tie) 보정 Recall@10: 10위 경계보다 엄격히 높은 항목은 실제 찾은 수만 인정하고,
        # 10위 경계와 동점인 항목은 상위 10개에 남은 슬롯 수(tie_needed)까지만 인정한다.
        if not exact:
            recalls.append(1.0)
        else:
            cutoff = exact[-1]
            strict_gt_needed = sum(x > cutoff for x in exact)
            tie_needed = len(exact) - strict_gt_needed
            found_gt = sum(x > cutoff for x in found)
            found_eq = sum(x == cutoff for x in found)
            recalls.append((found_gt + min(found_eq, tie_needed)) / len(exact))
        cand_others = len(cand) - (1 if q in cand else 0)
        shares.append(cand_others / max(1, len(patterns) - 1))
        t_exact.append(t1 - t0)
        t_lsh.append(t2 - t1)
    result = {
        "fires": len(index.records),
        "distinct_patterns": len(patterns),
        "queries": LSH_QUERIES,
        "mean_share_compared": round(statistics.mean(shares), 4),
        "mean_recall_at_10": round(statistics.mean(recalls), 4),
        "min_recall_at_10": min(recalls),
    }
    timing = {
        "exact_median_ms": round(statistics.median(t_exact) * 1000, 2),
        "lsh_median_ms": round(statistics.median(t_lsh) * 1000, 2),
    }
    return result, timing


# ───────────────────── Figures: one claim, one chart ─────────────────────
INK, MUTED, GRID, EMPHASIS, OTHER = "#22303a", "#6b6b6b", "#d9d9d9", "#c4432f", "#9aa3a8"


def bar_chart(name: str, title: str, note: str, rows: list[tuple[str, float, str, bool]]) -> None:
    """Horizontal bars from zero with direct labels; the highlighted row carries the claim."""
    left, width, step, top = 300, 860, 46, 92
    height = top + step * len(rows) + 24
    scale = (width - left - 150) / max(v for _, v, _, _ in rows)
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="{escape(title)}" font-family="Apple SD Gothic Neo, Malgun Gothic, Noto Sans KR, sans-serif">',
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
        f'<text x="24" y="34" font-size="20" font-weight="700" fill="{INK}">{escape(title)}</text>',
        f'<text x="24" y="60" font-size="13" fill="{MUTED}">{escape(note)}</text>',
        f'<line x1="{left}" y1="{top - 8}" x2="{left}" y2="{height - 20}" stroke="{GRID}"/>',
    ]
    for k, (label, value, shown, emphasized) in enumerate(rows):
        y, w = top + k * step, max(value * scale, 5)
        weight = 700 if emphasized else 400
        parts += [
            f'<text x="{left - 12}" y="{y + 16}" font-size="15" text-anchor="end" font-weight="{weight}" fill="{INK}">{escape(label)}</text>',
            f'<path d="M{left} {y}h{w - 4:.1f}q4 0 4 4v14q0 4 -4 4h-{w - 4:.1f}z" fill="{EMPHASIS if emphasized else OTHER}"/>',
            f'<text x="{left + w + 10:.1f}" y="{y + 16}" font-size="15" font-weight="{weight}" fill="{INK}">{escape(shown)}</text>',
        ]
    FIGURES.mkdir(parents=True, exist_ok=True)
    (FIGURES / f"{name}.svg").write_text("\n".join([*parts, "</svg>\n"]), encoding="utf-8")


def draw(res: dict) -> None:
    prop, cas = res["validation"]["property"], res["validation"]["casualty"]
    st, sim, fp = res["rule_stability"], res["lsh"], res["frequent_pairs"]["building_fires"]
    t = res["timing"]["frequent_pairs_seconds"]["building_fires"]

    hit = lambda label, key, on=False: (label, prop[key]["top10_hit_rate"], f"{prop[key]['top10_hit_rate']:.1%}", on)  # noqa: E731
    bar_chart(
        "fig1_top10_hit_rate", "고위험 상위 10%에서는 두 조건을 함께 볼 때 더 정확하다",
        f"점수 상위 10% 화재 중 실제 대형 재산피해 비율 · 2024-2025년 화재 {res['pair_vs_single']['test_fires']:,}건",
        [("전체 평균", prop["base_rate"], f"{prop['base_rate']:.1%}", False),
         hit("심야 여부만", "baseline_night"), hit("건물 구조만", "baseline_struct"),
         hit("가장 위험한 조건 하나", "baseline_single_item"), hit("조건 두 개의 조합 (우리 방법)", "pcy_lift", True),
         hit("결정 트리 (참고)", "tree")],
    )
    shares = res["interaction"]["hit_rate_by_share"]
    bar_chart(
        "fig2_interaction", "가장 위험한 쪽으로 갈수록 쌍을 직접 센 효과가 커진다",
        "점수 상위 구간별 실제 대형 재산피해 비율 · 2024-2025년 화재",
        [(f"상위 {s} · {label}", shares[s][key], f"{shares[s][key]:.1%}", key == "pair")
         for s in ("2%", "5%", "10%")
         for label, key in (("쌍을 직접 셈", "pair"), ("두 위험을 곱함", "two_singles_multiplied"))],
    )
    bar_chart(
        "fig3_rule_stability", "검정을 통과한 규칙이 이후 2년에도 더 잘 유지됐다",
        f"2020-2023년 규칙이 2024-2025년에도 향상도(Lift) {KEEP_RATIO} 이상인 비율 (2m 본페로니)",
        [("본페로니 통과", st["passed_kept"] / st["passed_rules"], f"{st['passed_kept'] / st['passed_rules']:.1%} ({st['passed_kept']}/{st['passed_rules']})", True),
         ("본페로니 탈락", st["rejected_kept"] / st["rejected_rules"], f"{st['rejected_kept'] / st['rejected_rules']:.1%} ({st['rejected_kept']}/{st['rejected_rules']})", False)],
    )
    pv = res["pair_vs_single"]
    found = round(prop["pcy_lift"]["top10_hit_rate"] * pv["test_fires"] * 0.10)
    no_rule = pv["large_loss_without_any_rule"]
    low = pv["test_large_loss"] - found - no_rule
    bar_chart(
        "fig7_missed", f"놓친 화재 중 {no_rule}건은 걸린 재산피해 규칙이 없다",
        f"2024-2025년 대형 재산피해 {pv['test_large_loss']:,}건을 상위 10%로 찾은 결과",
        [("찾음", found, f"약 {found:,}건", False), ("점수가 낮아 놓침", low, f"약 {low:,}건", False), ("걸린 규칙이 없음", no_rule, f"{no_rule}건", True)],
    )
    # 그림 6: 0부터 시작하는 정직한 축 + 0.5 무작위 기준선 표시
    left, width, step, top = 310, 860, 44, 92
    cas_rows = [
        ("재산피해 전용 점수", cas["pcy_lift"]["auc"], False),
        ("가장 위험한 조건 하나", cas["baseline_single_item"]["auc"], False),
        ("인명피해 검정을 통과한 쌍으로 채점", cas["pcy_target_only"]["auc"], True),
        ("결정 트리 (깊이 4, 연면적 제외)", cas["tree_d4_no_area"]["auc"], False),
        ("결정 트리 (깊이 6, 연면적 포함)", cas["tree"]["auc"], False),
    ]
    height = top + step * len(cas_rows) + 30
    scale = (width - left - 120) / 0.70
    x50 = left + 0.50 * scale
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="인명피해 AUC" font-family="Apple SD Gothic Neo, Malgun Gothic, Noto Sans KR, sans-serif">',
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
        f'<text x="24" y="34" font-size="20" font-weight="700" fill="{INK}">인명피해는 재산피해와 따로 채점해야 한다</text>',
        f'<text x="24" y="60" font-size="13" fill="{MUTED}">인명피해 AUC (0부터 표시 · 점선은 무작위 0.500 기준선)</text>',
        f'<line x1="{left}" y1="{top - 8}" x2="{left}" y2="{height - 24}" stroke="{GRID}"/>',
        f'<line x1="{x50:.1f}" y1="{top - 8}" x2="{x50:.1f}" y2="{height - 24}" stroke="#b91c1c" stroke-dasharray="4 4" stroke-width="1.2"/>',
        f'<text x="{x50:.1f}" y="{height - 8}" font-size="12" text-anchor="middle" fill="#b91c1c">무작위 (0.500)</text>',
    ]
    for k, (label, val, emp) in enumerate(cas_rows):
        y, w = top + k * step, max(val * scale, 5)
        wt = 700 if emp else 400
        parts += [
            f'<text x="{left - 12}" y="{y + 16}" font-size="14" text-anchor="end" font-weight="{wt}" fill="{INK}">{escape(label)}</text>',
            f'<path d="M{left} {y}h{w - 4:.1f}q4 0 4 4v14q0 4 -4 4h-{w - 4:.1f}z" fill="{EMPHASIS if emp else OTHER}"/>',
            f'<text x="{left + w + 10:.1f}" y="{y + 16}" font-size="14" font-weight="{wt}" fill="{INK}">{val + 1e-12:.3f}</text>',
        ]
    FIGURES.mkdir(parents=True, exist_ok=True)
    (FIGURES / "fig4_casualty_auc.svg").write_text("\n".join([*parts, "</svg>\n"]), encoding="utf-8")

    bar_chart(
        "fig5_pcy_time", "이 규모에서는 PCY가 단순 집계보다 빠르지 않다",
        f"건축물 화재 {fp['baskets']:,}건 · 세 방법의 빈발 쌍 {fp['frequent_pairs']}개는 같음 · 3회 중앙값",
        [("단순 집계", t["direct"], f"{t['direct']:.2f}초", False), ("A-Priori", t["apriori"], f"{t['apriori']:.2f}초", False), ("PCY", t["pcy"], f"{t['pcy']:.2f}초", True)],
    )
    # 그림 8: 방향성이 다른 두 지표를 별도 게이지 카드로 분리
    comp_pct = sim["mean_share_compared"] * 100
    rec_pct = sim["mean_recall_at_10"] * 100
    lsh_svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 860 215" role="img" '
        'aria-label="LSH 효율과 재현율" font-family="Apple SD Gothic Neo, Malgun Gothic, Noto Sans KR, sans-serif">',
        '<rect width="860" height="215" fill="#ffffff"/>',
        f'<text x="24" y="34" font-size="20" font-weight="700" fill="{INK}">LSH는 {comp_pct:.1f}%만 비교하고도 유사 화재 대부분을 찾는다</text>',
        f'<text x="24" y="60" font-size="13" fill="{MUTED}">화재 조건 패턴 {sim["distinct_patterns"]:,}개({sim["fires"]:,}건) · 질의 {sim["queries"]}개 평균 · 정확한 자카드 검색 대비</text>',
        # 좌측 카드: 계산량 (낮을수록 좋음)
        '<rect x="24" y="82" width="392" height="114" rx="8" fill="#f8fafc" stroke="#e2e8f0"/>',
        f'<text x="44" y="108" font-size="14" font-weight="700" fill="{INK}">후보 비교 비율 (낮을수록 빠름)</text>',
        f'<text x="44" y="144" font-size="28" font-weight="800" fill="{INK}">{comp_pct:.1f}%</text>',
        f'<text x="148" y="142" font-size="13" fill="{MUTED}">전수 비교 대비 {100 - comp_pct:.1f}% 생략</text>',
        '<rect x="44" y="160" width="352" height="14" rx="7" fill="#e5e7eb"/>',
        f'<rect x="44" y="160" width="{max(comp_pct / 100 * 352, 8):.1f}" height="14" rx="7" fill="{OTHER}"/>',
        # 우측 카드: 정확도 (높을수록 좋음)
        '<rect x="444" y="82" width="392" height="114" rx="8" fill="#fef2f2" stroke="#fecaca"/>',
        f'<text x="464" y="108" font-size="14" font-weight="700" fill="{INK}">상위 10개 재현율 (높을수록 정확)</text>',
        f'<text x="464" y="144" font-size="28" font-weight="800" fill="{EMPHASIS}">{rec_pct:.1f}%</text>',
        f'<text x="582" y="142" font-size="13" fill="{MUTED}">최저 질의 재현율 {sim["min_recall_at_10"]:.0%}</text>',
        '<rect x="464" y="160" width="352" height="14" rx="7" fill="#fee2e2"/>',
        f'<rect x="464" y="160" width="{rec_pct / 100 * 352:.1f}" height="14" rx="7" fill="{EMPHASIS}"/>',
        '</svg>\n',
    ]
    (FIGURES / "fig6_lsh.svg").write_text("\n".join(lsh_svg), encoding="utf-8")


# ───────────────────── Run ─────────────────────
def compute(write_validation: bool = True) -> dict:
    path = resolve_nfds_path()
    print("[1/5] 시간 분할 검증 (validate_scores.py)")
    report = vs.main(write=write_validation)
    all_props, records = vs.load_building_records(path)
    train, test = vs.split(records, vs.TRAIN_YEARS), vs.split(records, vs.TEST_YEARS)
    p95 = vs.p95_threshold([p for y, p in all_props if y in vs.TRAIN_YEARS])
    rules, info = vs.derive_bonferroni_rules(train, p95, verbose=False)

    print("[2/5] 빈발 쌍: 단순 집계 · A-Priori · PCY")
    all_fires, _, _ = fire_pipeline.load_records(str(path), "")
    fp_all, t_all = frequent_pairs([b for b, _, _ in all_fires])
    fp_bld, t_bld = frequent_pairs([r["basket"] for r in records])

    print("[3/5] 규칙의 미래 유지율")
    stability = rule_stability(info["passed_pool"], info["rejected_pool"], test, p95)
    print(f"[4/5] 조합과 단일 조건 비교 (부트스트랩 {BOOTSTRAP_REPS}회)")
    comparison = pair_vs_single(rules, info["passed_pool"], info["rejected_pool"], train, test, p95)
    synergy = interaction(rules, train, test, p95)
    neighbours = alternatives(rules, info["passed_pool"], info["rejected_pool"], train, test, p95)
    robustness = sensitivity(all_props, records)
    restricted = without_items(train, test, p95)
    print("[5/5] LSH 재현율")
    lsh_result, lsh_timing = lsh_quality()

    def validation(key: str) -> dict:
        t = report["targets"][key]
        keep = ("auc", "auc_ci95", "top10_hit_rate")
        return {"base_rate": t["base_rate_test"], **{m: {k: v[k] for k in keep} for m, v in t["methods"].items()}}

    return {
        "seed": SEED,
        "data": {"all_fires": len(all_props), "building_fires": len(records), "train": len(train), "test": len(test), "large_loss_cut_krw_thousand": round(p95)},
        "condition_example": condition_example(all_props, records),
        "frequent_pairs": {"all_fires": fp_all, "building_fires": fp_bld},
        "rule_stability": stability,
        "validation": {"property": validation("property"), "casualty": validation("casualty")},
        "pair_vs_single": comparison,
        "interaction": synergy,
        "alternatives": neighbours,
        "sensitivity": robustness,
        "restricted_items": restricted,
        "demo_map": demo_quality(),
        "lsh": lsh_result,
        "timing": {
            "machine": f"{platform.system()} {platform.machine()}, Python {platform.python_version()}",
            "frequent_pairs_seconds": {"all_fires": t_all, "building_fires": t_bld},
            "lsh": lsh_timing,
        },
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="compare with the committed results instead of writing")
    args = ap.parse_args()
    if args.check and not RESULTS.exists():
        sys.exit(f"{RESULTS.name} not found; run without --check first")
    res = compute(write_validation=not args.check)
    if args.check:
        saved = json.loads(RESULTS.read_text(encoding="utf-8"))
        different = [k for k in res if k != "timing" and res[k] != saved.get(k)]
        if different:
            sys.exit("MISMATCH: " + ", ".join(different))
        print("OK: all numbers match data/report_results.json (timings not compared)")
        return
    RESULTS.write_text(json.dumps(res, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    draw(res)
    print("saved: data/report_results.json, docs/figures/*.svg")


if __name__ == "__main__":
    main()
