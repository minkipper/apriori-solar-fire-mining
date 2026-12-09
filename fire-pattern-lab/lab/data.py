"""소방청 화재현황 CSV 로딩, 변수 정리, 장바구니(아이템) 행렬 구성."""
from __future__ import annotations

import threading
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "data" / "소방청_화재현황_2020_2025.csv.gz"

SIDO_FIX = {"강원도": "강원특별자치도", "전라북도": "전북특별자치도", "": "미상"}
SKIP = {"", "미상", "해당없음", "기타", "NONE", "기타 조", "nan"}
PAD = 32767

# 결과(피해) 정의. 재산피해 기준금액은 규칙을 찾는 기간의 95백분위로 고정한다.
OUTCOMES = {
    "casualty": "인명피해 발생(사망·부상 1명 이상)",
    "heavy_prop": "대형 재산피해(기준 기간 95백분위 이상)",
    "large_burn": "대규모 소실(소실면적 100㎡ 이상) — 확대 위험의 대리 지표",
    "long_supp": "장기 진화(초진~완진 60분 이상)",
}
BURN_AREA_M2 = 100.0
LONG_SUPP_MIN = 60.0

GROUP_PREFIX = {
    "장소": "place", "계절": "season", "시간대": "timeband", "구조": "struct",
    "요인": "cause", "열원": "heat", "착화물": "first", "확대물": "spread_obj",
    "층": "floor", "바람": "wind", "습도": "humid",
}
BASIC_GROUPS = ("장소", "계절", "시간대")
FULL_GROUPS = tuple(GROUP_PREFIX)

_lock = threading.Lock()
_store: dict = {}


def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s, errors="coerce")


def _season(m: int) -> str:
    return {12: "겨울", 1: "겨울", 2: "겨울", 3: "봄", 4: "봄", 5: "봄",
            6: "여름", 7: "여름", 8: "여름"}.get(m, "가을")


def _timeband(h: int) -> str:
    if h < 6:
        return "심야(00-06)"
    if h < 12:
        return "오전(06-12)"
    if h < 18:
        return "오후(12-18)"
    return "저녁(18-24)"


def load_raw() -> pd.DataFrame:
    return pd.read_csv(DATA_PATH, dtype=str, keep_default_na=False)


def _prepare(raw: pd.DataFrame) -> pd.DataFrame:
    d = raw.copy()
    d["dt"] = pd.to_datetime(d["RCPT_DT"], format="%Y%m%d%H%M%S", errors="coerce")
    d = d[d["dt"].notna()].copy()
    d["year"] = d["dt"].dt.year.astype(int)
    d["sido"] = d["CTPV_NM"].replace(SIDO_FIX)
    d["sgg"] = d["SGG_NM"].replace({"": "미상"})
    d["dth"] = _num(d["DTH_CNT"]).fillna(0)
    d["inj"] = _num(d["INJPSN_CNT"]).fillna(0)
    d["prop"] = _num(d["PRPT_DAM_AMT"])  # 단위: 천원
    d["so_area"] = _num(d["SO_AREA"])
    a = pd.to_datetime(d["BGNN_POTFR_DT"], format="%Y%m%d%H%M%S", errors="coerce")
    b = pd.to_datetime(d["PRFECT_POTFR_DT"], format="%Y%m%d%H%M%S", errors="coerce")
    d["supp_min"] = (b - a).dt.total_seconds() / 60.0
    d["casualty"] = (d["dth"] + d["inj"]) > 0
    d["large_burn"] = d["so_area"] >= BURN_AREA_M2
    d["long_supp"] = d["supp_min"] >= LONG_SUPP_MIN
    return d


def _items(b: pd.DataFrame) -> pd.DataFrame:
    """건축·구조물 화재 한 건을 장바구니로 바꾸기 위한 항목 열을 만든다. 값이 없으면 None."""
    o = pd.DataFrame(index=b.index)

    def clean(col, prefix):
        v = b[col].str.strip()
        v = v.where(~(v.isin(SKIP) | v.str.startswith("미상")))
        return v.map(lambda x: f"{prefix}:{x}" if isinstance(x, str) else None)

    o["place"] = clean("FCLT_PLC_MCLSF_NM", "장소")
    o["season"] = b["dt"].dt.month.map(lambda m: f"계절:{_season(m)}")
    o["timeband"] = b["dt"].dt.hour.map(lambda h: f"시간대:{_timeband(h)}")
    o["struct"] = clean("BLDG_STRCTR_NM", "구조")
    o["cause"] = clean("IGTN_DMNT_LCLSF_NM", "요인")
    o["heat"] = clean("IGTN_HTSRC_NM", "열원")
    o["first"] = clean("FRST_IGOBJ_LCLSF_NM", "착화물")
    o["spread_obj"] = clean("CMBS_EXPOBJ_LCLSF_NM", "확대물")
    fl = _num(b["IGTN_FLR_NM"])
    o["floor"] = fl.map(lambda x: None if pd.isna(x) else
                        ("층:지하" if x < 0 else "층:1층" if x <= 1 else "층:2~5층" if x <= 5 else "층:6층이상"))
    ws = b["HR_UNIT_WSPD_INFO"]
    o["wind"] = ws.map(lambda x: "바람:강풍(9m/s+)" if x in ("9~12 m/s", "13~17 m/s", "18 m/s 이상") else None)
    hum = _num(b["HR_UNIT_HUM"])
    hum = hum.where((hum >= 0) & (hum <= 100))
    o["humid"] = hum.map(lambda x: "습도:건조(35%미만)" if (not pd.isna(x) and x < 35) else None)
    return o


def get() -> dict:
    """전체 자료와 건축·구조물 장바구니를 한 번만 만들어 캐시한다."""
    with _lock:
        if _store:
            return _store
        all_fires = _prepare(load_raw())
        b = all_fires[all_fires["FIRE_TYPE_NM"] == "건축,구조물"].copy().reset_index(drop=True)
        it = _items(b)
        vocab: dict[str, int] = {}
        for col in it.columns:
            for v in sorted(x for x in it[col].dropna().unique()):
                vocab[v] = len(vocab)
        inv = {i: k for k, i in vocab.items()}
        group_of = {i: k.split(":", 1)[0] for i, k in inv.items()}

        def matrix(groups):
            cols = [c for c in it.columns if any(GROUP_PREFIX[g] == c for g in groups)]
            K = len(cols)
            M = np.full((len(b), K), PAD, dtype=np.int32)
            for j, c in enumerate(cols):
                M[:, j] = it[c].map(vocab).fillna(PAD).astype(np.int32).to_numpy()
            M.sort(axis=1)
            return M

        _store.update(
            all=all_fires, b=b, items=it, vocab=vocab, inv=inv, group_of=group_of,
            M_basic=matrix(BASIC_GROUPS), M_full=matrix(FULL_GROUPS),
            places=sorted(b["FCLT_PLC_MCLSF_NM"].replace("", np.nan).dropna().unique().tolist()),
            sidos=sorted(b["sido"].unique().tolist()),
        )
        return _store


def basket_matrix(features: str) -> np.ndarray:
    s = get()
    return s["M_basic"] if features == "basic" else s["M_full"]


def subset(years=None, place: str | None = None, sido: str | None = None) -> np.ndarray:
    """조건에 맞는 건축·구조물 화재의 행 위치(정수 인덱스)를 돌려준다."""
    b = get()["b"]
    m = np.ones(len(b), dtype=bool)
    if years is not None:
        m &= b["year"].isin(list(years)).to_numpy()
    if place and place != "전체":
        m &= (b["FCLT_PLC_MCLSF_NM"] == place).to_numpy()
    if sido and sido != "전체":
        m &= (b["sido"] == sido).to_numpy()
    return np.flatnonzero(m)


def outcome_flags(idx: np.ndarray, prop_threshold: float) -> dict[str, np.ndarray]:
    b = get()["b"].iloc[idx]
    return {
        "casualty": b["casualty"].to_numpy(),
        "heavy_prop": (b["prop"] >= prop_threshold).fillna(False).to_numpy(),
        "large_burn": b["large_burn"].fillna(False).to_numpy(),
        "long_supp": b["long_supp"].fillna(False).to_numpy(),
    }


def prop_p95(idx: np.ndarray) -> float:
    b = get()["b"].iloc[idx]
    return float(b["prop"].dropna().quantile(0.95))
