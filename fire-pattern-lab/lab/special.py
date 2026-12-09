"""시설별 화재여건(워터파크·찜질방 같은 특수 시설)과 산불(임야 화재)·자연발생 화재 분석."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from . import data, mining
from .report import FIRE_CLASS, CLASS_ORDER, _mix

PLACE_LCLSF_HINT = {"숙박시설", "위락시설", "운동시설", "오락시설", "건강시설", "공연장", "관람장", "전시장",
                    "판매시설", "노유자시설", "의료시설", "종교시설", "청소년시설", "일상서비스", "음식점"}
# 사용자가 찾는 이름과 화재 자료 분류의 대응(자료에 없는 이름은 가까운 분류로 안내한다)
ALIAS = {"워터파크": ["수영장", "목욕장(사우나, 찜질방)", "기타 위락시설", "기타 운동시설"],
         "물놀이": ["수영장", "목욕장(사우나, 찜질방)"], "찜질방": ["목욕장(사우나, 찜질방)"],
         "사우나": ["목욕장(사우나, 찜질방)"], "스키장": ["기타 운동시설", "스케이트장"],
         "놀이공원": ["기타 위락시설", "기타 오락시설"], "테마파크": ["기타 위락시설"]}


def _wil(k, n):
    return mining._wilson(k, n)


def _b():
    b = data.get()["b"]
    return b[b["year"] >= 2021]  # 건축·구조물 2021~2025


def facility_list(q: str = "") -> dict:
    b = _b()
    g = b.groupby(["FCLT_PLC_MCLSF_NM", "FCLT_PLC_SCLSF_NM"]).size().reset_index(name="n")
    g = g[(g["FCLT_PLC_SCLSF_NM"].astype(str).str.strip() != "") & (g["FCLT_PLC_MCLSF_NM"].astype(str).str.strip() != "")]
    q = (q or "").strip()
    hint = None
    if q:
        names = ALIAS.get(q, [])
        m = g["FCLT_PLC_SCLSF_NM"].str.contains(q, regex=False) | g["FCLT_PLC_MCLSF_NM"].str.contains(q, regex=False) \
            | g["FCLT_PLC_SCLSF_NM"].isin(names)
        if q in ALIAS:
            hint = f"'{q}'는 화재 자료의 별도 분류가 아니라서 가까운 분류({', '.join(names)})를 보여줍니다. 실제 워터파크 한 곳의 화재와 같지 않습니다."
        elif not m.any():
            hint = f"'{q}'에 해당하는 분류가 화재 자료에 없습니다."
        g = g[m]
    g = g.sort_values("n", ascending=False).head(60)
    return {"items": [{"m": r.FCLT_PLC_MCLSF_NM, "s": r.FCLT_PLC_SCLSF_NM, "n": int(r.n)} for r in g.itertuples()],
            "hint": hint}


def facility_profile(m: str, s: str) -> dict:
    b = _b()
    d = b[(b["FCLT_PLC_MCLSF_NM"] == m) & (b["FCLT_PLC_SCLSF_NM"] == s)]
    n = len(d)
    if n == 0:
        return {"error": "해당 분류의 화재가 없습니다."}
    nat = b
    thr = data.prop_p95(data.subset(range(2021, 2025), "전체"))

    def rates(x):
        k = {"casualty": int(x["casualty"].sum()), "heavy_prop": int((x["prop"] >= thr).sum()),
             "large_burn": int(x["large_burn"].sum()), "long_supp": int(x["long_supp"].sum())}
        return {key: {"k": v, "rate": v / len(x), "lo": _wil(v, len(x))[0], "hi": _wil(v, len(x))[1]} for key, v in k.items()}

    r, rn = rates(d), rates(nat)
    out_rates = {}
    for key in r:
        out_rates[key] = {**r[key], "national": rn[key]["rate"],
                          "verdict": "표본 적음(30건 미만)" if n < 30 else
                          ("전체보다 높음" if r[key]["lo"] > rn[key]["rate"] else
                           "전체보다 낮음" if r[key]["hi"] < rn[key]["rate"] else "전체와 차이 불분명")}
    c = d["IGTN_DMNT_LCLSF_NM"].astype(str).str.strip()
    c = c[~c.str.startswith("미상") & ~c.isin(["", "nan"])].value_counts().head(5)
    hrs = d["dt"].dt.hour.map(data._timeband).value_counts(normalize=True).sort_index()
    mon = d["dt"].dt.month.value_counts().sort_index()
    yr = d["dt"].dt.year.value_counts().sort_index()
    st = d["BLDG_STRCTR_NM"].astype(str).str.strip()
    st = st[~st.isin(["", "nan", "미상"])].value_counts().head(4)
    fl = pd.to_numeric(d["GRND_NOFL"], errors="coerce")
    return {"m": m, "s": s, "n": n, "rates": out_rates, "mix": _mix(d),
            "causes": [{"name": k, "share": float(v / c.sum()), "n": int(v)} for k, v in c.items()],
            "time_share": [{"name": k, "share": float(v)} for k, v in hrs.items()],
            "months": [int(mon.get(i, 0)) for i in range(1, 13)],
            "years": {int(k): int(v) for k, v in yr.items()},
            "structs": [{"name": k, "n": int(v)} for k, v in st.items()],
            "median_floors": None if fl.dropna().empty else float(fl.median()),
            "median_prop": float(d["prop"].median()) if d["prop"].notna().any() else None,
            "note": "건축·구조물 화재 중 장소 소분류가 같은 화재의 통계입니다. 시설 한 곳의 위험도를 뜻하지 않습니다."
                    + (" 표본이 30건 미만이라 비율은 참고용입니다." if n < 30 else "")}


def wildfire() -> dict:
    a = data.get()["all"]
    f = a[a["FIRE_TYPE_NM"] == "임야"].copy()
    n = len(f)
    hum = pd.to_numeric(f["HR_UNIT_HUM"], errors="coerce")
    hum = hum.where((hum >= 0) & (hum <= 100))
    ws = f["HR_UNIT_WSPD_INFO"].astype(str)
    windy = ws.isin(["5~8 m/s", "9~12 m/s", "13~17 m/s", "18 m/s 이상"])
    dry = hum < 35
    f["dry"], f["windy"] = dry.fillna(False), windy
    sup = f["supp_min"]
    f["long"] = sup >= data.LONG_SUPP_MIN
    f["cas"] = f["casualty"]
    cas = f["cas"]

    def rate(m):
        k = int(m.sum()); lo, hi = _wil(k, len(m))
        return {"k": k, "n": len(m), "rate": k / len(m) if len(m) else None, "lo": lo, "hi": hi}

    weather = []
    for name, m in (("건조(습도 35% 미만) + 바람 5m/s 이상", f["dry"] & f["windy"]), ("건조만", f["dry"] & ~f["windy"]),
                    ("바람만", ~f["dry"] & f["windy"]), ("그 외", ~f["dry"] & ~f["windy"])):
        sub = f[m]
        weather.append({"name": name, "n": int(m.sum()), "long": rate(sub["long"]) if len(sub) else None,
                        "casualty": rate(sub["cas"]) if len(sub) else None})
    # 연도 분리 확인: 2020~2023 vs 2024~2025에서 '건조+강풍'이 장기 진화와 이어졌는가
    split = {}
    for tag, yrs in (("train", (2020, 2021, 2022, 2023)), ("test", (2024, 2025))):
        sub = f[f["year"].isin(yrs)]
        m = sub["dry"] & sub["windy"]
        s1 = rate(sub.loc[m, "long"]) if m.any() else None
        a1, n1 = (s1["k"], s1["n"]) if s1 else (0, 0)
        c0, n0 = int(sub.loc[~m, "long"].sum()), int((~m).sum())
        split[tag] = {"years": [min(yrs), max(yrs)], **mining.rr_stats(a1, n1, c0, n0), "n_with": n1, "a_with": a1}
    cause = f["IGTN_DMNT_SCLSF_NM"].astype(str).str.strip().value_counts()
    cause = cause[~cause.index.isin(["미상", "nan"])].head(8)
    place = f["FCLT_PLC_SCLSF_NM"].astype(str).str.strip().value_counts().head(8)
    sido = f["sido"].value_counts().head(10)
    mon = f["dt"].dt.month.value_counts().sort_index()
    yr = f["year"].value_counts().sort_index()
    # 자연발생: 발화요인 '자연적인 요인'(건축·구조물 포함 전체 화재)
    nat = a[a["IGTN_DMNT_LCLSF_NM"].astype(str).str.strip() == "자연적인 요인"]
    nat_sub = nat["IGTN_DMNT_SCLSF_NM"].astype(str).str.strip().value_counts().head(6)
    nat_type = nat["FIRE_TYPE_NM"].value_counts()
    other_types = {}
    for t, g in a.groupby("FIRE_TYPE_NM"):
        other_types[t] = {"n": int(len(g)), "casualty": float(g["casualty"].mean())}
    area_known = int(f["so_area"].notna().sum())
    return {
        "n": n, "n_all": int(len(a)), "share": n / len(a), "years": [int(a["year"].min()), int(a["year"].max())],
        "casualty": rate(cas), "deaths": int(f["dth"].sum()), "injured": int(f["inj"].sum()),
        "median_supp_min": float(sup.median()), "long": rate(f["long"]),
        "by_year": {int(k): int(v) for k, v in yr.items()}, "by_month": [int(mon.get(i, 0)) for i in range(1, 13)],
        "causes": [{"name": k, "n": int(v), "share": float(v / n)} for k, v in cause.items()],
        "places": [{"name": k, "n": int(v)} for k, v in place.items()],
        "sido": [{"name": k, "n": int(v)} for k, v in sido.items()],
        "weather": weather, "split": split,
        "natural": {"n": int(len(nat)), "share": float(len(nat) / len(a)),
                    "by_type": {k: int(v) for k, v in nat_type.items()},
                    "sub": [{"name": k, "n": int(v)} for k, v in nat_sub.items()]},
        "types": other_types, "area_known": area_known,
        "notes": ["소방청 화재현황의 '임야' 유형(신고·출동 기록)입니다. 산림청 산불 통계(피해 면적 ha)와 기준이 달라 건수가 다릅니다.",
                  f"임야 화재 중 소실면적이 기록된 것은 {area_known}건뿐이라 '대형 산불' 규모는 이 자료로 가를 수 없습니다. 대신 진화에 60분 이상 걸린 비율을 규모의 대리 지표로 썼습니다.",
                  "습도 값이 0~100 범위를 벗어난 기록은 결측으로 처리했습니다.",
                  "자연적 요인(낙뢰·자연발화 등)은 건수가 매우 적고, 임야 화재의 대부분은 부주의(쓰레기·논밭두렁 소각, 담배꽁초)입니다."],
    }
