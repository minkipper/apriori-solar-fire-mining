"""패턴 연구실의 분석 4종(복합 패턴·지역 차이·인명/재산 피해 연관·희귀 고피해 사례)과 지도용 요약."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from . import data, mining


def _years(y):
    return list(range(2021, 2026)) if y in (None, "전체", 0) else [int(y)]


def _annual_region_names(frame, year: int):
    """Map totals use the same year-end Gunwi affiliation as the boundary display."""
    gunwi = "대구광역시" if year >= 2023 else "경상북도"
    return frame["sido"].where(frame["sgg"] != "군위군", gunwi)


def national_summary(year: int) -> dict:
    s = data.get()
    a = s["all"]
    y = a[a["year"] == year]
    y = y.assign(sido=_annual_region_names(y, year))
    by = y.groupby("sido").agg(fires=("sido", "size"), dth=("dth", "sum"), inj=("inj", "sum")).reset_index()
    by = by[by["sido"] != "미상"].sort_values("fires", ascending=False)
    return {
        "year": year, "fires": int(len(y)), "deaths": int(y["dth"].sum()), "injured": int(y["inj"].sum()),
        "building_fires": int((y["FIRE_TYPE_NM"] == "건축,구조물").sum()),
        "sido": [{"name": r.sido, "fires": int(r.fires), "deaths": int(r.dth), "injured": int(r.inj)}
                 for r in by.itertuples()],
        "note": "소방청 화재현황 건 단위 원자료(전체 화재 유형) 집계. 건물 분석은 '건축,구조물' 유형만 사용한다.",
    }


def region_detail(year: int, sido: str) -> dict:
    s = data.get()
    a = s["all"]
    annual = a[a["year"] == year]
    y = annual[_annual_region_names(annual, year) == sido]
    sgg = (y.groupby("sgg").size().sort_values(ascending=False).head(15))
    yb = y[y["FIRE_TYPE_NM"] == "건축,구조물"]
    top_place = yb["FCLT_PLC_MCLSF_NM"].replace("", np.nan).dropna().value_counts().head(6)
    top_cause = yb["IGTN_DMNT_LCLSF_NM"].replace("", np.nan).dropna()
    top_cause = top_cause[~top_cause.str.startswith("미상")].value_counts().head(5)
    return {
        "year": year, "sido": sido, "fires": int(len(y)), "deaths": int(y["dth"].sum()),
        "injured": int(y["inj"].sum()), "building_fires": int(len(yb)),
        "sgg": [{"name": k, "fires": int(v)} for k, v in sgg.items()],
        "places": [{"name": k, "fires": int(v)} for k, v in top_place.items()],
        "causes": [{"name": k, "fires": int(v)} for k, v in top_cause.items()],
    }


def _rate_row(name, g, thr):
    n = len(g)
    heavy = int((g["prop"] >= thr).sum())
    cas = int(g["casualty"].sum())
    burn = int(g["large_burn"].sum())
    lo, hi = mining._wilson(heavy, n)
    return {"name": name, "n": n, "casualty": cas, "casualty_rate": cas / n if n else None,
            "heavy": heavy, "heavy_rate": heavy / n if n else None, "heavy_lo": lo, "heavy_hi": hi,
            "burn": burn, "burn_rate": burn / n if n else None}


def a_patterns(years, place, outcome, min_support, features, n_buckets=1024, top=30, sido=None) -> dict:
    """복합 패턴 탐색: 선택 기간 전체에서 PCY로 빈발 쌍을 찾고 결과별 연관 배수를 계산한다."""
    rows = data.subset(years, place, sido)
    if len(rows) < 200:
        return {"error": f"선택한 범위의 화재 건수({len(rows)}건)가 너무 적어 패턴을 찾지 않았습니다. 지역이나 장소 범위를 넓혀 주세요."}
    thr = data.prop_p95(rows)
    ex = mining.extract_rules(rows, features, min_support, n_buckets, [outcome], thr)
    return {"kind": "patterns", "outcome": outcome, "outcome_label": data.OUTCOMES[outcome],
            "n": len(rows), "prop_threshold": thr, "mined": ex["mined"], "criteria": mining.CRITERIA,
            "n_rules": len(ex["rules"]), "rules": ex["rules"][:top], "all_rules": ex["rules"]}


def a_regional(years, place, outcome) -> dict:
    """지역 차이: 시도별 결과 발생률(전국 기준금액 고정)과 95% 신뢰구간."""
    rows = data.subset(years, place)
    b = data.get()["b"].iloc[rows]
    thr = data.prop_p95(rows)
    rate_col = {"casualty": "casualty", "large_burn": "large_burn", "long_supp": "long_supp"}
    out = []
    for sido, g in b.groupby("sido"):
        if sido == "미상" or len(g) < 30:
            continue
        flag = (g["prop"] >= thr) if outcome == "heavy_prop" else g[rate_col[outcome]]
        k, n = int(flag.fillna(False).sum()), len(g)
        lo, hi = mining._wilson(k, n)
        out.append({"sido": sido, "n": n, "k": k, "rate": k / n, "lo": lo, "hi": hi})
    out.sort(key=lambda r: -r["rate"])
    tot_k = sum(r["k"] for r in out)
    tot_n = sum(r["n"] for r in out)
    return {"kind": "regional", "outcome": outcome, "outcome_label": data.OUTCOMES[outcome],
            "national_rate": tot_k / tot_n if tot_n else None, "rows": out, "prop_threshold": thr}


def a_linkage(years, place, sido=None) -> dict:
    """인명·재산피해 연관성: 두 피해의 동시 발생 정도와 발화요인·열원별 피해율."""
    rows = data.subset(years, place, sido)
    b = data.get()["b"].iloc[rows]
    thr = data.prop_p95(rows)
    c = b["casualty"].to_numpy()
    h = (b["prop"] >= thr).fillna(False).to_numpy()
    n11, n10, n01, n00 = int((c & h).sum()), int((c & ~h).sum()), int((~c & h).sum()), int((~c & ~h).sum())
    N = len(b)
    den = math.sqrt((n11 + n10) * (n01 + n00) * (n11 + n01) * (n10 + n00))
    phi = (n11 * n00 - n10 * n01) / den if den else None
    rr = mining.rr_stats(n11, n11 + n01, n10, n10 + n00)
    # 피해 결과 두 가지가 같이 나타나는 비율
    def table(col):
        rows_ = []
        v = b[col].str.strip()
        v = v.where(~(v.isin(data.SKIP) | v.str.startswith("미상")))
        for name, g in b.groupby(v):
            if len(g) < 100:
                continue
            r = _rate_row(name, g, thr)
            rows_.append(r)
        rows_.sort(key=lambda r: -(r["heavy_rate"] or 0))
        return rows_
    return {"kind": "linkage", "n": N, "prop_threshold": thr,
            "table2x2": {"both": n11, "casualty_only": n10, "heavy_only": n01, "neither": n00},
            "phi": phi, "rr_heavy_given_casualty": rr,
            "by_cause": table("IGTN_DMNT_LCLSF_NM"), "by_heat": table("IGTN_HTSRC_NM")}


def a_rare(years, place, top=50, min_support=0.005, sido=None) -> dict:
    """희귀 고피해 사례: 최상위 1% 재산피해 화재와, 지지도 기준 때문에 버려지는 조건 조합의 비율."""
    rows = data.subset(years, place, sido)
    b = data.get()["b"].iloc[rows]
    p99 = float(b["prop"].dropna().quantile(0.99))
    top_df = b[b["prop"] >= p99].copy()
    # 장소+구조 조합의 지지도가 min_support 미만이면 빈발 패턴 탐색에서 버려지는 사례
    key = b["FCLT_PLC_MCLSF_NM"] + "|" + b["BLDG_STRCTR_NM"]
    sup = key.map(key.value_counts() / len(b))
    top_df["support_"] = sup.loc[top_df.index]
    discarded = float((top_df["support_"] < min_support).mean()) if len(top_df) else None
    cases = top_df.sort_values("prop", ascending=False).head(top)
    return {"kind": "rare", "n": len(b), "p99_krw_thousand": p99, "n_top": int(len(top_df)),
            "min_support": min_support, "discarded_share": discarded,
            "cases": [{
                "year": int(r.year), "sido": r.sido, "sgg": r.sgg, "place": r.FCLT_PLC_MCLSF_NM,
                "struct": r.BLDG_STRCTR_NM, "cause": r.IGTN_DMNT_LCLSF_NM, "first": r.FRST_IGOBJ_LCLSF_NM,
                "prop": float(r.prop), "deaths": int(r.dth), "injured": int(r.inj),
                "so_area": None if pd.isna(r.so_area) else float(r.so_area),
                "support": float(r.support_)} for r in cases.itertuples()]}


# ----- CSV 변환 -----
def to_csv_rows(result: dict) -> tuple[list[str], list[list]]:
    k = result.get("kind")
    if k == "patterns":
        head = ["조건1", "조건2", "결과", "전체건수", "결과건수", "연관배수", "상대위험도(훈련)"]
        rows = [[r["items"][0], r["items"][1], result["outcome_label"], r["train_total"], r["train_outcome"],
                 r["ratio"], None if r["train_rr"] is None else round(r["train_rr"], 3)]
                for r in result["all_rules"]]
        return head, rows
    if k == "regional":
        return (["시도", "건수", "결과건수", "발생률", "95%하한", "95%상한"],
                [[r["sido"], r["n"], r["k"], round(r["rate"], 4), round(r["lo"], 4), round(r["hi"], 4)]
                 for r in result["rows"]])
    if k == "linkage":
        head = ["구분", "항목", "건수", "인명피해율", "대형재산피해율", "대규모소실율"]
        rows = []
        for lab, key in (("발화요인", "by_cause"), ("발화열원", "by_heat")):
            for r in result[key]:
                rows.append([lab, r["name"], r["n"], round(r["casualty_rate"], 4), round(r["heavy_rate"], 4),
                             round(r["burn_rate"], 4)])
        return head, rows
    if k == "rare":
        head = ["연도", "시도", "시군구", "장소", "구조", "발화요인", "최초착화물", "재산피해(천원)", "사망", "부상",
                "소실면적(㎡)", "장소·구조 조합 지지도"]
        return head, [[c["year"], c["sido"], c["sgg"], c["place"], c["struct"], c["cause"], c["first"], c["prop"],
                       c["deaths"], c["injured"], c["so_area"], round(c["support"], 5)] for c in result["cases"]]
    if k == "validate":
        head = ["조건1", "조건2", "결과", "훈련 전체건수", "훈련 연관배수", "훈련 interest(교재 정의)", "훈련 상대위험도", "검증 해당건수", "검증 결과건수",
                "검증 해당 피해율", "검증 비해당 피해율", "검증 상대위험도", "하한95", "상한95", "p값", "판정", "판정(본페로니)", "같은 장소 안 해당건수", "같은 장소 안 해당 피해율", "같은 장소 안 비해당 피해율", "같은 장소 안 상대위험도", "같은 장소 안 판정"]
        rows = []
        for r in result["rules"]:
            t = r["test"]
            f = lambda x: None if x is None else round(x, 4)
            rows.append([r["items"][0], r["items"][1], data.OUTCOMES[r["outcome"]], r["train_total"], r["ratio"], f(r.get("interest")),
                         f(r["train_rr"]), t["n_with"], t["a_with"], f(t["rate_with"]), f(t["rate_without"]),
                         f(t["rr"]), f(t["lo"]), f(t["hi"]), t["p"], t["status"], t["status_bonferroni"]]
                        + ([w["n_with"], f(w["rate_with"]), f(w["rate_without"]), f(w["rr"]), w["status"]] if (w := r.get("within")) else [None] * 5))
        return head, rows
    return [], []
