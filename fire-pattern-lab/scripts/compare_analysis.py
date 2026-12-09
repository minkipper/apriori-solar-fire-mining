"""주제별 비교 분석을 새로 계산해 out/compare_*.json 에 저장한다.

실행(저장소 루트에서):  python scripts/compare_analysis.py
비교 항목
  A. Apriori vs PCY      : 후보쌍 수·결과 동일 여부 (reproduce.py 의 표 1과 같은 값, 지지도별)
  B. 훈련해 vs 검증해    : 규칙 재현율, 장소별(전체/공동주택/공장시설/음식점)
  C. 점검 우선순위 점수   : 점수 구간별 실제 피해율(검증 연도)
  D. 화재 종류 3가지      : 건축·구조물 / 임야 / 자연적 요인 의 지역 순위 일치도(스피어만)
  E. 원자료 vs 보정 비율  : 건수가 적은 시군구에서 사상자 비율이 얼마나 흔들리는가(K=30 수축)
난수는 쓰지 않으므로 같은 자료면 같은 값이 나온다.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import numpy as np  # noqa: E402

from lab import data, mining, scorecheck, server  # noqa: E402

OUT = ROOT / "out"
OUT.mkdir(exist_ok=True)


def spearman(x, y):
    rx = np.argsort(np.argsort(x)); ry = np.argsort(np.argsort(y))
    return float(np.corrcoef(rx, ry)[0, 1])


def A_pcy():
    rows = data.subset(None, "전체")
    res = []
    for sup in (0.03, 0.01, 0.005):
        r = mining.mine_pairs(rows, "full", sup, 1024)
        res.append({"min_support": sup, "apriori_c2": r["apriori"]["c2"], "pcy_c2": r["pcy"]["c2"],
                    "reduction": r["c2_reduction"], "same_result": r["identical_l2"]})
    return res


def B_year_split(year=2025):
    res = {}
    for place in ["전체", "공동주택", "공장시설", "음식점"]:
        s = mining.validate(year, place)["summary"]
        res[place] = {"rules": s["n_rules"], "replicated": s["n_sig"], "after_bonferroni": s["n_sig_bonferroni"],
                      "expected_by_chance": s["expected_false_at_alpha"],
                      "replicated_share": round(s["n_sig"] / s["n_rules"], 3)}
    return res


def C_score(year=2025):
    sc = scorecheck.check(year, "전체")
    return {"bins": [{"bin": r["bin"], "n": r["n"], **{k: round(r[k]["rate"], 4) for k in ("casualty", "heavy_prop", "large_burn")}}
                     for r in sc["rows"]],
            "spearman": {k: round(v["rho"], 3) for k, v in sc["spearman"].items()}, "monotone": sc["monotone"]}


def _rates(kind):
    st = server.sgg_stats(kind)["rows"]
    return {k: v for k, v in st.items() if v["pop"] > 0}


def D_kinds():
    R = {k: _rates(k) for k in ("building", "wild", "natural")}
    out = {"n_regions": {k: len(v) for k, v in R.items()}, "spearman_rate_per_100k": {}, "top5": {}}
    names = ["building", "wild", "natural"]
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            common = sorted(set(R[a]) & set(R[b]))
            xa = [R[a][c]["n"] / R[a][c]["pop"] for c in common]
            xb = [R[b][c]["n"] / R[b][c]["pop"] for c in common]
            out["spearman_rate_per_100k"][f"{a}~{b}"] = {"n": len(common), "rho": round(spearman(xa, xb), 3)}
    for k, v in R.items():
        top = sorted(v, key=lambda c: -v[c]["n"] / v[c]["pop"])[:5]
        out["top5"][k] = [{"region": c, "per_100k": round(v[c]["n"] / v[c]["pop"] * 1e5, 1), "n": v[c]["n"]} for c in top]
    return out


def E_shrink(K=30):
    st = _rates("building")
    tot_n = sum(v["n"] for v in st.values()); tot_c = sum(v["cas"] for v in st.values())
    p0 = tot_c / tot_n
    rows = []
    for c, v in st.items():
        raw = v["cas"] / v["n"]
        sh = (v["cas"] + K * p0) / (v["n"] + K)
        rows.append((c, v["n"], raw, sh))
    small = [r for r in rows if r[1] < 200]; large = [r for r in rows if r[1] >= 500]
    sd = lambda xs: float(np.std(xs))
    return {"national_casualty_rate": round(p0, 4), "K": K, "n_regions": len(rows),
            "raw_sd_small_n(<200)": round(sd([r[2] for r in small]), 4), "shrunk_sd_small_n": round(sd([r[3] for r in small]), 4),
            "raw_sd_large_n(>=500)": round(sd([r[2] for r in large]), 4), "shrunk_sd_large_n": round(sd([r[3] for r in large]), 4),
            "n_small": len(small), "n_large": len(large),
            "rank_corr_raw_vs_shrunk": round(spearman([r[2] for r in rows], [r[3] for r in rows]), 3)}


if __name__ == "__main__":
    result = {"A_apriori_vs_pcy": A_pcy(), "B_train_vs_test": B_year_split(), "C_score_bins": C_score(),
              "D_kinds": D_kinds(), "E_raw_vs_shrunk": E_shrink()}
    (OUT / "compare_all.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), "utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=1))
