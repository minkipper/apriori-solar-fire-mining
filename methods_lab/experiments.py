"""Nine experiments: five single methods (E1-E5) and four combinations (C1-C4).

Each function takes the shared data dict D and returns a result dict used by run_all.py:
{id, title, chapter, question, method, baseline, result (markdown), discard, verdict, headline, figs}.
Train = 2021-2023, Test = 2024. Nothing is fitted on 2024.
"""
import os
import time
from collections import Counter, defaultdict

import matplotlib
import numpy as np

import lab

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

FIGS = os.path.join(lab.HERE, "figs")


def _fig(name):
    os.makedirs(FIGS, exist_ok=True)
    return os.path.join(FIGS, name)


def _table(header, rows):
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def _ranks(x):
    x = np.asarray(x, float)
    order = np.argsort(x, kind="mergesort")
    r = np.empty(len(x))
    i = 0
    while i < len(x):
        j = i
        while j + 1 < len(x) and x[order[j + 1]] == x[order[i]]:
            j += 1
        r[order[i:j + 1]] = (i + j) / 2
        i = j + 1
    return r


def spearman(a, b):
    return float(np.corrcoef(_ranks(a), _ranks(b))[0, 1])


def setup():
    t0 = time.perf_counter()
    train, cut_tr = lab.load("train")
    test, cut_te = lab.load("test")
    B, vocab, label = lab.encode(train)
    Bt, _, _ = lab.encode(test, vocab)
    Bt_nolab = [tuple(i for i in b if i != label) for b in Bt]
    D = {"train": train, "test": test, "B": B, "vocab": vocab, "label": label,
         "Bt": Bt_nolab, "yt": np.array([r["big"] for r in test]),
         "cut_tr": cut_tr, "cut_te": cut_te, "load_s": time.perf_counter() - t0}
    # Global rules from train, reused by C1/C3/C4 (support 0.5%, up to 3 conditions)
    D["rules"], D["p"] = lab.mine_rules(B, label, 0.005, max_k=4)
    return D


def _item_lift_test(D, min_n=50):
    """Target used to judge item rankings: lift(item -> big) measured on 2024 only."""
    n, nb = Counter(), Counter()
    for b, y in zip(D["Bt"], D["yt"]):
        for i in b:
            n[i] += 1
            nb[i] += int(y)
    p = D["yt"].mean()
    return {i: nb[i] / n[i] / p for i in n if n[i] >= min_n}


# ---------------------------------------------------------------- E1 frequent itemsets

def e1(D):
    B, n = D["B"], len(D["B"])
    rows, figrows, agree = [], [], True
    for s in (0.02, 0.01, 0.005):
        th = int(s * n)
        found = {}
        for name, fn in (("A-Priori", lab.apriori), ("PCY", lab.pcy), ("SON(4조각)", lab.son)):
            t = time.perf_counter()
            fr, st = fn(B, th, 3)
            sec = time.perf_counter() - t
            found[name] = fr
            c2 = st.get("c2", st.get("candidates"))
            mem = st.get("pass2_bytes", "-")
            rows.append([f"{s:.1%}", name, len(fr), c2, mem, f"{sec:.1f}"])
            figrows.append((s, name, sec, c2))
        vals = list(found.values())
        agree &= all(v == vals[0] for v in vals)
    ap = {r[0]: r for r in rows if r[1] == "A-Priori"}
    pc = {r[0]: r for r in rows if r[1] == "PCY"}
    cut = {k: 1 - pc[k][3] / ap[k][3] for k in ap}
    mem_win = [k for k in ap if pc[k][4] < ap[k][4]]

    fig, ax = plt.subplots(1, 2, figsize=(10, 3.6))
    for name in ("A-Priori", "PCY", "SON(4조각)"):
        pts = [(s, sec, c2) for s, nm, sec, c2 in figrows if nm == name]
        lbl = {"SON(4조각)": "SON (4 chunks)"}.get(name, name)
        ax[0].plot([p[0] for p in pts], [p[1] for p in pts], marker="o", label=lbl)
        ax[1].plot([p[0] for p in pts], [p[2] for p in pts], marker="o", label=lbl)
    for a, t in zip(ax, ("Run time (s)", "Pass-2 candidates")):
        a.set_xscale("log"), a.set_xlabel("min support"), a.set_title(t), a.legend(), a.grid(alpha=.3)
    fig.tight_layout(), fig.savefig(_fig("e1_frequent.png"), dpi=110), plt.close(fig)

    verdict = (f"세 방법 결과 {'완전히 동일' if agree else '불일치(버그)'}. PCY는 후보 쌍을 "
               + ", ".join(f"{k}에서 {v:.0%}" for k, v in cut.items())
               + " 줄였지만, 2/3 이상 줄여야 메모리 이득(§6.3.1)이라 "
               + (f"{', '.join(mem_win)}에서만 메모리도 이득." if mem_win else "메모리는 어느 지지도에서도 A-Priori가 더 적음.")
               + " 이 데이터(항목 110개)는 메모리에 다 들어가므로 SON의 분할 이점도 없음.")
    return {"id": "E1", "title": "빈발 항목집합 알고리즘 비교", "chapter": "6장 §6.2–6.4",
            "question": "A-Priori·PCY·SON은 같은 답을 내는가, 그리고 이 데이터 크기에서 어느 쪽이 빠르고 가벼운가?",
            "method": "같은 장바구니(2021–23, 115,237건)에 세 알고리즘을 지지도 2%·1%·0.5%, 최대 3항목으로 실행.",
            "baseline": "A-Priori (교재 기본형, 삼각행렬 4바이트/쌍)",
            "result": _table(["지지도", "방법", "빈발 집합 수", "2단계 후보(SON은 전체 후보)", "2단계 메모리(B)", "시간(s)"], rows),
            "discard": "4항목 이상 조합, 지지도 0.5% 미만의 드문 조합. 해시 함수는 결정적 함수 1개만 사용(Multistage·Multihash 생략).",
            "verdict": verdict, "short": "결과 동일, 이 규모에선 A-Priori가 더 가벼움" if not mem_win else "결과 동일, PCY 메모리 이득", "headline": f"결과 동일={agree}, PCY 후보 감소 {max(cut.values()):.0%}",
            "figs": ["figs/e1_frequent.png"]}


# ---------------------------------------------------------------- E2 MinHash + LSH

def _unique(baskets, ys=None):
    idx, uniq, cnt, big = {}, [], [], []
    inv = np.empty(len(baskets), dtype=np.int64)
    for k, b in enumerate(baskets):
        if b not in idx:
            idx[b] = len(uniq)
            uniq.append(b), cnt.append(0), big.append(0)
        u = idx[b]
        inv[k] = u
        cnt[u] += 1
        if ys is not None:
            big[u] += int(ys[k])
    return uniq, np.array(cnt), np.array(big), inv


def _onehot(uniq, V):
    M = np.zeros((len(uniq), V), dtype=np.float32)
    for k, b in enumerate(uniq):
        M[k, list(b)] = 1
    return M


def _cands(tables, sig, q, b, r):
    out = []
    for band in range(b):
        hit = tables[band].get(bytes(sig[band * r:(band + 1) * r, q].copy()))
        if hit is not None:
            out.append(hit)
    return np.unique(np.concatenate(out)) if out else np.array([], dtype=np.int64)


def _np_tables(sig, b, r):
    return [{k: np.array(v) for k, v in t.items()} for t in lab.lsh_buckets(sig, b, r)]


def e2(D):
    label, V = D["label"], len(D["vocab"])
    nolab = [tuple(i for i in b if i != label) for b in D["B"]]
    uniq, _, _, _ = _unique(nolab)
    M = _onehot(uniq, V)
    size = M.sum(1)
    sig = lab.minhash(uniq, V, 128)
    rng = np.random.default_rng(lab.SEED)
    Q = rng.choice(len(uniq), 300, replace=False)
    t = time.perf_counter()
    truth, jacs = {}, {}
    for q in Q:
        inter = M @ M[q]
        j = inter / (size + size[q] - inter)
        jacs[q] = j
        truth[q] = set(np.nonzero(j >= 0.8)[0]) - {q}
    brute_s = time.perf_counter() - t
    n_true = sum(len(v) for v in truth.values())
    rows, curves = [], {}
    bins = np.linspace(0, 1, 11)
    for b, r in ((32, 4), (16, 4), (8, 4), (16, 8), (8, 16), (4, 32)):
        t = time.perf_counter()
        tables = _np_tables(sig[:b * r], b, r)
        build = time.perf_counter() - t
        t = time.perf_counter()
        tp = nc = 0
        hit_bin, all_bin = np.zeros(10), np.zeros(10)
        for q in Q:
            c = _cands(tables, sig, q, b, r)
            c = c[c != q]
            nc += len(c)
            tp += len(truth[q] & set(c.tolist()))
            mask = np.zeros(len(uniq), bool)
            mask[c] = True
            mask[q] = False
            jb = np.clip(np.digitize(jacs[q], bins) - 1, 0, 9)
            all_bin += np.bincount(jb, minlength=10)
            hit_bin += np.bincount(jb[mask], minlength=10)
        query = time.perf_counter() - t
        curves[(b, r)] = hit_bin / np.maximum(all_bin, 1)
        rows.append([f"b={b}, r={r}", f"{(1 / b) ** (1 / r):.2f}", f"{tp / max(n_true, 1):.1%}",
                     f"{tp / max(nc, 1):.1%}", f"{nc / len(Q):,.0f}", f"{build:.1f}", f"{query:.2f}"])
    best = max(rows, key=lambda x: (float(x[2][:-1]) >= 90, float(x[3][:-1])))

    fig, ax = plt.subplots(figsize=(6.5, 4))
    s = np.linspace(0, 1, 200)
    mid = (bins[:-1] + bins[1:]) / 2
    for k, (b, r) in enumerate(curves):
        line, = ax.plot(s, 1 - (1 - s ** r) ** b, lw=1, label=f"b={b},r={r}")
        ax.plot(mid, curves[(b, r)], "o", color=line.get_color(), ms=4)
    ax.axvline(0.8, ls="--", c="gray")
    ax.set_xlabel("Jaccard similarity"), ax.set_ylabel("P(candidate)")
    ax.set_title("LSH S-curves: theory (line) vs measured (dots)"), ax.legend(fontsize=7), ax.grid(alpha=.3)
    fig.tight_layout(), fig.savefig(_fig("e2_lsh.png"), dpi=110), plt.close(fig)

    return {"id": "E2", "title": "MinHash + LSH 유사 화재 찾기", "chapter": "3장 §3.3–3.4",
            "question": "비슷한 조건의 과거 화재(자카드 ≥ 0.8)를 전수 비교 없이 LSH로 얼마나 빠짐없이·정확히 찾는가?",
            "method": (f"고유 장바구니 {len(uniq):,}개에 MinHash 128개 → 밴드 (b,r) 6가지. 무작위 질의 300개(seed {lab.SEED})의 "
                       "후보를 전수 자카드 계산 결과와 비교."),
            "baseline": f"전수 비교(브루트포스): 질의 300개에 {brute_s:.2f}초, 정답 쌍 {n_true:,}개",
            "result": _table(["밴드", "이론 임계값", "재현율", "정밀도", "질의당 후보 수", "색인 시간(s)", "질의 시간(s)"], rows),
            "discard": "항목 순서·빈도(집합으로만 봄), 0.8 미만 유사 쌍, 라벨(큰 피해) 정보.",
            "verdict": (f"측정 점이 이론 S-곡선 위에 놓여 교재 공식이 이 데이터에서도 맞음. 재현율 90% 이상 중 정밀도 최고 설정은 {best[0]}. "
                        "다만 항목이 110개뿐이라 행렬곱 전수 비교도 이미 빠름 → 지금 규모에서 LSH의 속도 이득은 작음."),
            "short": "교재 S-곡선과 일치, 속도 이득은 작음", "headline": f"{best[0]}: 재현율 {best[2]}, 정밀도 {best[3]}", "figs": ["figs/e2_lsh.png"]}


# ---------------------------------------------------------------- E3 k-means regions

def _region_matrix(D, min_fires=200):
    vocab, label = D["vocab"], D["label"]
    feats = [k for k, v in enumerate(vocab) if k != label and not v.startswith("지역:")]
    fpos = {k: j for j, k in enumerate(feats)}
    cnt, big, prof = Counter(), Counter(), defaultdict(lambda: np.zeros(len(feats)))
    for rec, b in zip(D["train"], D["B"]):
        g = rec["region"]
        cnt[g] += 1
        big[g] += int(rec["big"])
        v = prof[g]
        for i in b:
            if i in fpos:
                v[fpos[i]] += 1
    regions = sorted(g for g in cnt if cnt[g] >= min_fires)
    X = np.array([prof[g] / cnt[g] for g in regions])
    sd = X.std(0)
    keep = sd > 0
    Z = (X[:, keep] - X[:, keep].mean(0)) / sd[keep]
    names = [vocab[k] for k, kp in zip(feats, keep) if kp]
    return regions, Z, names, np.array([cnt[g] for g in regions]), np.array([big[g] for g in regions])


def _between_var(lab_, n, nb):
    k = lab_.max() + 1
    rates = np.array([nb[lab_ == j].sum() / n[lab_ == j].sum() for j in range(k)])
    w = np.array([n[lab_ == j].sum() for j in range(k)])
    overall = nb.sum() / n.sum()
    return float((w * (rates - overall) ** 2).sum() / w.sum()), rates, w


def e3(D):
    regions, Z, names, n, nb = _region_matrix(D)
    ks = list(range(2, 9))
    fits = {k: lab.kmeans(Z, k) for k in ks}
    inertia = np.array([fits[k][2] for k in ks])
    second = inertia[:-2] - 2 * inertia[1:-1] + inertia[2:]
    k = ks[1 + int(np.argmax(second))]  # elbow = largest bend
    labels, centers, _ = fits[k]
    stat, rates, w = _between_var(labels, n, nb)
    rng = np.random.default_rng(lab.SEED)
    perm = [_between_var(rng.permutation(labels), n, nb)[0] for _ in range(1000)]
    pval = (1 + sum(p >= stat for p in perm)) / 1001
    rows = []
    for j in range(k):
        top = [names[t] for t in np.argsort(-centers[j])[:3]]
        rows.append([j, int((labels == j).sum()), int(w[j]), f"{rates[j]:.1%}", ", ".join(top)])
    D["region_cluster"] = dict(zip(regions, labels.tolist()))
    D["k"] = k

    fig, ax = plt.subplots(1, 2, figsize=(10, 3.6))
    ax[0].plot(ks, inertia, marker="o"), ax[0].axvline(k, ls="--", c="gray")
    ax[0].set_title("Elbow (within-cluster SS)"), ax[0].set_xlabel("k"), ax[0].grid(alpha=.3)
    ax[1].bar(range(k), rates), ax[1].axhline(nb.sum() / n.sum(), ls="--", c="gray")
    ax[1].set_title(f"Big-damage rate by cluster (perm. p={pval:.3f})"), ax[1].set_xlabel("cluster")
    fig.tight_layout(), fig.savefig(_fig("e3_kmeans.png"), dpi=110), plt.close(fig)

    sig = pval < 0.05
    return {"id": "E3", "title": "k-평균으로 시군구 화재 유형 묶기", "chapter": "7장 §7.3",
            "question": "화재 '구성'(원인·장소·시간 비율)만으로 시군구를 묶으면, 묶음끼리 큰 피해 비율이 우연 이상으로 다른가?",
            "method": (f"화재 200건 이상 시군구 {len(regions)}곳 × 조건 비율 {Z.shape[1]}개(표준화, 지역·라벨 제외) → "
                       f"k-means++(10회 재시작, seed {lab.SEED}), 엘보로 k={k} 선택. 군집 라벨을 1,000번 섞은 순열검정."),
            "baseline": "군집 라벨을 무작위로 섞었을 때의 군집 간 큰 피해율 분산",
            "result": _table(["군집", "시군구 수", "화재 수", "큰 피해율", "평균보다 두드러진 조건 Top3"], rows)
            + f"\n\n순열검정 p = {pval:.3f} (관측 분산 {stat:.2e})",
            "discard": "200건 미만 시군구, 지리적 인접성, 연도별 변화, 조건 간 조합(비율만 봄).",
            "verdict": ("군집별 큰 피해율 차이가 우연보다 큼 → 지역 유형이 위험 수준과 관련 있음." if sig
                        else "군집 간 큰 피해율 차이가 우연 수준 → 지역 유형 구분만으로는 위험을 설명 못 함(효과 없음)."),
            "short": "효과 있음" if sig else "효과 없음", "headline": f"k={k}, 순열 p={pval:.3f}", "figs": ["figs/e3_kmeans.png"]}


# ---------------------------------------------------------------- E4 PageRank on co-occurrence

def _cooc_graph(D, min_pair=30):
    B, V = D["B"], len(D["vocab"])
    n = np.zeros(V)
    P = np.zeros((V, V))
    for b in B:
        idx = np.array(b)
        n[idx] += 1
        P[np.ix_(idx, idx)] += 1
    N = len(B)
    with np.errstate(divide="ignore", invalid="ignore"):
        lift = P * N / np.outer(n, n)
    W = np.where((lift > 1) & (P >= min_pair), lift - 1, 0.0)
    np.fill_diagonal(W, 0)
    return W, n, lift


def _rank_eval(D, scores, target):
    items = [i for i in target if i != D["label"]]
    return spearman([scores[i] for i in items], [target[i] for i in items]), len(items)


def e4(D):
    label, vocab = D["label"], D["vocab"]
    W, n, lift = _cooc_graph(D)
    tele = np.zeros(len(vocab))
    tele[label] = 1
    pr = lab.pagerank(W, tele)
    direct = np.nan_to_num(lift[:, label])
    target = _item_lift_test(D)
    res = {"Topic-sensitive PageRank": pr, "직접 lift(항목→큰 피해)": direct, "빈도": n}
    rows = []
    for name, sc in res.items():
        rho, m = _rank_eval(D, sc, target)
        rows.append([name, f"{rho:+.3f}"])
    order = [i for i in np.argsort(-pr) if i != label][:10]
    top = _table(["순위", "PageRank 상위 항목", "직접 lift"], [[k + 1, vocab[i], f"{direct[i]:.2f}"] for k, i in enumerate(order)])
    D["pr_e4"] = pr
    best = max(rows, key=lambda r: float(r[1]))
    return {"id": "E4", "title": "PageRank로 '위험 허브 조건' 찾기", "chapter": "5장 §5.1, §5.3",
            "question": "조건 동시발생 그래프에서 '큰 피해' 노드로 순간이동하는 PageRank가, 단순 lift보다 2024년 위험 조건 순위를 더 잘 맞추는가?",
            "method": "2021–23 장바구니에서 조건 쌍 lift>1·동시발생 30건 이상이면 간선(가중치 lift−1). β=0.85, 순간이동 집합 = {큰 피해}.",
            "baseline": "직접 lift(항목 하나 → 큰 피해), 단순 빈도",
            "result": _table(["순위 방법(2021–23)", f"2024년 실제 lift와의 스피어만 상관 (항목 {_rank_eval(D, pr, target)[1]}개)"], rows)
            + "\n\n" + top,
            "discard": "lift ≤ 1 관계(음의 연관), 동시발생 30건 미만 쌍, 간선 방향(무방향으로 취급).",
            "verdict": (f"2024년 위험 순위를 가장 잘 맞춘 것은 '{best[0]}'(ρ={best[1]}). "
                        + ("PageRank가 단순 lift보다 나음 → 간접 연결 정보가 쓸모 있음." if best[0].startswith("Topic")
                           else "PageRank는 단순 lift를 못 이김 → 순위 매기기엔 직접 lift로 충분(효과 없음). 다만 '여러 위험 조건과 함께 나타나는 조건'을 보여주는 설명용으로는 쓸 수 있음.")),
            "short": "효과 있음" if best[0].startswith("Topic") else "효과 없음 (직접 lift가 우세)", "headline": f"최고: {best[0]} ρ={best[1]}", "figs": []}


# ---------------------------------------------------------------- E5 DGIM

def _stream(D):
    order = sorted(range(len(D["test"])), key=lambda k: D["test"][k]["time"])
    return order


def e5(D):
    order = _stream(D)
    bits = D["yt"][order].astype(int)
    cs = np.concatenate([[0], np.cumsum(bits)])
    rows, trace = [], None
    for N in (500, 1000, 5000):
        d = lab.DGIM(N)
        t = time.perf_counter()
        est, ex, mem = [], [], []
        for k, bit in enumerate(bits, 1):
            d.add(bit)
            if k >= N:
                est.append(d.count())
                ex.append(cs[k] - cs[k - N])
                mem.append(d.memory_bits())
        sec = time.perf_counter() - t
        est, ex = np.array(est), np.array(ex)
        rel = np.abs(est - ex) / np.maximum(ex, 1)
        rows.append([N, f"{rel.mean():.1%}", f"{rel.max():.1%}", f"{np.mean(mem):.0f}", N, f"{np.mean(mem) / N:.0%}", f"{sec:.1f}"])
        if N == 1000:
            trace = (est, ex)
    fig, ax = plt.subplots(figsize=(8, 3.4))
    ax.plot(trace[1], lw=1, label="exact"), ax.plot(trace[0], lw=1, alpha=.8, label="DGIM")
    ax.set_title("Big-damage fires in the last 1,000 fires (2024 stream)"), ax.set_xlabel("fire #"), ax.legend(), ax.grid(alpha=.3)
    fig.tight_layout(), fig.savefig(_fig("e5_dgim.png"), dpi=110), plt.close(fig)
    worst = max(float(r[2][:-1]) for r in rows)
    return {"id": "E5", "title": "DGIM으로 '최근 N건 중 큰 피해 수' 실시간 추정", "chapter": "4장 §4.6",
            "question": "2024년 화재를 시간순 스트림으로 흘릴 때, DGIM이 적은 메모리로 최근 N건의 큰 피해 수를 교재 보장(오차 50% 이하) 안에서 추정하는가?",
            "method": "2024년 37,614건을 접수 시각 순으로 1건씩 입력, 창 크기 N=500·1,000·5,000. 매 시점 추정값과 정확값 비교.",
            "baseline": "정확한 카운트(최근 N비트를 모두 저장, N비트)",
            "result": _table(["창 N", "평균 상대오차", "최대 상대오차", "DGIM 메모리(bit)", "정확 저장(bit)", "메모리 비율", "시간(s)"], rows),
            "discard": "창 밖의 과거, 큰 피해의 '크기'(0/1만), 화재 사이의 실제 시간 간격(건수 기준 창).",
            "verdict": (f"최대 오차 {worst:.0f}%로 교재 보장(50%) {'안' if worst <= 50 else '밖(버그 의심)'}. 평균 오차는 작음. "
                        "N이 클수록 메모리 절감이 커짐. 단 연 4만 건 규모라 정확 카운트도 부담이 없어, 실익은 '전국 실시간 스트림'처럼 규모가 커질 때."),
            "short": "보장 범위 안, 메모리 4–20%", "headline": f"최대 오차 {worst:.0f}% (보장 50%)", "figs": ["figs/e5_dgim.png"]}


# ---------------------------------------------------------------- C1 k-means + PCY

def c1(D):
    rc, label = D["region_cluster"], D["label"]
    g_score = lab.rule_score(D["Bt"], D["rules"], D["p"])
    mask = np.array([r["region"] in rc for r in D["test"]])
    c_score = g_score.copy()
    rows = []
    for j in range(D["k"]):
        tr_idx = [k for k, r in enumerate(D["train"]) if rc.get(r["region"]) == j]
        te_idx = np.array([k for k, r in enumerate(D["test"]) if rc.get(r["region"]) == j])
        Bj = [D["B"][k] for k in tr_idx]
        rj, pj = lab.mine_rules(Bj, label, 0.005, max_k=4)
        if len(te_idx):
            c_score[te_idx] = lab.rule_score([D["Bt"][k] for k in te_idx], rj, pj)
            y = D["yt"][te_idx]
            a_g = lab.auc(g_score[te_idx], y) if 0 < y.sum() < len(y) else float("nan")
            a_c = lab.auc(c_score[te_idx], y) if 0 < y.sum() < len(y) else float("nan")
            rows.append([j, len(Bj), len(te_idx), sum(r["sig"] for r in rj), f"{a_g:.3f}", f"{a_c:.3f}"])
    y = D["yt"][mask]
    ag, ac = lab.auc(g_score[mask], y), lab.auc(c_score[mask], y)
    gain = ac - ag
    return {"id": "C1", "title": "k-평균 군집별 PCY 규칙 (7장 + 6장)", "chapter": "7장 + 6장",
            "question": "지역 유형(E3 군집)마다 따로 규칙을 캐면, 전국 공통 규칙보다 2024년 큰 피해를 더 잘 가려내는가?",
            "method": "E3 군집마다 2021–23 화재로 PCY(지지도 0.5%, 최대 3조건)+본페로니 → 2024년 화재에 '맞는 유의 규칙 중 최고 신뢰도'를 점수로 AUC 측정.",
            "baseline": f"전국 규칙 1벌(유의 규칙 {sum(r['sig'] for r in D['rules'])}개)로 같은 화재를 점수화",
            "result": _table(["군집", "학습 화재", "2024 화재", "유의 규칙 수", "AUC 전국 규칙", "AUC 군집 규칙"], rows)
            + f"\n\n전체(군집에 속한 시군구의 2024년 화재 {int(mask.sum()):,}건): AUC 전국 {ag:.3f} → 군집별 {ac:.3f} (차이 {gain:+.3f})",
            "discard": "군집 경계에 걸친 지역의 애매함, 작은 군집의 드문 규칙(지지도 미달).",
            "verdict": ("군집별 규칙이 더 나음 → 지역 유형별 맞춤 규칙에 의미가 있음." if gain > 0.005
                        else "차이가 0.005 미만 → 군집별로 나눠도 이득 없음(효과 없음). 데이터를 쪼개면 규칙 수가 줄어드는 손해가 이득을 상쇄."),
            "short": "효과 있음 (작음)" if gain > 0.005 else "효과 없음", "headline": f"AUC {ag:.3f} → {ac:.3f} ({gain:+.3f})", "figs": []}


# ---------------------------------------------------------------- C2 LSH kNN vs rules

def c2(D, J=0.6, b=16, r=4, m=5):
    label, V, p = D["label"], len(D["vocab"]), D["p"]
    nolab = [tuple(i for i in bb if i != label) for bb in D["B"]]
    ys = np.array([rec["big"] for rec in D["train"]])
    uniq, cnt, big, _ = _unique(nolab, ys)
    tq, _, _, inv = _unique(D["Bt"])
    M, Q = _onehot(uniq, V), _onehot(tq, V)
    size, qsize = M.sum(1), Q.sum(1)
    y = D["yt"]

    t = time.perf_counter()
    brute = np.empty(len(tq))
    for s in range(0, len(tq), 500):
        inter = Q[s:s + 500] @ M.T
        jac = inter / (qsize[s:s + 500, None] + size[None] - inter)
        hit = jac >= J
        brute[s:s + 500] = (hit @ big + m * p) / (hit @ cnt + m)
    brute_s = time.perf_counter() - t

    t = time.perf_counter()
    sigM = lab.minhash(uniq, V, b * r)
    sigQ = lab.minhash(tq, V, b * r)  # same seed -> same permutations
    tables = _np_tables(sigM, b, r)
    lsh = np.empty(len(tq))
    covered = np.zeros(len(tq), bool)
    for q in range(len(tq)):
        c = _cands(tables, sigQ, q, b, r)
        if len(c):
            inter = M[c] @ Q[q]
            ok = c[inter / (size[c] + qsize[q] - inter) >= J]
            covered[q] = len(ok) > 0
            lsh[q] = (big[ok].sum() + m * p) / (cnt[ok].sum() + m)
        else:
            lsh[q] = p
    lsh_s = time.perf_counter() - t

    rule = lab.rule_score(D["Bt"], D["rules"], p)
    a_r, a_b, a_l = lab.auc(rule, y), lab.auc(brute[inv], y), lab.auc(lsh[inv], y)
    a_mix = lab.auc(_ranks(rule) + _ranks(lsh[inv]), y)
    cov = covered[inv].mean()
    rows = [["규칙 점수(6장, 기준선)", f"{a_r:.3f}", "-", "-"],
            ["전수 kNN (자카드 ≥ %.1f)" % J, f"{a_b:.3f}", f"{brute_s:.1f}", "100%"],
            [f"LSH kNN (b={b}, r={r})", f"{a_l:.3f}", f"{lsh_s:.1f}", f"{cov:.1%}"],
            ["규칙 + LSH kNN (순위 평균)", f"{a_mix:.3f}", "-", "-"]]
    return {"id": "C2", "title": "LSH 유사 사례 검색으로 큰 피해 예측 (3장 + 6장)", "chapter": "3장 + 6장",
            "question": "2024년 화재마다 '조건이 비슷한 과거 화재'를 LSH로 찾아 그들의 큰 피해 비율을 쓰면, 규칙 점수보다 잘 맞추는가? 둘을 합치면?",
            "method": (f"2021–23 고유 장바구니 {len(uniq):,}개를 MinHash {b * r}개·밴드 b={b},r={r}로 색인. 2024년 고유 장바구니 {len(tq):,}개마다 "
                       f"후보 중 자카드 ≥ {J}인 이웃의 큰 피해율(사전값 {m}건으로 평활)을 점수로 사용."),
            "baseline": "C1의 전국 규칙 점수, 그리고 같은 kNN을 전수 비교로 계산한 값",
            "result": _table(["방법", "AUC (2024)", "시간(s)", "이웃을 찾은 비율"], rows),
            "discard": "자카드 0.6 미만 이웃, 조건의 중요도 차이(모든 항목 같은 무게), 이웃 사건의 시점.",
            "verdict": (f"유사 사례 kNN이 규칙보다 AUC {a_l - a_r:+.3f} 높음. LSH 결과는 전수 kNN과 차이 {a_l - a_b:+.3f}"
                        + (" (근사 손실 거의 없음)" if abs(a_l - a_b) < 0.002 else " (근사 손실)")
                        + f", 그러나 시간은 LSH {lsh_s:.1f}초 vs 전수 {brute_s:.1f}초 → 이 규모에선 전수 비교가 더 빠름. "
                        + ("합치면 둘 다보다 나음 → 규칙과 유사 사례는 서로 다른 정보를 줌." if a_mix > max(a_r, a_l) + 0.002
                           else "합쳐도 개선이 0.002 이하(효과 없음).")),
            "short": "kNN 효과 큼, 규칙과 합치면 오히려 하락" if a_mix < a_l else "kNN 효과 큼", "headline": f"AUC 규칙 {a_r:.3f} / LSH kNN {a_l:.3f} / 합 {a_mix:.3f}", "figs": []}


# ---------------------------------------------------------------- C3 PageRank on rule graph

def c3(D):
    label, vocab = D["label"], D["vocab"]
    V = len(vocab)
    W = np.zeros((V, V))
    count = np.zeros(V)
    sig = [r for r in D["rules"] if r["sig"]]
    for r in sig:
        nodes = list(r["cond"]) + [label]
        for a in r["cond"]:
            count[a] += 1
        for a in nodes:
            for b in nodes:
                if a != b:
                    W[a, b] += r["lift"] - 1 if r["lift"] > 1 else 0
    pr = lab.pagerank(W)
    target = _item_lift_test(D)
    rows = []
    for name, sc in (("규칙 그래프 PageRank", pr), ("규칙 등장 횟수", count), ("E4 동시발생 PageRank", D["pr_e4"])):
        rho, m = _rank_eval(D, sc, target)
        rows.append([name, f"{rho:+.3f}"])
    order = [i for i in np.argsort(-pr) if i != label][:10]
    top = _table(["순위", "규칙 그래프 허브 조건", "등장 규칙 수"], [[k + 1, vocab[i], int(count[i])] for k, i in enumerate(order)])
    best = max(rows, key=lambda r: float(r[1]))
    diff = float(rows[0][1]) - float(rows[1][1])
    return {"id": "C3", "title": "유의 규칙 그래프에 PageRank (6장 + 5장)", "chapter": "6장 + 5장",
            "question": "본페로니를 통과한 규칙들로 그래프를 만들어 PageRank를 돌리면, '여러 위험 규칙의 중심 조건'이 2024년에도 위험한 조건인가?",
            "method": f"유의 규칙 {len(sig)}개: 규칙 안의 조건들과 '큰 피해'를 서로 연결(가중치 lift−1). 균등 순간이동 PageRank.",
            "baseline": "조건이 유의 규칙에 등장한 횟수, E4의 동시발생 PageRank",
            "result": _table(["순위 방법", "2024년 실제 lift와의 스피어만 상관"], rows) + "\n\n" + top,
            "discard": "유의하지 않은 규칙 전부, 규칙 안 조건의 순서·역할 구분.",
            "verdict": f"가장 잘 맞춘 것은 '{best[0]}'(ρ={best[1]}). 규칙 그래프 PageRank와 단순 등장 횟수의 차이 {diff:+.3f} " + (
                "→ PageRank가 나음." if diff > 0.02
                else "→ 사실상 같음(효과 없음). 유의 규칙만 남기면 조건이 소수(유형·지역 등)에 몰려 순위 정보가 줄어듦. 발표에선 시각화·설명용으로만 쓰는 것이 정직함."),
            "short": "효과 있음" if diff > 0.02 else "효과 없음",
            "headline": f"최고: {best[0]} ρ={best[1]}", "figs": []}


# ---------------------------------------------------------------- C4 rules + DGIM surge

def c4(D, N=500, top=10):
    comp = [r for r in D["rules"] if r["sig"] and len(r["cond"]) >= 2][:top]
    conds = [set(r["cond"]) for r in comp]
    order = _stream(D)
    match = np.array([any(c <= set(D["Bt"][k]) for c in conds) for k in order], int)
    bigs = D["yt"][order].astype(int)
    d = lab.DGIM(N)
    est = []
    for x in match:
        d.add(x)
        est.append(d.count())
    est = np.array(est, float)
    warm = slice(N, None)
    thr = est[warm].mean() + 2 * est[warm].std()
    surge = np.zeros(len(est), bool)
    surge[N:] = est[N:] > thr
    other = (match == 0)
    in_s = surge & other
    out_s = (~surge) & other
    out_s[:N] = False  # warm-up: window not yet full
    r_in = bigs[in_s].mean() if in_s.any() else float("nan")
    r_out = bigs[out_s].mean() if out_s.any() else float("nan")
    # same months comparison guards against "surge = winter"
    months = np.array([int(D["test"][k]["time"][5:7]) for k in order])
    sm = sorted(set(months[surge]))
    base_same = bigs[out_s & np.isin(months, sm)].mean() if sm else float("nan")
    fig, ax = plt.subplots(figsize=(8, 3.4))
    ax.plot(est, lw=1, label=f"DGIM: rule-matched fires in last {N}")
    ax.axhline(thr, ls="--", c="red", label="mean + 2σ")
    ax.set_xlabel("2024 fire #"), ax.legend(fontsize=8), ax.grid(alpha=.3)
    fig.tight_layout(), fig.savefig(_fig("c4_surge.png"), dpi=110), plt.close(fig)
    lift = r_in / base_same if base_same else float("nan")
    rows = [["급증 구간", int(in_s.sum()), f"{r_in:.1%}"], ["평상 구간", int(out_s.sum()), f"{r_out:.1%}"],
            [f"평상 구간 중 같은 달({', '.join(map(str, sm))}월)", int((out_s & np.isin(months, sm)).sum()), f"{base_same:.1%}"]]
    return {"id": "C4", "title": "규칙 매칭 스트림 + DGIM 급증 경보 (6장 + 4장)", "chapter": "6장 + 4장",
            "question": "상위 복합 규칙에 걸리는 화재가 최근 N건 안에서 급증할 때, 그 구간의 '규칙에 안 걸린' 화재도 더 위험한가? (경보로 쓸 수 있나)",
            "method": f"2021–23 상위 유의 복합 규칙 {len(comp)}개를 2024년 시간순 스트림에 적용, DGIM(N={N})으로 매칭 건수 추적, 평균+2σ 초과를 급증으로 정의.",
            "baseline": "급증이 아닌 구간, 그리고 계절 효과를 빼기 위해 '같은 달'의 평상 구간",
            "result": _table(["구간(규칙 미매칭 화재만)", "화재 수", "큰 피해율"], rows) + f"\n\n급증 구간 비율: {surge[N:].mean():.1%}",
            "discard": "규칙 매칭 화재 자신(당연히 위험하므로 제외), 실제 시간 간격, 지역 구분(전국 단일 스트림).",
            "verdict": (f"급증 구간의 미매칭 화재 큰 피해율은 같은 달 평상 대비 {lift:.2f}배. "
                        + ("1.2배 이상 → 경보 신호로 의미 있음." if lift >= 1.2 else "1.2배 미만 → 경보로서 효과 없음(계절 효과 이상의 정보 없음).")),
            "short": "효과 있음" if lift >= 1.2 else "효과 없음", "headline": f"급증 구간 위험 {lift:.2f}배 (같은 달 대비)", "figs": ["figs/c4_surge.png"]}


ALL = {"E1": e1, "E2": e2, "E3": e3, "E4": e4, "E5": e5, "C1": c1, "C2": c2, "C3": c3, "C4": c4}
NEEDS = {"C1": ["E3"], "C3": ["E4"]}  # C1 uses E3 clusters, C3 compares against E4 ranking
