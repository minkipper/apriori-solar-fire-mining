"""보고서·발표의 숫자를 새로 계산해 out/ 에 저장한다.

실행(저장소 루트에서):  python scripts/reproduce.py [--year 2025]
- 분석 절차에 난수가 없어 같은 자료로는 항상 같은 값이 나온다(SEED는 기록용으로 고정).
- 각 산출물 아래 '그림/표' 대응은 README의 '재현 방법' 표를 보라.
"""
import argparse
import csv
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import numpy as np  # noqa: E402

from lab import analyses, mining  # noqa: E402

SEED = 42
random.seed(SEED)
np.random.seed(SEED)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, default=2025, help="검증 연도(그 이전 해로 규칙 탐색)")
    a = ap.parse_args()
    out = ROOT / "out"
    out.mkdir(exist_ok=True)

    # 표 1: Apriori vs PCY (전체 자료, 지지도 1%, 버킷 1024)
    from lab import data
    rows = data.subset(None, "전체")
    cmp_rows = []
    for sup in (0.03, 0.01, 0.005):
        r = mining.mine_pairs(rows, "full", sup, 1024)
        cmp_rows.append({"min_support": sup, "apriori_c2": r["apriori"]["c2"], "pcy_c2": r["pcy"]["c2"],
                         "c2_reduction": r["c2_reduction"], "l2": r["pcy"]["l2"], "identical_l2": r["identical_l2"]})
    (out / "table1_apriori_vs_pcy.json").write_text(json.dumps(cmp_rows, ensure_ascii=False, indent=1), "utf-8")

    # 표 2~3 / 그림: 연도 분리 검증, 전체 장소와 장소별
    for place in ["전체", "공동주택", "공장시설", "음식점"]:
        v = mining.validate(a.year, place)
        if "error" in v:
            print(place, v["error"]); continue
        head, body = analyses.to_csv_rows(dict(v, kind="validate"))
        with open(out / f"validate_{a.year}_{place}.csv", "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f); w.writerow(head); w.writerows(body)
        s = v["summary"]
        print(place, "규칙", s["n_rules"], "재현", s["n_sig"], "본페로니 후", s["n_sig_bonferroni"],
              "우연 기대", s["expected_false_at_alpha"], "| PCY 후보 감소", v["mined"]["c2_reduction"])
    from lab import scorecheck
    sc = scorecheck.check(a.year, "전체")
    (out / f"scorecheck_{a.year}.json").write_text(json.dumps(sc, ensure_ascii=False, indent=1), "utf-8")
    print("점수 검증 Spearman:", {k: round(v["rho"], 3) for k, v in sc["spearman"].items()}, "단조:", sc["monotone"])
    print("완료: out/ 폴더 확인")


if __name__ == "__main__":
    main()
