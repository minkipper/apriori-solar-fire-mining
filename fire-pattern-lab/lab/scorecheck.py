"""점수 검증: 2021~2024년 자료로만 만든 점수가 2025년 실제 피해율을 단계적으로 가르는지 확인한다.

- 점수는 건물 리포트의 '근거 점수'와 같은 식(60 × min(1, ln RR / ln 8))이되, 규칙 선택에 훈련 RR만 쓴다
  (검증 연도 결과로 규칙을 고르면 자기 채점이 되기 때문).
- 입력 항목은 리포트에서 사용자가 알 수 있는 조건(장소·구조·시간대·계절·층·바람·습도)만 쓴다.
- 물리·공간 점수(노후도·밀집도 등)는 화재 기록에 없어 이 검증 대상이 아니다.
"""
from __future__ import annotations

import math
from functools import lru_cache

import numpy as np

from . import data, mining
from .report import KNOWN_GROUPS, NEG_OUTCOMES

BINS = [("0점(맞는 규칙 없음)", 0, 0), ("0~20점", 1e-9, 20), ("20~40점", 20, 40), ("40점 이상", 40, 61)]


@lru_cache(maxsize=4)
def check(test_year: int = 2025, place: str = "전체") -> dict:
    train = data.subset(range(2021, test_year), place)
    test = data.subset([test_year], place)
    if len(train) < 200 or len(test) < 50:
        return {"error": "범위의 화재 건수가 너무 적습니다."}
    thr = data.prop_p95(train)
    ex = mining.extract_rules(train, "full", 0.01, 1024, list(NEG_OUTCOMES), thr)
    inv, group = data.get()["inv"], data.get()["group_of"]
    V = len(inv)
    known = np.array([group[i] in KNOWN_GROUPS for i in range(V)])
    X = mining._indicator(test, "full").tocsc()
    X = X.multiply(known.astype(np.float32)).tocsc()
    score = np.zeros(len(test))
    for r in ex["rules"]:
        if not (known[r["a"]] and known[r["b"]]) or not r["train_rr"] or r["train_rr"] <= 1:
            continue
        pts = 60 * min(1.0, math.log(r["train_rr"]) / math.log(8))
        both = (X[:, r["a"]].multiply(X[:, r["b"]])).toarray().ravel() > 0
        score = np.where(both, np.maximum(score, pts), score)
    flags = data.outcome_flags(test, thr)
    rows = []
    for name, lo, hi in BINS:
        m = (score == 0) if hi == 0 else (score > lo) & (score <= hi) if lo else (score > 0) & (score <= hi)
        if name.startswith("40"):
            m = score > 40
        n = int(m.sum())
        row = {"bin": name, "n": n}
        for k in ("casualty", "heavy_prop", "large_burn", "long_supp"):
            a = int(flags[k][m].sum()) if n else 0
            lo_, hi_ = mining._wilson(a, n)
            row[k] = {"k": a, "rate": a / n if n else None, "lo": lo_, "hi": hi_}
        rows.append(row)
    from scipy.stats import spearmanr
    corr = {}
    for k in ("casualty", "heavy_prop", "large_burn"):
        rho, p = spearmanr(score, flags[k].astype(float))
        corr[k] = {"rho": float(rho), "p": float(p)}
    mono = {k: all((rows[i][k]["rate"] or 0) <= (rows[i + 1][k]["rate"] or 0)
                   for i in range(len(rows) - 1) if rows[i]["n"] >= 30 and rows[i + 1]["n"] >= 30)
            for k in ("casualty", "heavy_prop", "large_burn")}
    return {"test_year": test_year, "place": place, "n_train": len(train), "n_test": len(test),
            "n_rules": len(ex["rules"]), "rows": rows, "spearman": corr, "monotone": mono,
            "note": "훈련 RR만으로 규칙을 고른 점수. 단조 증가이고 Spearman이 양수여야 점수가 피해를 가른다고 말할 수 있다."}
