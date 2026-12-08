"""인명피해 결정 트리 개선 실험: 깊이를 늘리거나 품목을 더하면 나아지는가?

validate_rules.py와 같은 시간 분할(2020-2023 학습 → 2024-2025 시험)로,
트리 설정과 장바구니 품목을 바꿔 가며 인명피해 AUC와 상위 10% 적중률을 비교한다.
지도(data/casualty_tree.json)는 바꾸지 않는다. 결과는 data/tree_experiment.json에 저장한다.

추가로 시험해 보는 품목 묶음
- A 건물(지도 건물 속성과 맞출 수 있음): 연면적 구간, 지하층 유무
- B 환경(실시간 날씨·달력과 맞출 수 있음): 주말/평일, 풍속 구간, 기온 구간
- C 참고용(지도에서는 알 수 없음): 발화층, 건물 상태(공가 등)

'주거 안 AUC'는 시험 기간 주거 화재만 놓고 잰 AUC다. 지금 트리는 주거끼리 거의 구분하지 못해서
연중 지도가 '주거 vs 비주거'로만 갈리는데, 이 값이 오르면 주택끼리도 구분된다는 뜻이다.

표준 라이브러리만 사용한다.  실행: python scripts/tree_experiment.py
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mine_pcy_rules as miner  # noqa: E402
from decision_tree import fit_tree, leaf_paths, predict, tree_size  # noqa: E402
from validate_rules import TEST_YEARS, TRAIN_YEARS, roc_auc, top_share_hit_rate  # noqa: E402

OUT_PATH = miner.DATA_DIR / "tree_experiment.json"


def _f(row: dict, key: str) -> float | None:
    return miner.to_float(row.get(key, ""))


def extra_items(row: dict) -> dict[str, set[str]]:
    """원본 행에서 추가 품목을 묶음별로 만든다."""
    a: set[str] = set()
    gfa = _f(row, "BLDG_GFA")
    if gfa is not None and gfa > 0:
        a.add("연면적:" + ("100㎡미만" if gfa < 100 else "100-330㎡" if gfa < 330 else "330-1000㎡" if gfa < 1000 else "1000㎡이상"))
    ug = _f(row, "UDGD_NOFL")
    if ug is not None:
        a.add("지하층:있음" if ug > 0 else "지하층:없음")

    b: set[str] = set()
    dow = (row.get("DOW_NM") or "").strip()
    if dow:
        b.add("요일:주말" if dow in ("토", "일") else "요일:평일")
    wind = (row.get("HR_UNIT_WSPD_INFO") or "").strip()
    if wind and wind != "NONE":
        b.add("풍속:약함(0-4)" if wind.startswith("0~4") else "풍속:강함(5+)")
    temp = _f(row, "HR_UNIT_ARTMP")
    if temp is not None:
        b.add("기온:" + ("영하" if temp < 0 else "0-15도" if temp < 15 else "15-25도" if temp < 25 else "25도이상"))

    c: set[str] = set()
    flr = _f(row, "IGTN_FLR_NM")
    if flr is not None:
        c.add("발화층:" + ("지하" if flr < 0 else "1층" if flr <= 1 else "2층이상"))
    st = (row.get("BLDG_STTS_NM") or "").strip()
    if st:
        c.add("건물상태:사용중" if st == "사용중" else "건물상태:사용중아님")
    return {"A": a, "B": b, "C": c}


def load(nfds_path: Path) -> list[dict]:
    """load_records()와 같은 거르기 규칙으로 건축물 화재를 읽고 추가 품목을 붙인다."""
    out = []
    for row in miner.iter_nfds_rows(nfds_path):
        year = miner.fire_year(row)
        if year not in TRAIN_YEARS and year not in TEST_YEARS:
            continue
        place_l = miner.col(row, "FCLT_PLC_LCLSF_NM", "장소대분류")
        place_m = miner.col(row, "FCLT_PLC_MCLSF_NM", "장소중분류")
        if place_l in {"자동차,철도차량", "임야", ""} or place_m == "야외":
            continue
        basket = miner.build_pre_fire_basket(row)
        if len(basket) < 2:
            continue
        cas = miner.to_float(miner.col(row, "HNL_DAM_CNT", "인명피해(명)소계")) or 0.0
        out.append({"year": year, "basket": basket, "extra": extra_items(row), "cas": cas > 0})
    return out


def run(train, test, groups: str, depth: int, min_leaf: int) -> dict:
    def bask(r):
        b = set(r["basket"])
        for g in groups:
            b |= r["extra"][g]
        return b

    tr_b = [bask(r) for r in train]
    te_b = [bask(r) for r in test]
    vocab = sorted({i for b in tr_b for i in b})
    index = {item: k for k, item in enumerate(vocab)}
    feature_bits = [0] * len(vocab)
    label_bits = 0
    for i, (b, r) in enumerate(zip(tr_b, train)):
        bit = 1 << i
        for item in b:
            feature_bits[index[item]] |= bit
        if r["cas"]:
            label_bits |= bit
    t0 = time.perf_counter()
    tree = fit_tree(feature_bits, label_bits, (1 << len(train)) - 1, max_depth=depth, min_leaf=min_leaf)
    secs = time.perf_counter() - t0

    y = [r["cas"] for r in test]
    base = sum(y) / len(y)
    scores = [predict(tree, b, vocab) for b in te_b]
    res_idx = [i for i, b in enumerate(te_b) if "장소대:주거" in b]
    res_scores = [scores[i] for i in res_idx]
    hit10 = top_share_hit_rate(scores, y, 0.10)

    used = set()

    def walk(node):
        if node.feature is not None:
            used.add(vocab[node.feature])
            walk(node.yes)
            walk(node.no)

    walk(tree)
    new_used = sorted(u for u in used if not any(u in r for r in (train[0]["basket"],)) and u.split(":")[0] in
                      {"연면적", "지하층", "요일", "풍속", "기온", "발화층", "건물상태"})
    return {
        "groups": groups or "-",
        "depth": depth,
        "min_leaf": min_leaf,
        "auc": round(roc_auc(scores, y), 4),
        "top10_hit_rate": round(hit10, 4),
        "top10_lift": round(hit10 / base, 2),
        "residential_auc": round(roc_auc(res_scores, [y[i] for i in res_idx]), 4),
        "residential_distinct_scores": len(set(res_scores)),
        "n_leaves": (tree_size(tree) + 1) // 2,
        "new_items_used": new_used,
        "fit_sec": round(secs, 1),
    }


CONFIGS = [
    ("", 4, 300),   # 지금 지도 트리와 같은 설정
    ("", 5, 300),
    ("", 6, 300),
    ("", 6, 150),
    ("", 8, 150),
    ("A", 6, 300),
    ("AB", 6, 300),
    ("AB", 8, 150),
    ("ABC", 6, 300),  # 참고: 지도에서 쓸 수 없는 품목까지
]


def main() -> None:
    path = miner.resolve_nfds_path()
    print(f"[1/2] 데이터 로딩: {path}")
    rows = load(path)
    train = [r for r in rows if r["year"] in TRAIN_YEARS]
    test = [r for r in rows if r["year"] in TEST_YEARS]
    print(f"      학습 {len(train):,}건 / 시험 {len(test):,}건, 시험 인명피해 비율 {sum(r['cas'] for r in test) / len(test):.2%}")

    print("[2/2] 설정별 학습·평가")
    print(f"      {'품목':<5}{'깊이':>4}{'잎최소':>6}{'AUC':>8}{'상위10%':>9}{'주거AUC':>9}{'주거점수종류':>8}{'잎':>5}")
    results = []
    for groups, depth, min_leaf in CONFIGS:
        r = run(train, test, groups, depth, min_leaf)
        results.append(r)
        print(
            f"      {r['groups']:<5}{depth:>4}{min_leaf:>6}{r['auc']:>8.3f}{r['top10_hit_rate']:>9.1%}"
            f"{r['residential_auc']:>9.3f}{r['residential_distinct_scores']:>8}{r['n_leaves']:>5}  {', '.join(r['new_items_used'])}"
        )

    OUT_PATH.write_text(
        json.dumps(
            {
                "target": "인명피해 1명 이상 화재",
                "train_years": list(TRAIN_YEARS),
                "test_years": list(TEST_YEARS),
                "n_train": len(train),
                "n_test": len(test),
                "groups": {
                    "A": "연면적 구간, 지하층 유무 (지도 건물 속성과 맞출 수 있음)",
                    "B": "주말/평일, 풍속 구간, 기온 구간 (실시간 날씨·달력)",
                    "C": "발화층, 건물 상태 (참고용, 지도에서 알 수 없음)",
                },
                "results": results,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"      저장: {OUT_PATH}")


if __name__ == "__main__":
    main()
