"""A-Priori와 PCY가 조건 쌍(k=2)을 찾는 시간을 같은 자료로 비교한다.

    python scripts/bench_pairs.py

건축물 화재 전체를 5번씩 번갈아 돌려 중간값을 출력한다. tracemalloc은 시간을 크게 늘리므로 쓰지 않는다.
"""

from __future__ import annotations

import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fire_pipeline
from scripts.mine_pcy_bonferroni_rules import load_building_records
from scripts.mine_pcy_rules import resolve_nfds_path

REPEATS = 5


def main() -> None:
    _, records = load_building_records(resolve_nfds_path())
    vocab = {item: i for i, item in enumerate(sorted({x for r in records for x in r["basket"]}))}
    baskets = [tuple(sorted(vocab[x] for x in r["basket"])) for r in records]
    min_count = int(len(baskets) * 0.01)

    seconds: dict[str, list[float]] = {"A-Priori": [], "PCY": []}
    pairs = {}
    for _ in range(REPEATS):
        for name, mine in (("A-Priori", fire_pipeline.apriori), ("PCY", fire_pipeline.pcy)):
            frequent, stats = mine(baskets, min_count, max_k=2)
            seconds[name].append(stats["seconds"])
            pairs[name] = {k: v for k, v in frequent.items() if len(k) == 2}

    print(f"건축물 화재 {len(baskets):,}건, 조건 {len(vocab)}가지, 최소 {min_count:,}건")
    for name, values in seconds.items():
        print(f"{name}: 중간값 {statistics.median(values):.2f}초 {values}, 자주 나온 쌍 {len(pairs[name])}개")
    print("결과 일치:", pairs["A-Priori"] == pairs["PCY"])


if __name__ == "__main__":
    main()
