"""건물(조건) 리포트: 유사 용도 화재 통계 + 검증된 PCY 규칙 매칭 + 점검 우선순위 지표.

점검 우선순위 지표는 연구팀이 정한 지표다(공식 화재안전 진단 등급이 아니다).
 - 근거 점수 0~60: 2025년 본페로니 보정을 통과한 대형 재산피해 조합의 상대위험도
 - 물리·공간 점수 0~40: 노후도, 밀집도, 화기 취급 업소, 소방시설
 - 두 종류의 근거를 모두 확보한 경우에만 100점 기준으로 종합 등급을 표시한다.
"""
from __future__ import annotations

import math
import threading
from datetime import datetime

import numpy as np
import pandas as pd

from . import data, mining

_lock = threading.Lock()
_book: dict = {}

NEG_OUTCOMES = ("casualty", "heavy_prop", "large_burn")  # 연구 화면의 근거 점수 비교에 쓰는 결과
KNOWN_GROUPS = {"장소", "구조", "시간대", "계절", "층", "바람", "습도"}

# 점검 항목 사전: 연구팀이 분류한 것으로, 공식 진단 항목의 원문이 아니다.
CHECKS = {
    "요인:전기적 요인": ("전기 설비·배선·멀티탭 과부하와 노후 전선 점검", "위험요인"),
    "요인:부주의": ("취급·방치 중인 화기와 가연물 정리 상태 점검", "위험요인"),
    "요인:기계적 요인": ("기계·설비의 과열·마찰·정비 상태 점검", "위험요인"),
    "요인:화학적 요인": ("위험물·화학물질 보관과 혼합 취급 점검", "위험요인"),
    "열원:작동기기": ("가동 중인 전기·전자기기의 과열과 자동 차단 장치 점검", "위험요인"),
    "착화물:합성수지": ("합성수지류·스티로폼 적치와 마감재 확인", "위험요인"),
    "확대물:합성수지": ("합성수지류 마감·단열재 연소확대 가능성 확인", "소방시설"),
    "구조:샌드위치패널조": ("샌드위치패널 내부 연소확대와 방화구획 확인", "소방시설"),
    "구조:목조": ("목조 구조의 방화 구획과 초기 진압 설비 확인", "소방시설"),
    "구조:철골조": ("철골 구조의 내화 피복과 스프링클러 작동 상태 확인", "소방시설"),
    "시간대:심야(00-06)": ("무인·취침 시간대 조기 감지(감지기·경보) 작동 확인", "비상대응"),
    "층:지하": ("지하 공간의 배연·피난 동선과 출입구 확보 확인", "피난"),
    "층:6층이상": ("고층부 피난 계단·방화문 상시 폐쇄 상태 확인", "피난"),
    "습도:건조(35%미만)": ("건조 시기 불씨·전기 점검 강화와 초기 소화기 배치", "비상대응"),
    "바람:강풍(9m/s+)": ("강풍 시 인접 건물 연소확대 대비 간격·가연물 확인", "비상대응"),
}


def rule_book() -> dict:
    """2021~2024 자료로 찾고 2025년에 검증한 규칙 모음(한 번만 계산해 보관)."""
    with _lock:
        if _book:
            return _book
        v = mining.validate(2025, "전체", None, 0.01, "full", 1024)
        _book.update(v)
        return _book


def _wilson(k, n):
    return mining._wilson(k, n)


def _item_set(p: dict) -> tuple[set[str], list[str]]:
    items, known = set(), []
    if p.get("place"):
        items.add(f"장소:{p['place']}"); known.append("장소")
    if p.get("struct"):
        items.add(f"구조:{p['struct']}"); known.append("구조")
    if p.get("timeband"):
        items.add(f"시간대:{p['timeband']}"); known.append("시간대")
    if p.get("season"):
        items.add(f"계절:{p['season']}"); known.append("계절")
    if p.get("floor"):
        items.add(f"층:{p['floor']}"); known.append("층")
    if p.get("wind") == "강풍":
        items.add("바람:강풍(9m/s+)"); known.append("바람")
    if p.get("humid") == "건조":
        items.add("습도:건조(35%미만)"); known.append("습도")
    return items, known


def _physical(p: dict) -> dict:
    pts, avail, notes = 0, 0, []
    yr = p.get("approval_year")
    current_year = datetime.now().year
    try:
        approval_year = int(yr)
    except (TypeError, ValueError):
        approval_year = 0
    if 1900 <= approval_year <= current_year:
        age = current_year - approval_year
        v = 14 if age >= 40 else 10 if age >= 30 else 6 if age >= 20 else 3 if age >= 10 else 0
        pts += v; avail += 14; notes.append({"name": "건축물 노후도", "pts": v, "max": 14, "basis": f"사용승인 {age}년 경과"})
    else:
        notes.append({"name": "건축물 노후도", "pts": None, "max": 14, "basis": f"사용승인 연도 {1900}~{current_year} 입력 필요" if yr else "자료 없음"})
    dens = p.get("density")
    if dens in ("낮음", "보통", "높음"):
        v = {"낮음": 0, "보통": 5, "높음": 10}[dens]
        pts += v; avail += 10; notes.append({"name": "인접 건물 밀집도", "pts": v, "max": 10, "basis": f"주변 밀집도 {dens}"})
    else:
        notes.append({"name": "인접 건물 밀집도", "pts": None, "max": 10, "basis": "자료 없음"})
    fire = p.get("fire_use")
    if fire in ("예", "아니오"):
        v = 10 if fire == "예" else 0
        pts += v; avail += 10; notes.append({"name": "화기 취급 업소 입주", "pts": v, "max": 10, "basis": f"화기 취급 {fire}"})
    else:
        notes.append({"name": "화기 취급 업소 입주", "pts": None, "max": 10, "basis": "자료 없음"})
    eq = p.get("equipment")
    if eq in ("모두 있음", "일부", "없음"):
        v = {"모두 있음": 0, "일부": 3, "없음": 6}[eq]
        pts += v; avail += 6; notes.append({"name": "소방시설(스프링클러·소화전)", "pts": v, "max": 6, "basis": f"{eq}"})
    else:
        notes.append({"name": "소방시설(스프링클러·소화전)", "pts": None, "max": 6, "basis": "자료 없음"})
    return {"points": pts, "available_max": avail, "items": notes}


def _grade(pct: float) -> tuple[int, str]:
    for lim, g, lab in ((0.15, 1, "낮음"), (0.30, 2, "다소 낮음"), (0.50, 3, "보통"), (0.70, 4, "높음")):
        if pct < lim:
            return g, lab
    return 5, "매우 높음"


SINGLE_MAX = 30  # 단일 조건 근거는 조합 규칙보다 약하므로 최대 30점만 준다


def _single_place_evidence(place: str, thr: float) -> dict | None:
    """장소 하나만으로: 훈련(2021~2024)과 검증(2025) 모두에서 '그 장소 vs 나머지 장소'의 상대위험도를 구한다."""
    b = data.get()["b"]
    out = {"rows": [], "points": None, "place": place}
    best = None
    for yrs, tag in (((2021, 2022, 2023, 2024), "train"), ((2025,), "test")):
        sub = b[b["dt"].dt.year.isin(yrs)]
        inn, rest = sub[sub["FCLT_PLC_MCLSF_NM"] == place], sub[sub["FCLT_PLC_MCLSF_NM"] != place]
        out[tag] = {}
        for k in ("casualty", "heavy_prop", "large_burn", "long_supp"):
            f = (lambda d: (d["prop"] >= thr)) if k == "heavy_prop" else (lambda d, k=k: d[k].astype(bool))
            a, c = int(f(inn).sum()), int(f(rest).sum())
            out[tag][k] = mining.rr_stats(a, len(inn), c, len(rest)) | {"n": len(inn), "a": a}
    for k in ("casualty", "heavy_prop", "large_burn", "long_supp"):
        tr, te = out["train"][k], out["test"][k]
        if tr["rr"] and te["rr"] and tr["lo"] > 1 and te["lo"] > 1 and te["n"] >= 30:
            rr = min(tr["rr"], te["rr"])
            if best is None or rr > best[0]:
                best = (rr, k)
        out["rows"].append({"outcome": k, "train_rr": tr["rr"], "test_rr": te["rr"], "train_lo": tr["lo"],
                            "test_lo": te["lo"], "n_test": te["n"]})
    if best:
        out["points"] = SINGLE_MAX * min(1.0, math.log(best[0]) / math.log(4))
        out["best"] = {"outcome": best[1], "rr": best[0]}
    else:
        out["points"] = 0.0
        out["best"] = None
    return out


def _floor_stats(g, floors, thr, place):
    """같은 용도에서 지상층수가 비슷한 화재의 피해율(층수는 지도의 건물 속성)."""
    try:
        f = int(floors)
    except (TypeError, ValueError):
        return None
    lo, hi, name = ((1, 1, "1층"), (2, 3, "2~3층"), (4, 5, "4~5층"), (6, 10, "6~10층"), (11, 999, "11층 이상"))[
        0 if f <= 1 else 1 if f <= 3 else 2 if f <= 5 else 3 if f <= 10 else 4]
    fl = pd.to_numeric(g["GRND_NOFL"], errors="coerce")
    d = g[(fl >= lo) & (fl <= hi)]
    n = len(d)
    if n < 30:
        return {"band": name, "n": n, "insufficient": True}
    out = {"band": name, "n": n, "insufficient": False}
    for k in ("casualty", "heavy_prop", "large_burn", "long_supp"):
        v = int((d["prop"] >= thr).sum()) if k == "heavy_prop" else int(d[k].sum())
        out[k] = {"rate": v / n, "lo": _wilson(v, n)[0], "hi": _wilson(v, n)[1]}
    return out


# 화재 급수(소방 분류): 최초 착화물로 가른다. 자료에 없는 D급(금속)은 만들지 않는다.
FIRE_CLASS = {
    "K": ("K급(주방·식용유·식품)", {"식품"}),
    "E": ("E급(가스)", {"가연성가스"}),
    "B": ("B급(유류·위험물)", {"위험물등"}),
    "C": ("C급(전기)", {"전기,전자"}),
    "A": ("A급(일반 가연물)", {"종이,목재,건초등", "합성수지", "쓰레기류", "침구,직물류", "가구", "간판,차양막등"}),
}
CLASS_ORDER = ["A", "B", "C", "E", "K"]
SCALES = (("소규모", "소실면적 10㎡ 미만"), ("중규모", "10㎡ 이상 100㎡ 미만"), ("대규모", "100㎡ 이상"))


def _mix(df) -> dict | None:
    """같은 범위 화재를 급수(A·B·C·E·K, 원그래프용)와 규모(소·중·대)로 나눈다."""
    n = len(df)
    if n == 0:
        return None
    area = pd.to_numeric(df["SO_AREA"], errors="coerce").fillna(0)
    big = (area >= 100).to_numpy()
    mid = ((area >= 10) & (area < 100)).to_numpy()
    small = (area < 10).to_numpy()
    scale = []
    for (name, desc), m in zip(SCALES, (small, mid, big)):
        k = int(m.sum()); lo, hi = _wilson(k, n)
        scale.append({"name": name, "desc": desc, "n": k, "share": k / n, "lo": lo, "hi": hi})
    obj = df["FRST_IGOBJ_LCLSF_NM"].astype(str).str.strip()
    cas = df["casualty"].to_numpy().astype(bool)
    classes, nk = [], 0
    for key in CLASS_ORDER:
        name, members = FIRE_CLASS[key]
        m = obj.isin(members).to_numpy()
        k = int(m.sum()); nk += k
        classes.append({"letter": key, "name": name, "n": k, "casualty_rate": float(cas[m].mean()) if k else None,
                        "scale": [float(x[m].mean()) if k else None for x in (small, mid, big)]})
    for c in classes:
        c["share"] = c["n"] / nk if nk else 0.0
        c["big_rate"] = c["scale"][2]
    return {"n": n, "n_classified": nk, "unclassified_share": 1 - nk / n, "scale": scale,
            "classes": [c for c in classes if c["n"] > 0]}


def build(p: dict) -> dict:
    s = data.get()
    b = s["b"][s["b"]["year"] >= 2021]  # 건축·구조물 2021~2025(2020년은 규칙 탐색·표기 범위 밖)
    book = rule_book()
    thr = book.get("prop_threshold_krw_thousand", 0.0)
    items, known = _item_set(p)
    place = p.get("place") or None

    # 1) 유사 용도 화재 통계 (2021~2025)
    base = b
    g = b[b["FCLT_PLC_MCLSF_NM"] == place] if place else b

    def rates(df):
        n = len(df)
        if n == 0:
            return None
        k = {"casualty": int(df["casualty"].sum()), "heavy_prop": int((df["prop"] >= thr).sum()),
             "large_burn": int(df["large_burn"].sum()), "long_supp": int(df["long_supp"].sum())}
        return {"n": n, **{key: {"k": v, "rate": v / n, "lo": _wilson(v, n)[0], "hi": _wilson(v, n)[1]}
                           for key, v in k.items()}}

    similar = rates(g)
    national = rates(base)
    causes = []
    if len(g):
        c = g["IGTN_DMNT_LCLSF_NM"].str.strip()
        c = c[~(c.isin(data.SKIP) | c.str.startswith("미상"))].value_counts()
        causes = [{"name": k, "share": float(v / c.sum()), "n": int(v)} for k, v in c.head(5).items()]
    hours = []
    if len(g):
        hb = g["dt"].dt.hour.map(data._timeband).value_counts(normalize=True)
        hours = [{"name": k, "share": float(v)} for k, v in hb.sort_index().items()]

    # 2) 확대 위험: 같은 장소·구조 화재의 대규모 소실 비율
    spread = None
    if place and p.get("struct"):
        gg = g[g["BLDG_STRCTR_NM"] == p["struct"]]
    else:
        gg = g if place else None
    if gg is not None and len(gg):
        n = len(gg); k = int(gg["large_burn"].sum()); lo, hi = _wilson(k, n)
        spread = {"n": n, "k": k, "rate": k / n, "lo": lo, "hi": hi, "defined": data.OUTCOMES["large_burn"],
                  "verdict": "판정 보류(표본 30건 미만)" if n < 30 else
                  ("전체보다 높음" if lo > national["large_burn"]["rate"] else
                   "전체보다 낮음" if hi < national["large_burn"]["rate"] else "전체와 차이 불분명"),
                  "scope": f"{place} · {p['struct']}" if p.get("struct") else f"{place}"}

    # 3) 규칙 매칭
    matched, partial = [], []
    for r in book.get("rules", []):
        a, c = r["items"]
        ina, inc = a in items, c in items
        t = r["test"]
        row = {"items": r["items"], "outcome": r["outcome"], "outcome_label": data.OUTCOMES[r["outcome"]],
               "ratio": r["ratio"], "train_rr": r["train_rr"], "train_total": r["train_total"],
               "test_status": t["status"], "test_rr": t["rr"], "test_n": t["n_with"],
               "test_status_bonferroni": t["status_bonferroni"],
               "test_rate_with": t["rate_with"], "test_rate_without": t["rate_without"],
               "within": r.get("within")}
        if ina and inc:
            matched.append(row)
        elif (ina or inc):
            other = c if ina else a
            if data.get()["group_of"][data.get()["vocab"][other]] not in KNOWN_GROUPS:
                row["needs"] = other
                partial.append(row)
    matched.sort(key=lambda r: -(min(r["train_rr"] or 0, r["test_rr"] or 0)))
    partial.sort(key=lambda r: -(min(r["train_rr"] or 0, r["test_rr"] or 0)))

    # 3b) 단일 조건 근거(조합을 만들 수 없을 때의 보조 근거: 장소 하나가 피해와 연결되는지 연도 분리로 확인)
    single = _single_place_evidence(place, thr) if place else None
    floor_stat = _floor_stats(g, p.get("floors"), thr, place) if place else None

    # 4) 근거 점수
    evid_pts, evid_state, evid_rule = 0.0, "", None
    usable = [r for r in matched if r["outcome"] == "heavy_prop" and r["test_status_bonferroni"] == "재현"]
    if len(known) < 2 and single and single.get("points") is not None:
        evid_pts, evid_state = single["points"], "단일 조건"
    elif len(known) < 2:
        evid_state = "자료 부족"  # 조합을 만들 조건이 2개 미만
    elif not usable:
        evid_state = "매칭 없음" if matched == [] else "검증 미통과"
    else:
        best = max(usable, key=lambda r: min(r["train_rr"] or 0, r["test_rr"] or 0))
        rr = min(best["train_rr"] or 1, best["test_rr"] or 1)
        evid_pts = 60 * min(1.0, math.log(rr) / math.log(8)) if rr > 1 else 0.0
        evid_state, evid_rule = "산출", best

    phys = _physical(p)
    missing = [item["name"] for item in phys["items"] if item["pts"] is None]
    evidence_ready = evid_rule is not None
    if evidence_ready and not missing:
        total = evid_pts + phys["points"]
        pct = total / 100
        gd, lab = _grade(pct)
        priority = {"grade": gd, "label": lab, "percent": round(pct, 3), "total": round(total, 1), "available_max": 100}
    else:
        priority = {"grade": None, "label": "판정 보류", "percent": None, "total": None, "available_max": None}
    priority.update({
        "missing_physical": missing,
        "evidence_ready": evidence_ready,
        "evidence_needed": None if evidence_ready else (
            "장소·구조·시간대 등 아는 조건을 두 가지 이상 선택해 주세요." if len(known) < 2 else
            "입력한 조합과 일치하는 대형 재산피해 규칙 중 2025년 본페로니 보정을 통과한 규칙이 없습니다."
        ),
    })
    # 5) 점검 항목
    checks, seen = [], set()
    cand_items = list(items)
    for r in (matched + partial)[:12]:
        cand_items += r["items"]
    if causes:
        cand_items.append(f"요인:{causes[0]['name']}")
    for it in cand_items:
        if it in CHECKS and it not in seen:
            seen.add(it); checks.append({"item": it, "check": CHECKS[it][0], "category": CHECKS[it][1]})
    return {
        "input": p, "known_conditions": known, "item_set": sorted(items),
        "similar": similar, "national": national, "top_causes": causes, "time_share": hours,
        "spread": spread, "mix": _mix(gg if (place and p.get("struct") and gg is not None and len(gg) >= 100) else g),
        "mix_scope": (f"{place} · {p['struct']}" if (place and p.get("struct") and gg is not None and len(gg) >= 100) else (place or "전체 장소")),
        "single": single, "floor_stat": floor_stat, "matched_rules": matched[:15], "conditional_rules": partial[:10],
        "evidence": {"state": evid_state, "points": round(evid_pts, 1), "max": SINGLE_MAX if evid_state == "단일 조건" else 60,
                     "rule": evid_rule, "formula": ("30 × min(1, ln(상대위험도)/ln(4)) · 장소 하나만 아는 경우의 약한 근거(훈련·검증 모두 신뢰구간 하한 > 1인 결과 중 낮은 값)" if evid_state == "단일 조건" else "60 × min(1, ln(상대위험도)/ln(8)) · 훈련·검증 중 낮은 값 사용")},
        "physical": phys,
        "priority": priority,
        "checks": checks,
        "validation_basis": {"train_years": book.get("train_years"), "test_year": book.get("test_year"),
                             "prop_threshold": thr},
        "caveats": [
            "이 지표는 연구팀이 정한 점검 우선순위이며 공식 화재안전 진단 등급이 아닙니다.",
            "공식 진단의 A(우수)와 달리 이 지표는 높을수록 점검이 먼저 필요함을 뜻합니다.",
            "규칙은 사건 기록의 조건 동시 출현에 근거하며 개별 건물의 화재 이력과 연결된 것이 아닙니다.",
        ],
    }
