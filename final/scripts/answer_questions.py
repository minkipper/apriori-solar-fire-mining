"""보고서의 네 가지 질문에 답하는 숫자를 다시 만든다.

    python scripts/answer_questions.py            (약 2분, 표준 라이브러리만 사용)

1. 버린 것      장바구니로 바꾸면서 화재 기록에서 무엇이 사라지는가
2. 다른 방법    비슷한 화재를 직접 찾아 투표하면 조건 두 개 규칙보다 나은가
3. 커진 자료    자료와 조건 가짓수가 커지면 A-Priori와 PCY는 어떻게 달라지는가
4. 바꿔 본 값   비슷한 화재 찾기(LSH)의 밴드 수를 바꾸면 무엇이 달라지는가

학습은 2020-2023년, 채점은 2024-2025년이다. 값을 고를 때는 2020-2022년과 2023년만 쓴다.
"""

from __future__ import annotations

import json
import random
import statistics
import sys
import time
from collections import Counter, defaultdict
from multiprocessing import Pool
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

import fire_pipeline  # noqa: E402
from scripts.mine_pcy_bonferroni_rules import DATA_DIR, load_building_records, p95_threshold  # noqa: E402
from scripts.mine_pcy_rules import iter_nfds_rows, resolve_nfds_path  # noqa: E402
from scripts.validate_scores import summarize  # noqa: E402

OUT = DATA_DIR / "questions_report.json"
VOTERS = (50, 100, 300, 1000)


# ───────── 2. 비슷한 화재에 투표시키기 ─────────
_TRAIN: list[tuple[int, int, int, int]] = []


def _init(patterns: list[tuple[int, int, int, int]]) -> None:
    _TRAIN[:] = patterns


def _vote(bits: int) -> dict[int, tuple[float, float]]:
    """자카드 유사도가 높은 화재부터 k건을 모아, 그중 피해가 난 비율을 돌려준다. 유사도가 같으면 함께 넣는다."""
    size = bits.bit_count()
    levels: dict[float, list[int]] = defaultdict(lambda: [0, 0, 0])
    for other, n, prop, cas in _TRAIN:
        inter = (bits & other).bit_count()
        level = levels[inter / (size + other.bit_count() - inter)]
        level[0] += n
        level[1] += prop
        level[2] += cas
    out: dict[int, tuple[float, float]] = {}
    n = prop = cas = 0
    for sim in sorted(levels, reverse=True):
        a, b, c = levels[sim]
        n, prop, cas = n + a, prop + b, cas + c
        for k in VOTERS:
            if k not in out and n >= k:
                out[k] = (prop / n, cas / n)
        if len(out) == len(VOTERS):
            break
    return out


def similar_fire_vote(train, test, p95) -> dict[int, dict]:
    vocab = {item: i for i, item in enumerate(sorted({x for r in train + test for x in r["basket"]}))}
    encode = lambda basket: sum(1 << vocab[x] for x in basket)  # noqa: E731
    counts: dict[int, list[int]] = defaultdict(lambda: [0, 0, 0])
    for r in train:
        c = counts[encode(r["basket"])]
        c[0] += 1
        c[1] += r["prop"] >= p95
        c[2] += r["cas"] > 0
    patterns = [(b, *c) for b, c in counts.items()]
    queries = [encode(r["basket"]) for r in test]
    distinct = sorted(set(queries))
    with Pool(initializer=_init, initargs=(patterns,)) as pool:
        votes = dict(zip(distinct, pool.map(_vote, distinct, chunksize=64)))
    y_prop, y_cas = [r["prop"] >= p95 for r in test], [r["cas"] > 0 for r in test]
    return {
        k: {
            "property": summarize([votes[q][k][0] for q in queries], y_prop),
            "casualty": summarize([votes[q][k][1] for q in queries], y_cas),
        }
        for k in VOTERS
    }


# ───────── 3. 자료와 조건 가짓수를 키우기 ─────────
WIDE_COLUMNS = (
    "SGG_NM", "FRSTN_NM", "CNTR_NM", "DOW_NM", "BLDG_SRTFRM_NM", "BLDG_STRCTR_NM", "BLDG_SRTRF_NM", "BLDG_STTS_NM",
    "SPFPTG_NM", "IGTN_HTSRC_SCLSF_NM", "IGTN_DMNT_SCLSF_NM", "FRST_IGOBJ_SCLSF_NM", "IGTN_ISTR_SCLSF_NM",
    "CMBS_EXPOBJ_SCLSF_NM", "FCLT_PLC_SCLSF_NM", "IGTN_FLR_NM", "WNDRCT_BRNG",
)


def wide_baskets(path) -> list[tuple[int, ...]]:
    """건축물 화재의 글자 열을 묶지 않고 값 그대로 조건으로 쓴다. 가짓수를 늘려 보는 용도라 점수에는 쓰지 않는다."""
    ids: dict[str, int] = {}
    out = []
    for row in iter_nfds_rows(path):
        if (row.get("FIRE_TYPE_NM") or "").strip() != "건축,구조물":
            continue
        items = {f"{c}:{(row.get(c) or '').strip()}" for c in WIDE_COLUMNS if (row.get(c) or "").strip()}
        out.append(tuple(sorted(ids.setdefault(x, len(ids)) for x in items)))
    return out


def compare_miners(baskets, min_count, n_buckets) -> dict:
    a_freq, a = fire_pipeline.apriori(baskets, min_count, max_k=2)
    p_freq, p = fire_pipeline.pcy(baskets, min_count, max_k=2, n_buckets=n_buckets)
    if a_freq != p_freq:
        raise RuntimeError("A-Priori와 PCY의 결과가 다르다")
    # 교재 6.3절의 셈법: A-Priori는 삼각 행렬로 쌍마다 4바이트, PCY는 살아남은 쌍마다 12바이트
    return {
        "fires": len(baskets), "min_count": min_count, "items": a["c1_items"], "frequent_items": a["l1_frequent_items"],
        "apriori_pairs": a["c2_candidates"], "pcy_pairs": p["c2_candidates"], "frequent_pairs": a["l2_frequent_pairs"],
        "apriori_sec": a["seconds"], "pcy_sec": p["seconds"],
        "apriori_kb": round(a["c2_candidates"] * 4 / 1024), "pcy_kb": round((p["c2_candidates"] * 12 + n_buckets / 8) / 1024),
    }


# ───────── 4. LSH 밴드 수 ─────────
def lsh_sweep(n_queries: int = 200, top: int = 10) -> list[dict]:
    from scripts.similar_fire_lsh import NUM_HASHES, SimilarFireLSHIndex

    index = SimilarFireLSHIndex()
    sets, sigs = index.pattern_sets, index.pattern_sigs
    queries = random.Random(42).sample(range(len(sets)), n_queries)

    def jaccard(a, b):
        inter = len(a & b)
        return inter / (len(a) + len(b) - inter)

    t = time.perf_counter()
    # 전부 비교해서 얻은 정답: 비슷한 순서로 10개(동점이면 번호가 앞선 것)
    exact = {q: sorted((-jaccard(sets[q], s), i) for i, s in enumerate(sets) if i != q)[:top] for q in queries}
    exact_ms = (time.perf_counter() - t) / n_queries * 1000
    out = []
    for rows in (2, 4, 5, 8):
        bands = NUM_HASHES // rows
        buckets = [defaultdict(list) for _ in range(bands)]
        for i, sig in enumerate(sigs):
            for b in range(bands):
                buckets[b][sig[b * rows : (b + 1) * rows]].append(i)
        found, strict, cands = [], [], []
        t = time.perf_counter()
        for q in queries:
            c = {i for b in range(bands) for i in buckets[b].get(sigs[q][b * rows : (b + 1) * rows], ())} - {q}
            cands.append(len(c))
            # 10번째로 비슷한 화재만큼 비슷한 것을 몇 개나 찾았나 (동점이 많아 순위 대신 유사도로 센다)
            found.append(min(top, sum(1 for i in c if jaccard(sets[q], sets[i]) >= -exact[q][-1][0] - 1e-12)) / top)
            strict.append(sum(1 for _, i in exact[q] if i in c) / top)  # 동점이어도 정답 10개로 정한 것만 센다
        out.append({
            "bands": bands, "rows": rows, "recall_at_10": round(statistics.mean(found), 4),
            "recall_at_10_no_ties": round(statistics.mean(strict), 4),
            "compared_share": round(statistics.mean(cands) / len(sets), 4),
            "ms_per_query": round((time.perf_counter() - t) / n_queries * 1000, 2), "exact_ms_per_query": round(exact_ms, 1),
        })
    return out


def main() -> None:
    path = resolve_nfds_path()
    all_props, records = load_building_records(path)
    years = lambda *ys: [r for r in records if r["year"] in ys]  # noqa: E731
    p95_of = lambda *ys: p95_threshold([p for y, p in all_props if y in ys])  # noqa: E731
    report: dict = {}

    baskets = Counter(frozenset(r["basket"]) for r in records)
    report["discard"] = {
        "fires": len(records), "distinct_baskets": len(baskets), "items": len({x for b in baskets for x in b}),
        "mean_items": round(statistics.mean(len(r["basket"]) for r in records), 1),
        "most_common_basket": [sorted(baskets.most_common(1)[0][0]), baskets.most_common(1)[0][1]],
    }
    print("[1] 버린 것", report["discard"])

    tune = similar_fire_vote(years(2020, 2021, 2022), years(2023), p95_of(2020, 2021, 2022))
    test = similar_fire_vote(years(2020, 2021, 2022, 2023), years(2024, 2025), p95_of(2020, 2021, 2022, 2023))
    report["similar_vote"] = {"tune_2023": tune, "test_2024_2025": test}
    for k in VOTERS:
        print(f"[2] 비슷한 화재 {k}건 투표: 2023년", tune[k]["property"], "| 2024-25년 재산", test[k]["property"], "인명", test[k]["casualty"])

    vocab = {item: i for i, item in enumerate(sorted({x for r in records for x in r["basket"]}))}
    enc = [tuple(sorted(vocab[x] for x in r["basket"])) for r in records]
    rows = []
    for name, data in (("절반", enc[: len(enc) // 2]), ("지금", enc), ("2배", enc * 2), ("4배", enc * 4)):
        rows.append({"name": name, **compare_miners(data, int(len(data) * 0.01), 32_771)})
        print("[3] 건수만 키우기", rows[-1])
    wide = wide_baskets(path)
    for share in (0.01, 0.001, 0.0002):
        rows.append({"name": f"조건을 자세히, 최소 {share:.2%}", **compare_miners(wide, max(2, int(len(wide) * share)), 1_000_003)})
        print("[3] 조건 가짓수 키우기", rows[-1])
    report["scale"] = rows

    report["lsh"] = lsh_sweep()
    for r in report["lsh"]:
        print("[4] LSH", r)

    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("저장:", OUT)


if __name__ == "__main__":
    main()
