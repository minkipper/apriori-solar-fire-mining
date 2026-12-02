"""Shared building blocks for the method experiments (MMDS ch.3-7, written from scratch).

Data: 2021-2023 incidents (data/*.csv.gz, 57 columns) = TRAIN, 2024 incidents (root *.csv, 17 columns) = TEST.
One fire = one basket; conditions = items; label item = big damage
(casualty > 0 or property damage >= that file's 95th percentile).
"""
import csv
import glob
import gzip
import math
import os
from collections import Counter, defaultdict
from itertools import combinations
from math import comb

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SEED = 42
LABEL = "피해:큰피해"
SKIP = {"", "미상", "기타", "해당없음"}


def _find(pattern):
    # glob avoids NFC/NFD filename mismatches on macOS for Korean names
    hits = sorted(glob.glob(os.path.join(ROOT, pattern)))
    if not hits:
        raise FileNotFoundError(pattern)
    return hits[0]


def _hour(h):
    return "심야" if h < 6 else "오전" if h < 12 else "오후" if h < 18 else "저녁"


def _season(m):
    return "겨울" if m in (12, 1, 2) else "봄" if m <= 5 else "여름" if m <= 8 else "가을"


def _floor(v):
    try:
        f = int(v)
    except ValueError:
        return ""
    return "지하" if f < 0 else "1층" if f <= 1 else "2-3층" if f <= 3 else "4층이상"


def _minutes(a, b):
    try:
        ha, ma = int(a[11:13]), int(a[14:16])
        hb, mb = int(b[11:13]), int(b[14:16])
    except ValueError:
        return None
    d = (hb * 60 + mb) - (ha * 60 + ma)
    return d + 1440 if d < 0 else d


def _num(v):
    try:
        return float(v)
    except ValueError:
        return None


def load(which, rich=False):
    """Return list of records: {"items": set[str], "big": bool, "region": str, "time": str}.

    which: "train" (2021-2023) or "test" (2024). rich=True adds train-only columns
    (building structure, floor, humidity, response time ...); only valid for "train".
    """
    if which == "train":
        f = gzip.open(_find("data/*.csv.gz"), "rt", encoding="cp949", newline="")
        col = {"time": "접수일시", "heat": "발화열원", "sgg": "시군구", "prop": "재산피해소계(천원)"}
    else:
        f = open(_find("*연간화재통계*.csv"), encoding="cp949", newline="")
        col = {"time": "일시", "heat": "발화열원대분류", "sgg": "시_군_구", "prop": "재산피해소계"}
    with f:
        rows = list(csv.DictReader(f))
    props = sorted(int(r[col["prop"]] or 0) for r in rows)
    cut = props[int(len(props) * 0.95)]
    out = []
    for r in rows:
        t = r[col["time"]]
        raw = {"시간": _hour(int(t[11:13])), "계절": _season(int(t[5:7])), "지역": r["시도"],
               "유형": r["화재유형"], "열원": r[col["heat"]], "요인": r["발화요인대분류"],
               "착화물": r["최초착화물대분류"], "장소": r["장소중분류"]}
        if rich:
            hum = _num(r["습도"])
            dist = _num(r["소방서거리(km)"])
            resp = _minutes(r["접수일시"], r["도착일시"])
            raw.update({
                "구조": r["건물구조조"], "지붕": r["건물구조즙"], "확대물": r["연소확대물대분류"],
                "발화층": _floor(r["발화층"]),
                "습도": "" if not hum else "건조(<30%)" if hum < 30 else "보통" if hum < 60 else "습함(60%+)",
                "도착": "" if resp is None else "7분이상" if resp >= 7 else "7분미만",
                "거리": "" if dist is None else "5km이상" if dist >= 5 else "5km미만",
                "다중이용업": "Y" if r["다중이용업여부"] == "Y" else "",
                "요일": "주말" if r["요일"] in ("토", "일") else "평일",
            })
        items = {f"{k}:{v}" for k, v in raw.items() if v not in SKIP}
        big = int(r["인명피해(명)소계"] or 0) > 0 or int(r[col["prop"]] or 0) >= cut
        out.append({"items": items, "big": big, "region": f'{r["시도"]} {r[col["sgg"]]}', "time": t})
    return out, cut


def encode(records, vocab=None, with_label=True):
    """Records -> (baskets as sorted int tuples, vocab list, label id). Unknown items are dropped."""
    if vocab is None:
        vocab = sorted({i for r in records for i in r["items"]} | {LABEL})
    ids = {n: k for k, n in enumerate(vocab)}
    lab = ids[LABEL]
    baskets = []
    for r in records:
        b = {ids[i] for i in r["items"] if i in ids}
        if with_label and r["big"]:
            b.add(lab)
        baskets.append(tuple(sorted(b)))
    return baskets, vocab, lab


# ---------- Frequent itemsets (ch.6) ----------

def _singletons(baskets, threshold):
    c = Counter(i for b in baskets for i in b)
    return {i: n for i, n in c.items() if n >= threshold}


def _higher(baskets, frequent, threshold, max_k):
    prev = {s for s in frequent if len(s) == 2}
    for k in range(3, max_k + 1):
        alive = {i for s in prev for i in s}
        counts = Counter()
        for b in baskets:
            for cand in combinations([i for i in b if i in alive], k):
                if all(sub in prev for sub in combinations(cand, k - 1)):
                    counts[cand] += 1
        level = {s: n for s, n in counts.items() if n >= threshold}
        if not level:
            break
        frequent.update(level)
        prev = set(level)
    return frequent


def apriori(baskets, threshold, max_k=4):
    single = _singletons(baskets, threshold)
    pairs = Counter()
    for b in baskets:
        pairs.update(combinations([i for i in b if i in single], 2))
    freq = {(i,): n for i, n in single.items()}
    freq.update({p: n for p, n in pairs.items() if n >= threshold})
    c2 = comb(len(single), 2)
    return _higher(baskets, freq, threshold, max_k), {"c2": c2, "pass2_bytes": 4 * c2}  # triangular, §6.2.2


def _bucket(i, j, n):
    return (i * 1_000_003 + j) % n  # deterministic, unlike Python's salted hash()


def pcy(baskets, threshold, max_k=4, n_buckets=50_021):
    buckets = [0] * n_buckets
    for b in baskets:
        for i, j in combinations(b, 2):
            buckets[_bucket(i, j, n_buckets)] += 1
    single = _singletons(baskets, threshold)
    bitmap = [n >= threshold for n in buckets]
    pairs = Counter()
    for b in baskets:
        for i, j in combinations([i for i in b if i in single], 2):
            if bitmap[_bucket(i, j, n_buckets)]:
                pairs[(i, j)] += 1
    freq = {(i,): n for i, n in single.items()}
    freq.update({p: n for p, n in pairs.items() if n >= threshold})
    # triples (12 B/pair) + 1 bit/bucket (§6.3.1); pass-1 bucket counters reported separately
    return _higher(baskets, freq, threshold, max_k), {
        "c2": len(pairs), "pass2_bytes": 12 * len(pairs) + n_buckets // 8, "pass1_bucket_bytes": 4 * n_buckets}


def son(baskets, threshold, max_k=4, chunks=4):
    """SON (§6.4.4): A-Priori on each chunk with proportional threshold, union, then one exact recount."""
    n = len(baskets)
    size = math.ceil(n / chunks)
    cands = set()
    for c in range(chunks):
        part = baskets[c * size:(c + 1) * size]
        local, _ = apriori(part, max(1, int(threshold * len(part) / n)), max_k)
        cands |= set(local)
    counts = Counter()
    by_len = defaultdict(set)
    for s in cands:
        by_len[len(s)].add(s)
    for b in baskets:
        for k, group in by_len.items():
            if k == 1:
                counts.update((i,) for i in b if (i,) in group)
            else:
                for s in combinations(b, k):
                    if s in group:
                        counts[s] += 1
    freq = {s: c for s, c in counts.items() if c >= threshold}
    return freq, {"candidates": len(cands), "false_positives": len(cands) - len(freq)}


# ---------- Rules + Bonferroni (ch.1, ch.6) ----------

def binom_sf(k, n, p):
    """P(X >= k), X ~ Bin(n, p). Returns 1.0 at or below the mean (never significant here)."""
    if k <= n * p:
        return 1.0
    lp, lq, base, total = math.log(p), math.log1p(-p), math.lgamma(n + 1), 0.0
    for x in range(k, n + 1):
        t = math.exp(base - math.lgamma(x + 1) - math.lgamma(n - x + 1) + x * lp + (n - x) * lq)
        total += t
        if t < total * 1e-12:
            break
    return total


def rules(frequent, label, n_baskets, alpha=0.05):
    """Rules A -> label from every frequent itemset containing label (A non-empty), Bonferroni over all."""
    p = frequent[(label,)] / n_baskets
    out = []
    for s, n_ay in frequent.items():
        if label not in s or len(s) < 2:
            continue
        a = tuple(i for i in s if i != label)
        n_a = frequent[a]
        conf = n_ay / n_a
        out.append({"cond": a, "n": n_a, "n_big": n_ay, "conf": conf, "lift": conf / p,
                    "p": binom_sf(n_ay, n_a, p)})
    for r in out:
        r["sig"] = r["p"] < alpha / max(1, len(out))
    out.sort(key=lambda r: -r["lift"])
    return out, p


def mine_rules(baskets, label, support, max_k=4):
    freq, _ = pcy(baskets, max(1, int(support * len(baskets))), max_k)
    return rules(freq, label, len(baskets))


def rule_score(baskets, rule_list, default):
    """Score = highest confidence among significant rules whose conditions are all in the basket."""
    sig = [(set(r["cond"]), r["conf"]) for r in rule_list if r["sig"]]
    out = np.full(len(baskets), default, dtype=float)
    for k, b in enumerate(baskets):
        bs = set(b)
        best = [c for cond, c in sig if cond <= bs]
        if best:
            out[k] = max(best)
    return out


def auc(scores, y):
    """ROC AUC via Mann-Whitney U with average ranks for ties."""
    scores, y = np.asarray(scores, float), np.asarray(y, bool)
    order = np.argsort(scores, kind="mergesort")
    s = scores[order]
    ranks = np.empty(len(s))
    i = 0
    while i < len(s):
        j = i
        while j + 1 < len(s) and s[j + 1] == s[i]:
            j += 1
        ranks[i:j + 1] = (i + j) / 2 + 1
        i = j + 1
    r = np.empty(len(s))
    r[order] = ranks
    npos, nneg = y.sum(), (~y).sum()
    return float((r[y].sum() - npos * (npos + 1) / 2) / (npos * nneg))


# ---------- MinHash / LSH (ch.3) ----------

def minhash(baskets, n_items, n_hash=128, seed=SEED):
    """Signature matrix (n_hash x n_baskets) using random permutations of item ids (§3.3)."""
    rng = np.random.default_rng(seed)
    perms = np.stack([rng.permutation(n_items) for _ in range(n_hash)])  # n_hash x n_items
    sig = np.full((n_hash, len(baskets)), n_items, dtype=np.int32)
    for k, b in enumerate(baskets):
        if b:
            sig[:, k] = perms[:, list(b)].min(axis=1)
    return sig


def lsh_buckets(sig, b, r):
    """Band the signature (§3.4.1); returns list of dicts band_key -> list of column ids."""
    tables = []
    for band in range(b):
        t = defaultdict(list)
        block = sig[band * r:(band + 1) * r]
        for k, key in enumerate(map(bytes, block.T.copy())):
            t[key].append(k)
        tables.append(t)
    return tables


def jaccard(a, b):
    a, b = set(a), set(b)
    return len(a & b) / len(a | b) if a | b else 1.0


# ---------- k-means (ch.7) ----------

def kmeans(X, k, n_init=10, iters=100, seed=SEED):
    """Lloyd's algorithm with k-means++ init (§7.3); returns (labels, centers, inertia)."""
    rng = np.random.default_rng(seed)
    best = None
    for _ in range(n_init):
        c = [X[rng.integers(len(X))]]
        for _ in range(1, k):
            d = np.min(((X[:, None] - np.array(c)[None]) ** 2).sum(-1), axis=1)
            c.append(X[rng.choice(len(X), p=d / d.sum())])
        c = np.array(c)
        for _ in range(iters):
            lab = ((X[:, None] - c[None]) ** 2).sum(-1).argmin(1)
            new = np.array([X[lab == j].mean(0) if (lab == j).any() else c[j] for j in range(k)])
            if np.allclose(new, c):
                break
            c = new
        inertia = float(((X - c[lab]) ** 2).sum())
        if best is None or inertia < best[2]:
            best = (lab, c, inertia)
    return best


# ---------- PageRank (ch.5) ----------

def pagerank(W, teleport=None, beta=0.85, iters=100):
    """W[i, j] = weight of edge j -> i (column-stochastic after normalising). Dead ends teleport."""
    n = W.shape[0]
    col = W.sum(0)
    M = np.divide(W, col, out=np.zeros_like(W), where=col > 0)
    e = np.full(n, 1 / n) if teleport is None else teleport / teleport.sum()
    v = np.full(n, 1 / n)
    for _ in range(iters):
        nv = beta * (M @ v) + beta * e * v[col == 0].sum() + (1 - beta) * e
        if np.abs(nv - v).sum() < 1e-12:
            break
        v = nv
    return v


# ---------- DGIM (ch.4) ----------

class DGIM:
    """Approximate count of 1s in the last N bits with O(log^2 N) memory (§4.6)."""

    def __init__(self, N):
        self.N, self.t, self.buckets = N, 0, []  # buckets: [timestamp, size], newest first

    def add(self, bit):
        self.t += 1
        if self.buckets and self.buckets[-1][0] <= self.t - self.N:
            self.buckets.pop()
        if not bit:
            return
        self.buckets.insert(0, [self.t, 1])
        size = 1
        while sum(1 for b in self.buckets if b[1] == size) > 2:
            idx = [i for i, b in enumerate(self.buckets) if b[1] == size]
            i, j = idx[-2], idx[-1]  # two oldest of this size merge, keep the newer timestamp
            self.buckets[i][1] *= 2
            del self.buckets[j]
            size *= 2

    def count(self):
        if not self.buckets:
            return 0
        return sum(b[1] for b in self.buckets[:-1]) + self.buckets[-1][1] // 2

    def memory_bits(self):
        # each bucket: timestamp mod N (log2 N bits) + log2(size) (log log N bits)
        lg = math.ceil(math.log2(self.N))
        return len(self.buckets) * (lg + math.ceil(math.log2(lg)))
