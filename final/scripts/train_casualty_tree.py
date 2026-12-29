"""지도에서 쓰는 인명피해 결정 트리(data/casualty_tree.json)를 만든다.

왜 따로 만드나
- 시간 분할 검증(validate_scores.py)에서 재산피해 중심 점수는 인명피해를 거의 못 맞혔다(AUC 0.543).
- 같은 장바구니에 연면적을 더해 학습한 결정 트리는 0.626으로 가장 나았다.

검증과 같은 설정(깊이 6, 잎 최소 300건)으로, 지도에는 2020-2025년 건축물 화재 전체를 학습해 쓴다.
정답은 '사상자 1명 이상'인 화재다.

사용법: final 폴더에서
  python scripts/train_casualty_tree.py          다시 만들어 저장된 파일과 같은지 비교한다
  python scripts/train_casualty_tree.py --write  파일을 새로 쓴다
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from scripts.decision_tree import (  # noqa: E402
    CASUALTY_MAX_DEPTH,
    DEFAULT_MIN_LEAF,
    casualty_basket,
    encode,
    fit_tree,
    leaf_paths,
    to_dict,
    tree_size,
)
from scripts.mine_pcy_bonferroni_rules import load_building_records, resolve_nfds_path  # noqa: E402

TREE_OUT = ROOT_DIR / "data" / "casualty_tree.json"
VALIDATION_IN = ROOT_DIR / "data" / "validation_report.json"

# 지도의 '연중' 보기: 계절 4 × 시간대 3 = 12칸에서 트리를 각각 내려가고,
# 그 건물 용도(장소대)의 화재가 실제로 그 칸에 난 비율로 가중 평균한다.
SEASONS = ["계절:봄", "계절:여름", "계절:가을", "계절:겨울"]
TIMES = ["시간대:주간(06-18)", "시간대:야간(18-24)", "시간대:심야(00-06)"]
MIN_PLACE_FIRES = 1000  # 이보다 화재가 적은 장소대는 전체 분포를 쓴다


def slot_weights(records: list[dict]) -> dict:
    """장소대별로 (계절 × 시간대) 12칸에 화재가 난 비율을 구한다. 각 표의 합은 1."""
    s_idx = {s: i for i, s in enumerate(SEASONS)}
    t_idx = {t: j for j, t in enumerate(TIMES)}
    counts: dict[str, list[list[int]]] = {}
    overall = [[0] * len(TIMES) for _ in SEASONS]
    for r in records:
        b = r["basket"]
        si = next((s_idx[x] for x in b if x in s_idx), None)
        tj = next((t_idx[x] for x in b if x in t_idx), None)
        if si is None or tj is None:
            continue
        overall[si][tj] += 1
        place = next((x for x in b if x.startswith("장소대:")), None)
        if place:
            counts.setdefault(place, [[0] * len(TIMES) for _ in SEASONS])[si][tj] += 1

    def norm(grid: list[list[int]]) -> list[list[float]]:
        tot = sum(map(sum, grid))
        return [[round(c / tot, 4) for c in row] for row in grid]

    by_place = {
        place: {"n": sum(map(sum, grid)), "weights": norm(grid)}
        for place, grid in sorted(counts.items())
        if sum(map(sum, grid)) >= MIN_PLACE_FIRES
    }
    return {
        "seasons": SEASONS,
        "times": TIMES,
        "overall": {"n": sum(map(sum, overall)), "weights": norm(overall)},
        "by_place": by_place,
        "note": f"행 = 계절, 열 = 시간대. 화재 {MIN_PLACE_FIRES:,}건 미만 장소대는 overall 사용",
    }


def main() -> int:
    nfds_path = resolve_nfds_path()
    print(f"[1/3] 소방청 데이터 로딩: {nfds_path.name}")
    _, records = load_building_records(nfds_path)
    years = sorted({r["year"] for r in records if r["year"]})
    baskets = [casualty_basket(r) for r in records]
    labels = [r["cas"] > 0 for r in records]
    n_pos = sum(labels)
    base_rate = n_pos / len(records)
    print(f"      건축물 화재 {len(records):,}건, 인명피해 화재 {n_pos:,}건 (평균 {base_rate:.2%})")

    print(f"[2/3] 결정 트리 학습 (깊이 {CASUALTY_MAX_DEPTH}, 잎 최소 {DEFAULT_MIN_LEAF}건, 장바구니 + 연면적) ...")
    vocab, feature_bits, label_bits, all_bits = encode(baskets, labels)
    tree = fit_tree(feature_bits, label_bits, all_bits, max_depth=CASUALTY_MAX_DEPTH)

    leaves = []
    for path, leaf in leaf_paths(tree, vocab):
        leaves.append(
            {
                "conditions": list(path),
                "n": leaf.n,
                "pos": leaf.pos,
                "rate": round(leaf.rate, 4),
                "lift": round(leaf.rate / base_rate, 2),
            }
        )
    leaves.sort(key=lambda l: -l["rate"])
    print(f"      마디 {tree_size(tree)}개, 잎 {len(leaves)}개")
    for leaf in leaves[:3]:
        print(f"      위험 잎: {' · '.join(leaf['conditions'])} → {leaf['pos']}/{leaf['n']} ({leaf['rate']:.1%}, 평균의 {leaf['lift']}배)")

    validation = None
    if VALIDATION_IN.exists():
        v = json.loads(VALIDATION_IN.read_text(encoding="utf-8"))
        target = v.get("targets", {}).get("casualty", {})
        cas = target.get("methods")
        if cas:
            validation = {
                "train_years": v.get("train_years"),
                "test_years": v.get("test_years"),
                "n_test": v.get("n_test"),
                "tree_auc": cas["tree"]["auc"],
                "tree_top10_hit_rate": cas["tree"]["top10_hit_rate"],
                "map_pcy_auc": cas["pcy_lift"]["auc"],
                "pcy_casualty_only_auc": cas["pcy_target_only"]["auc"],
                "base_rate_test": target["base_rate_test"],
            }

    out = {
        "model": "결정 트리 (CART, 지니 불순도, 품목 있음/없음 이진 분할)",
        "target": "인명피해 1명 이상 화재",
        "train_years": [years[0], years[-1]] if years else None,
        "n_train": len(records),
        "n_positive": n_pos,
        "base_rate": round(base_rate, 4),
        "max_depth": CASUALTY_MAX_DEPTH,
        "extra_items": "PCY 장바구니 + 연면적 구간(연면적:100㎡미만 / 100-330㎡ / 330-1000㎡ / 1000㎡이상)",
        "min_leaf": DEFAULT_MIN_LEAF,
        "n_nodes": tree_size(tree),
        "n_leaves": len(leaves),
        "vocab_size": len(vocab),
        "validation": validation,
        "note": "lift = 잎의 인명피해 비율 / 전체 평균 비율. 검증 숫자는 2020-2023 학습 → 2024-2025 시험 결과",
        "slot_weights": slot_weights(records),
        "leaves": leaves,
        "tree": to_dict(tree, vocab, base_rate),
    }
    if "--write" in sys.argv:
        TREE_OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[3/3] 저장: {TREE_OUT.relative_to(ROOT_DIR)}")
        return 0
    saved = json.loads(TREE_OUT.read_text(encoding="utf-8"))
    changed = [name for name in out if name != "validation" and saved.get(name) != out[name]]
    print(f"[3/3] 저장된 파일과 {'다름: ' + ', '.join(changed) if changed else '같음'}")
    return 1 if changed else 0


if __name__ == "__main__":
    raise SystemExit(main())
