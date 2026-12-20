"""Apriori와 PCY(k=2) 직접 구현, 결과별 규칙 통계, 연도 분리 검증.

두 알고리즘은 같은 빈발 쌍(L2)을 얻고, PCY는 2차 집계에서 세어야 할 후보 쌍(C2)을 줄인다.
계산은 numpy로 벡터화했고 알고리즘의 단계(1차 집계 → 후보 → 2차 집계)는 그대로 따른다.
"""
from __future__ import annotations

import math
import time
from itertools import combinations

import numpy as np
from scipy import sparse

from . import data

HASH_MULT = 2654435761
BYTES_PER_COUNTER = 12  # (항목, 항목, 건수) 삼중쌍 표 방식 기준의 개략값


def _pairs(M: np.ndarray, rows: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """각 장바구니에서 항목 두 개의 모든 쌍을 만든다(항목 id 오름차순이라 a<b)."""
    sub = M[rows]
    K = sub.shape[1]
    A, B = [], []
    for i in range(K - 1):
        for j in range(i + 1, K):
            ok = sub[:, j] != data.PAD
            A.append(sub[ok, i])
            B.append(sub[ok, j])
    return np.concatenate(A).astype(np.int64), np.concatenate(B).astype(np.int64)


def _hash(a: np.ndarray, b: np.ndarray, V: int, nb: int) -> np.ndarray:
    return (((a * V + b) * HASH_MULT) & 0xFFFFFFFF) % nb


def mine_pairs(rows: np.ndarray, features: str = "full", min_support: float = 0.01,
               n_buckets: int = 1024) -> dict:
    """Apriori와 PCY를 같은 자료·지지도에서 실행하고 빈발 쌍과 비교 지표를 돌려준다."""
    M = data.basket_matrix(features)
    V = len(data.get()["vocab"])
    n = len(rows)
    s = max(1, math.ceil(min_support * n))
    sub = M[rows]
    A, B = _pairs(M, rows)

    # ---- 1차 집계: 항목 건수 (PCY는 같은 단계에서 쌍을 해시 버킷에 센다)
    t0 = time.perf_counter()
    flat = sub[sub != data.PAD]
    c1 = np.bincount(flat, minlength=V)
    t_apriori_p1 = time.perf_counter() - t0
    freq_item = c1 >= s

    t0 = time.perf_counter()
    bucket = np.bincount(_hash(A, B, V, n_buckets), minlength=n_buckets)
    bitmap = bucket >= s
    t_pcy_p1 = t_apriori_p1 + (time.perf_counter() - t0)

    L1 = np.flatnonzero(freq_item)
    m = len(L1)
    both = freq_item[A] & freq_item[B]

    # ---- Apriori 2차 집계: 빈발 항목끼리의 모든 쌍이 후보
    t0 = time.perf_counter()
    c2_apriori = m * (m - 1) // 2
    key = A[both] * V + B[both]
    cnt = np.bincount(key, minlength=V * V)
    L2_a = np.flatnonzero(cnt >= s)
    t_apriori = t_apriori_p1 + (time.perf_counter() - t0)

    # ---- PCY 2차 집계: 빈발 항목쌍 중 해시 버킷이 빈발인 것만 후보
    t0 = time.perf_counter()
    if m >= 2:
        ia, ib = np.array(list(combinations(L1.tolist(), 2))).T
        cand_mask = bitmap[_hash(ia.astype(np.int64), ib.astype(np.int64), V, n_buckets)]
        c2_pcy = int(cand_mask.sum())
        cand_keys = (ia * V + ib)[cand_mask]
    else:
        c2_pcy, cand_keys = 0, np.array([], dtype=np.int64)
    is_cand = np.zeros(V * V, dtype=bool)
    is_cand[cand_keys] = True
    cnt_p = np.bincount(key[is_cand[key]], minlength=V * V)
    L2_p = np.flatnonzero(cnt_p >= s)
    t_pcy = t_pcy_p1 + (time.perf_counter() - t0)

    identical = bool(np.array_equal(L2_a, L2_p))
    inv = data.get()["inv"]
    pairs = [{"a": int(k // V), "b": int(k % V), "items": [inv[int(k // V)], inv[int(k % V)]],
              "count": int(cnt_p[k])} for k in L2_p]
    pairs.sort(key=lambda x: -x["count"])
    bitmap_bytes = n_buckets / 8
    return {
        "n_baskets": n, "min_support": min_support, "min_count": s, "features": features,
        "n_buckets": n_buckets, "vocab": V, "l1": int(m),
        "apriori": {"c2": int(c2_apriori), "l2": int(len(L2_a)), "seconds": round(t_apriori, 4),
                    "counter_bytes": int(c2_apriori * BYTES_PER_COUNTER)},
        "pcy": {"c2": int(c2_pcy), "l2": int(len(L2_p)), "seconds": round(t_pcy, 4),
                "frequent_buckets": int(bitmap.sum()), "bitmap_bytes": int(bitmap_bytes),
                "counter_bytes": int(c2_pcy * BYTES_PER_COUNTER + bitmap_bytes)},
        "c2_reduction": round(1 - c2_pcy / c2_apriori, 4) if c2_apriori else 0.0,
        "identical_l2": identical,
        "pairs": pairs,
    }


def _indicator(rows: np.ndarray, features: str) -> sparse.csr_matrix:
    M = data.basket_matrix(features)[rows]
    V = len(data.get()["vocab"])
    ok = M != data.PAD
    r = np.repeat(np.arange(len(rows)), ok.sum(axis=1))
    return sparse.csr_matrix((np.ones(len(r), dtype=np.float32), (r, M[ok])), shape=(len(rows), V))


def pair_stats(rows: np.ndarray, pairs: list[dict], features: str, flags: dict[str, np.ndarray]) -> dict:
    """각 쌍의 전체 건수와 결과별 건수를 한 번에 센다."""
    X = _indicator(rows, features)
    ia = np.array([p["a"] for p in pairs], dtype=np.int64)
    ib = np.array([p["b"] for p in pairs], dtype=np.int64)
    both = X[:, ia].multiply(X[:, ib]).tocsc()
    out = {"n": int(len(rows)), "total": np.asarray(both.sum(axis=0)).ravel().astype(int), "o": {}, "N_o": {}}
    for k, f in flags.items():
        fv = f.astype(np.float32)
        out["o"][k] = np.asarray(both.T.dot(fv)).ravel().astype(int)
        out["N_o"][k] = int(f.sum())
    return out


def _wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return ((c - h) / d, (c + h) / d)


def rr_stats(a: int, n1: int, c: int, n0: int) -> dict:
    """a/n1: 조합이 있는 집단의 피해 건수/전체, c/n0: 조합이 없는 집단. 상대위험도와 95% 신뢰구간."""
    r1 = a / n1 if n1 else float("nan")
    r0 = c / n0 if n0 else float("nan")
    out = {"rate_with": r1, "rate_without": r0, "rr": None, "lo": None, "hi": None, "p": None}
    if n1 and n0 and a > 0 and c > 0:
        rr = r1 / r0
        se = math.sqrt(1 / a - 1 / n1 + 1 / c - 1 / n0)
        out.update(rr=rr, lo=math.exp(math.log(rr) - 1.96 * se), hi=math.exp(math.log(rr) + 1.96 * se),
                   p=math.erfc(abs(math.log(rr) / se) / math.sqrt(2)))
    return out


# 후보 규칙 선별 기준(연구팀이 정한 값; 사이트·보고서와 동일하게 공개한다)
CRITERIA = {"min_total": 15, "min_outcome": 5, "min_ratio": 1.15}


def extract_rules(train_rows: np.ndarray, features: str, min_support: float, n_buckets: int,
                  outcomes: list[str], prop_thr: float) -> dict:
    """훈련 기간 자료에서 PCY로 빈발 쌍을 찾고, 결과별 '연관 배수'로 후보 규칙을 남긴다.

    연관 배수 = P(조합 | 결과가 있는 화재) / P(조합 | 결과가 없는 화재).
    """
    mined = mine_pairs(train_rows, features, min_support, n_buckets)
    flags = data.outcome_flags(train_rows, prop_thr)
    flags = {k: v for k, v in flags.items() if k in outcomes}
    st = pair_stats(train_rows, mined["pairs"], features, flags)
    N = st["n"]
    rules = []
    for i, p in enumerate(mined["pairs"]):
        tot = int(st["total"][i])
        for k in flags:
            a = int(st["o"][k][i])
            No = st["N_o"][k]
            if tot < CRITERIA["min_total"] or a < CRITERIA["min_outcome"] or No == 0 or No == N:
                continue
            p_in = a / No
            p_out = (tot - a) / (N - No)
            ratio = p_in / p_out if p_out > 0 else float("inf")
            if ratio < CRITERIA["min_ratio"]:
                continue
            rr = rr_stats(a, tot, No - a, N - tot)
            rules.append({"items": p["items"], "a": p["a"], "b": p["b"], "outcome": k, "train_total": tot,
                          "train_outcome": a, "ratio": round(ratio, 3), "interest": round(a / tot - No / N, 4), "train_rr": rr["rr"],
                          "train_rate_with": rr["rate_with"], "train_rate_without": rr["rate_without"]})
    rules.sort(key=lambda r: -r["ratio"])
    return {"mined": {k: v for k, v in mined.items() if k != "pairs"}, "n_pairs": len(mined["pairs"]),
            "rules": rules, "pairs": mined["pairs"], "n_train": N, "flags_N": st["N_o"]}


def classify(test: dict, alpha: float) -> str:
    n1, a = test["n_with"], test["a_with"]
    if n1 < 30 or a < 3 or test["rr"] is None:
        return "표본부족"
    if test["rr"] > 1 and test["lo"] > 1 and test["p"] is not None and test["p"] < alpha:
        return "재현"
    if test["rr"] > 1:
        return "방향 유지(비유의)"
    if test["hi"] is not None and test["hi"] < 1:
        return "반대로 나타남"
    return "소멸"


def within_place(test_rows: np.ndarray, rules: list[dict], thr: float, features: str, alpha: float) -> list:
    """규칙의 조합에 '장소:' 항목이 있으면, 같은 장소 안에서 조합 해당/비해당을 다시 비교한다.
    (장소 효과와 조합 효과를 분리해 보기 위한 보조 지표. 장소 항목이 없는 규칙은 None.)"""
    vocab = data.get()["inv"]
    X = _indicator(test_rows, features).tocsc()
    flags = data.outcome_flags(test_rows, thr)
    res = []
    for r in rules:
        ia, ib = r["a"], r["b"]
        pl = [i for i in (ia, ib) if vocab[i].startswith("장소:")]
        if not pl:
            res.append(None)
            continue
        other = ib if pl[0] == ia else ia
        in_pl = np.asarray(X[:, pl[0]].todense()).ravel() > 0
        has = np.asarray(X[:, other].todense()).ravel() > 0
        f = flags[r["outcome"]]
        g1, g0 = in_pl & has, in_pl & ~has
        n1, n0 = int(g1.sum()), int(g0.sum())
        a1, c0 = int((f & g1).sum()), int((f & g0).sum())
        s = rr_stats(a1, n1, c0, n0)
        t = {"place": vocab[pl[0]][3:], "n_place": int(in_pl.sum()), "n_with": n1, "a_with": a1,
             "rate_with": s["rate_with"], "rate_without": s["rate_without"], "n_without": n0,
             "rr": s["rr"], "lo": s["lo"], "hi": s["hi"], "p": s["p"]}
        t["status"] = classify(t, alpha)
        res.append(t)
    return res


def validate(test_year: int, place: str = "전체", outcomes: list[str] | None = None,
             min_support: float = 0.01, features: str = "full", n_buckets: int = 1024,
             first_year: int = 2021, *, sido: str | None = None) -> dict:
    """test_year 이전 자료로만 규칙·피해 기준금액을 정하고, test_year 화재에서 실제 피해율을 비교한다."""
    outcomes = outcomes or list(data.OUTCOMES)
    train = data.subset(range(first_year, test_year), place, sido)
    test = data.subset([test_year], place, sido)
    if len(train) < 200 or len(test) < 50:
        return {"error": "선택한 범위의 화재 건수가 너무 적습니다."}
    thr = data.prop_p95(train)
    ex = extract_rules(train, features, min_support, n_buckets, outcomes, thr)
    rules = ex["rules"]
    out = {"test_year": test_year, "place": place, "features": features, "min_support": min_support,
           "train_years": [first_year, test_year - 1], "n_train": len(train), "n_test": len(test),
           "prop_threshold_krw_thousand": thr, "criteria": CRITERIA, "mined": ex["mined"],
           "n_candidate_rules": len(rules), "rules": [], "summary": {}}
    if not rules:
        return out
    pairs = [{"a": r["a"], "b": r["b"]} for r in rules]
    tflags = data.outcome_flags(test, thr)
    st = pair_stats(test, pairs, features, tflags)
    N = st["n"]
    alpha = 0.05
    alpha_b = alpha / len(rules)  # 본페로니 보정: 규칙 수만큼 나눈 유의수준
    for i, r in enumerate(rules):
        k = r["outcome"]
        tot = int(st["total"][i])
        a = int(st["o"][k][i])
        No = st["N_o"][k]
        s = rr_stats(a, tot, No - a, N - tot)
        t = {"n_with": tot, "a_with": a, "rate_with": s["rate_with"], "rate_without": s["rate_without"],
             "rr": s["rr"], "lo": s["lo"], "hi": s["hi"], "p": s["p"]}
        t["status"] = classify(t, alpha)
        t["status_bonferroni"] = classify(t, alpha_b)
        r2 = dict(r)
        r2["test"] = t
        out["rules"].append(r2)
    for r2, w in zip(out["rules"], within_place(test, rules, thr, features, alpha)):
        r2["within"] = w
    cats: dict[str, dict[str, int]] = {}
    for r in out["rules"]:
        c = cats.setdefault(r["outcome"], {})
        c[r["test"]["status"]] = c.get(r["test"]["status"], 0) + 1
    out["summary"] = {"by_outcome": cats, "alpha": alpha, "alpha_bonferroni": alpha_b,
                      "n_rules": len(rules), "expected_false_at_alpha": round(len(rules) * alpha, 1),
                      "n_sig": sum(1 for r in out["rules"] if r["test"]["status"] == "재현"),
                      "n_sig_bonferroni": sum(1 for r in out["rules"] if r["test"]["status_bonferroni"] == "재현")}
    ev = [(r["train_rr"], r["test"]["rr"]) for r in out["rules"]
          if r["train_rr"] and r["test"]["rr"] and r["test"]["status"] != "표본부족"]
    if ev:
        out["summary"]["mean_train_rr"] = float(np.mean([e[0] for e in ev]))
        out["summary"]["mean_test_rr"] = float(np.mean([e[1] for e in ev]))
        out["summary"]["n_evaluable"] = len(ev)
    return out
