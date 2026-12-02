"""Run every method experiment and write report.md + figs/.

Usage:  .venv/bin/python run_all.py            # all nine (E1-E5, C1-C4)
        .venv/bin/python run_all.py E2 C2      # only some (dependencies run automatically)
Deterministic: seed 42 for MinHash / k-means / permutation test, fixed hash for PCY.
"""
import os
import sys
import time
import warnings

import experiments as ex
import lab

# shortcut: macOS Accelerate BLAS emits false matmul FP warnings on numpy 2.0 (results verified equal to int math); drop when numpy is upgraded
warnings.filterwarnings("ignore", message=".*encountered in matmul")


def main(ids):
    ids = ids or list(ex.ALL)
    todo = []
    for i in ids:
        for dep in ex.NEEDS.get(i, []) + [i]:
            if dep not in todo:
                todo.append(dep)
    D = ex.setup()
    print(f"[setup] train={len(D['B']):,} test={len(D['Bt']):,} items={len(D['vocab'])} "
          f"rules={len(D['rules'])} ({sum(r['sig'] for r in D['rules'])} significant) {D['load_s']:.1f}s", flush=True)
    results = []
    for i in todo:
        t = time.perf_counter()
        r = ex.ALL[i](D)
        r["seconds"] = time.perf_counter() - t
        print(f"[{i}] {r['headline']}  ({r['seconds']:.1f}s)", flush=True)
        results.append(r)
    write_report(D, results, " ".join(ids) if ids != list(ex.ALL) else "")


def write_report(D, results, subset):
    cmd = ".venv/bin/python run_all.py" + (f" {subset}" if subset else "")
    L = ["# 방법 비교 실험 보고서 (교재 3–7장)", "",
         "> 이 파일은 `run_all.py`가 자동 생성합니다. 손으로 고치지 말고 코드를 고친 뒤 다시 실행하세요.", "",
         "## 공통 설정", "",
         f"- **학습**: 2021–2023년 화재 {len(D['B']):,}건 (`data/소방청_화재현황_20231231.csv.gz`, 파일명과 달리 3년치)",
         f"- **검증**: 2024년 화재 {len(D['Bt']):,}건 (`소방청_연간화재통계_20241231.csv`) — 어떤 방법도 2024년으로 학습하지 않음",
         f"- **장바구니**: 화재 1건 = 조건 {len(D['vocab']) - 1}종(시간대·계절·시도·유형·열원·요인·착화물·장소) 중 해당 항목",
         f"- **큰 피해**: 인명피해 1명 이상 또는 재산피해 상위 5% (학습 {D['cut_tr']:,}천원 / 검증 {D['cut_te']:,}천원 이상). "
         f"학습 기준 비율 {D['p']:.1%}",
         f"- **공통 규칙**: PCY 지지도 0.5%, 최대 3조건, 본페로니 보정 → 규칙 {len(D['rules']):,}개 중 유의 {sum(r['sig'] for r in D['rules'])}개",
         "- **평가 지표**: AUC = 무작위로 고른 '큰 피해 화재'가 '일반 화재'보다 높은 점수를 받을 확률 (0.5 = 찍기, 1.0 = 완벽)",
         f"- **재현**: `cd methods_lab && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && {cmd}`", "",
         "## 한눈에 보기", "",
         "| 실험 | 교재 | 질문 | 핵심 수치 | 판정 |", "|---|---|---|---|---|"]
    for r in results:
        short = r["short"]
        L.append(f"| [{r['id']}](#{r['id'].lower()}) {r['title']} | {r['chapter']} | {r['question']} | {r['headline']} | {short} |")
    for r in results:
        L += ["", f"## {r['id']}", "", f"### {r['title']} ({r['chapter']})", "",
              f"**질문** — {r['question']}", "", f"**방법** — {r['method']}", "",
              f"**기준선** — {r['baseline']}", "", "**결과**", "", r["result"], ""]
        L += [f"![{r['id']}]({f})" for f in r["figs"]]
        L += ["", f"**판정** — {r['verdict']}", "", f"**버린 것** — {r['discard']}", "",
              f"**재현** — `.venv/bin/python run_all.py {r['id']}` (실행 {r['seconds']:.1f}초)"]
    with open(os.path.join(lab.HERE, "report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    print("-> report.md")


if __name__ == "__main__":
    main(sys.argv[1:])
