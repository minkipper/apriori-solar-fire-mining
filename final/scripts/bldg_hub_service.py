"""국토교통부 건축HUB(건축물대장정보 서비스) 표제부 API 연동 및 법정동 단위 영구 캐싱 모듈.

- 브이월드 `bd_mgt_sn` 앞 10자리(`sigunguCd` + `bjdongCd`)를 추출해 법정동 단위로 `getBrTitleInfo` 일괄 조회
- 조회한 법정동은 메모리 LRU + 로컬 디스크(`.json.gz`)에 영구 캐싱하여 재조회 시 지연 0초
- 실측 지붕 재질(`roofCdNm` + `etcRoof` -> PCY 규칙 표준 지붕명), 실측 사용승인일(`useAprDay`),
  실측 주구조(`strctCdNm` + `etcStrct`), 실측 주용도(`mainPurpsCdNm`)를 제공한다.
"""

from __future__ import annotations

import gzip
import json
import os
import re
import sys
import threading
import urllib.parse
import urllib.request
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
IS_FROZEN = getattr(sys, "frozen", False)
BLDG_HUB_URL = "https://apis.data.go.kr/1613000/BldRgstHubService/getBrTitleInfo"
HTTP_HEADERS = {"User-Agent": "FireRiskMapBldgHub/1.0"}

# 구 행정구역 코드 -> 현행 시군구 코드 매핑 (예: 구 충남 연기군 44730 -> 세종시 36110)
OLD_SIGUNGU_REMAP: dict[str, str] = {
    "44730": "36110",
}

_MEM_LOCK = threading.Lock()
_DONG_MEM_CACHE: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()
_DONG_FETCH_LOCKS: dict[tuple[str, str], threading.Lock] = {}
MAX_MEM_DONGS = 128


def _get_cache_dir() -> Path:
    if IS_FROZEN:
        base = Path(sys.executable).resolve().parent / "bldg_hub_cache"
    else:
        base = ROOT_DIR / "data" / "bldg_hub_cache"
    try:
        base.mkdir(parents=True, exist_ok=True)
        return base
    except OSError:
        import tempfile

        fallback = Path(tempfile.gettempdir()) / "fire_risk_bldg_hub_cache"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def load_bldg_hub_key() -> str:
    """시스템 환경변수 또는 외부 .env 파일에서 BLDG_HUB_API_KEY(또는 FIRE_API_KEY)를 읽어온다."""
    from scripts import vworld_service

    env_vals, _ = vworld_service.read_external_env()
    for candidate in (
        os.environ.get("BLDG_HUB_API_KEY"),
        env_vals.get("BLDG_HUB_API_KEY"),
        os.environ.get("FIRE_API_KEY"),
        env_vals.get("FIRE_API_KEY"),
    ):
        cleaned = vworld_service.clean_api_key(candidate)
        if cleaned:
            return cleaned
    return ""


def _classify_roof_text(text: str) -> str | None:
    s = (text or "").strip()
    if not s:
        return None
    if any(k in s for k in ("샌드위치", "판넬", "패널", "조립식")):
        return "샌드위치패널"
    if any(k in s for k in ("스레트", "스레이트", "슬레이트")):
        return "스레트가"
    if "기와" in s or "와가" in s or "와즙" in s:
        return "기와"
    if any(k in s for k in ("콘크리트", "슬라브", "스라브", "라멘", "철근")):
        return "슬라브가"
    return None


def normalize_hub_roof(roof_cd_nm: str, etc_roof: str) -> str | None:
    """건축HUB 지붕코드명·기타지붕 텍스트를 PCY 표준 지붕 분류로 정규화한다.

    공식 지붕코드명(roofCdNm)을 최우선으로 판별하고, 비어 있거나 '기타'일 때만 기타지붕(etcRoof)으로 폴백한다.
    """
    primary = (roof_cd_nm or "").strip()
    if primary and not primary.startswith("기타"):
        hit = _classify_roof_text(primary)
        if hit:
            return hit
    return _classify_roof_text(etc_roof) or _classify_roof_text(f"{primary} {etc_roof or ''}")


def _classify_structure_text(text: str) -> str | None:
    s = (text or "").strip()
    if not s:
        return None
    if any(k in s for k in ("철근콘크리트", "철골철근콘크리트", "프리캐스트", "PC구조", "PC조")):
        return "철근콘크리트조"
    if any(k in s for k in ("경량철골", "조립식", "샌드위치", "판넬", "패널")):
        return "경량철골조(샌드위치패널)"
    if "목조" in s or "목구조" in s or "통나무" in s:
        return "일반목구조"
    if "철골" in s:
        return "일반철골조"
    if any(k in s for k in ("벽돌", "조적", "블록", "시멘트벽돌", "연와")):
        return "벽돌조"
    return None


def normalize_hub_structure(strct_cd_nm: str, etc_strct: str) -> str | None:
    """건축HUB 구조명·기타구조를 표준 주구조로 정규화한다.

    공식 주구조 코드명(strctCdNm)을 최우선으로 판별하고, 비어 있거나 '기타'일 때만 기타구조(etcStrct)로 폴백한다.
    (예: '철근콘크리트구조' + '벽돌치장/옥탑 경량철골' 조합이 벽돌조나 판넬조로 오분류되는 것을 방지)
    """
    primary = (strct_cd_nm or "").strip()
    if primary and not primary.startswith("기타"):
        hit = _classify_structure_text(primary)
        if hit:
            return hit
    return _classify_structure_text(etc_strct) or _classify_structure_text(f"{primary} {etc_strct or ''}")


def _norm_text(s: str) -> str:
    return re.sub(r"[\s()·\-]+", "", (s or "").strip()).lower()


def _extract_road_token(new_plat_plc: str) -> str:
    """'서울특별시 종로구 삼청로 37 (세종로)', '충현로 23번길 7', '3.1대로 10' 등에서 도로명+건물번호 추출."""
    s = (new_plat_plc or "").split("(")[0].strip()
    m = re.search(r"([가-힣A-Za-z0-9.·]+(?:대로|로|길)(?:\s*\d+번?길)?\s*\d+(?:-\d+)?)", s)
    if m:
        return _norm_text(m.group(1))
    return ""


def _parse_apr_year(use_apr_day: str) -> int | None:
    s = (use_apr_day or "").strip()
    if len(s) >= 4 and s[:4].isdigit():
        yr = int(s[:4])
        if 1900 <= yr <= datetime.now().year:
            return yr
    return None


def _simplify_item(it: dict[str, Any]) -> dict[str, Any]:
    roof_cd_nm = (it.get("roofCdNm") or "").strip()
    etc_roof = (it.get("etcRoof") or "").strip()
    strct_cd_nm = (it.get("strctCdNm") or "").strip()
    etc_strct = (it.get("etcStrct") or "").strip()
    use_apr_day = (it.get("useAprDay") or "").strip()
    bld_nm = (it.get("bldNm") or "").strip()
    dong_nm = (it.get("dongNm") or "").strip()
    new_plat = (it.get("newPlatPlc") or "").strip()
    try:
        tot_area = float(it.get("totArea") or 0)
    except (TypeError, ValueError):
        tot_area = 0.0
    try:
        grnd_flr = int(float(it.get("grndFlrCnt") or 0))
    except (TypeError, ValueError):
        grnd_flr = 0

    return {
        "sigunguCd": str(it.get("sigunguCd") or "").strip(),
        "bjdongCd": str(it.get("bjdongCd") or "").strip(),
        "platGbCd": str(it.get("platGbCd") or "0").strip(),
        "bun": str(it.get("bun") or "").strip().zfill(4),
        "ji": str(it.get("ji") or "").strip().zfill(4),
        "bld_nm": bld_nm,
        "dong_nm": dong_nm,
        "road_tok": _extract_road_token(new_plat),
        "roof": normalize_hub_roof(roof_cd_nm, etc_roof),
        "roof_raw": etc_roof or roof_cd_nm,
        "structure": normalize_hub_structure(strct_cd_nm, etc_strct),
        "built_year": _parse_apr_year(use_apr_day),
        "grnd_flr": grnd_flr,
        "tot_area": tot_area,
        "purps": (it.get("mainPurpsCdNm") or "").strip(),
    }


def _build_dong_lookup(records: list[dict[str, Any]]) -> dict[str, Any]:
    by_lot: dict[str, list[dict[str, Any]]] = {}
    by_road: dict[str, list[dict[str, Any]]] = {}
    for rec in records:
        lot_key = f"{rec['sigunguCd']}{rec['bjdongCd']}{rec['platGbCd']}{rec['bun']}{rec['ji']}"
        by_lot.setdefault(lot_key, []).append(rec)
        if rec["road_tok"]:
            by_road.setdefault(rec["road_tok"], []).append(rec)
    return {"count": len(records), "by_lot": by_lot, "by_road": by_road}


def _fetch_dong_from_api(sigungu_cd: str, bjdong_cd: str, api_key: str) -> list[dict[str, Any]]:
    all_items: list[dict[str, Any]] = []
    max_pages = 25  # BldRgstHubService는 페이지당 최대 100건 반환 -> 최대 2,500건 수집
    decoded_key = urllib.parse.unquote(api_key)
    for page in range(1, max_pages + 1):
        params = urllib.parse.urlencode({
            "serviceKey": decoded_key,
            "sigunguCd": sigungu_cd,
            "bjdongCd": bjdong_cd,
            "numOfRows": "100",
            "pageNo": str(page),
            "_type": "json",
        })
        url = f"{BLDG_HUB_URL}?{params}"
        req = urllib.request.Request(url, headers=HTTP_HEADERS)
        with urllib.request.urlopen(req, timeout=12) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        header = payload.get("response", {}).get("header", {})
        if str(header.get("resultCode") or "").strip() not in {"00", "0"}:
            break
        body = payload.get("response", {}).get("body", {})
        total_count = int(body.get("totalCount") or 0)
        items_obj = body.get("items") or {}
        if not isinstance(items_obj, dict) or not items_obj:
            break
        raw_items = items_obj.get("item") or []
        if isinstance(raw_items, dict):
            raw_items = [raw_items]
        if not raw_items:
            break
        for it in raw_items:
            all_items.append(_simplify_item(it))
        if len(all_items) >= total_count:
            break
    return all_items


def get_dong_index(sigungu_cd: str, bjdong_cd: str, api_key: str) -> dict[str, Any] | None:
    """법정동(sigunguCd, bjdongCd)의 건축HUB 표제부 인덱스를 메모리/디스크 캐시 또는 API에서 반환한다."""
    key = (sigungu_cd, bjdong_cd)
    with _MEM_LOCK:
        if key in _DONG_MEM_CACHE:
            _DONG_MEM_CACHE.move_to_end(key)
            return _DONG_MEM_CACHE[key]
        dong_lock = _DONG_FETCH_LOCKS.setdefault(key, threading.Lock())

    with dong_lock:
        with _MEM_LOCK:
            if key in _DONG_MEM_CACHE:
                _DONG_MEM_CACHE.move_to_end(key)
                return _DONG_MEM_CACHE[key]

        cache_file = _get_cache_dir() / f"{sigungu_cd}_{bjdong_cd}.json.gz"
        records: list[dict[str, Any]] | None = None
        if cache_file.is_file():
            try:
                with gzip.open(cache_file, "rt", encoding="utf-8") as f:
                    records = json.load(f)
            except Exception:
                records = None

        if records is None:
            if not api_key:
                return None
            try:
                records = _fetch_dong_from_api(sigungu_cd, bjdong_cd, api_key)
                if records:
                    try:
                        with gzip.open(cache_file, "wt", encoding="utf-8") as f:
                            json.dump(records, f, ensure_ascii=False, separators=(",", ":"))
                    except OSError:
                        pass
            except Exception:
                return None

        lookup = _build_dong_lookup(records)
        with _MEM_LOCK:
            _DONG_MEM_CACHE[key] = lookup
            if len(_DONG_MEM_CACHE) > MAX_MEM_DONGS:
                _DONG_MEM_CACHE.popitem(last=False)
        return lookup


def prefetch_dongs_for_spbd(spbd_raw: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    """SPBD 피처 목록의 `bd_mgt_sn`에서 법정동 코드들을 추출해 병렬로 일괄 로드한다."""
    api_key = load_bldg_hub_key()
    if not api_key:
        return {}

    dong_keys: set[tuple[str, str]] = set()
    for feat in spbd_raw:
        sn = str((feat.get("properties") or {}).get("bd_mgt_sn") or "").strip()
        if len(sn) >= 19 and sn[:10].isdigit():
            sgg = OLD_SIGUNGU_REMAP.get(sn[:5], sn[:5])
            dong_keys.add((sgg, sn[5:10]))

    if not dong_keys:
        return {}

    result: dict[tuple[str, str], dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=min(6, len(dong_keys))) as pool:
        futs = {dk: pool.submit(get_dong_index, dk[0], dk[1], api_key) for dk in dong_keys}
        for dk, fut in futs.items():
            try:
                idx = fut.result()
                if idx is not None:
                    result[dk] = idx
            except Exception:
                continue
    return result


def _canonical_dong_token(dong_nm: str) -> str:
    """'제1동', '주건축물제1동', '1동', 'A동' 등에서 동 식별 핵심 토큰을 추출한다."""
    s = _norm_text(dong_nm)
    if not s:
        return ""
    m = re.search(r"(?:주건축물|부속건축물)?제?([0-9]+|[a-z가-힣])동$", s)
    if m:
        return f"{m.group(1)}동"
    return s


def _extract_effective_dong(bld_nm: str, dong_nm: str) -> str:
    """동명 필드(dong_nm)가 비어 있더라도 건물명(bld_nm) 끝의 동 표기('A 1동', 'A1동', '한빛가동', '제2동', 'A동')에서 동 토큰을 추출한다."""
    d_tok = _canonical_dong_token(dong_nm)
    if d_tok:
        return d_tok
    raw = str(bld_nm or "").strip()
    if not raw:
        return ""
    # 1) 숫자 기반 동 표기는 띄어쓰기 없이 붙어 있어도('A1동', '세진빌2동', '101동') 명확하게 동으로 식별한다.
    m_num = re.search(r"((?:주건축물|부속건축물)?제?[0-9]+동)\)?$", raw)
    if m_num:
        return _canonical_dong_token(m_num.group(1))
    # 2) 영문 1글자 동 표기('A동', '한빛A동', 'OO빌라 B동')
    m_alpha = re.search(
        r"(?:^|[\s\-(\[가-힣0-9])((?:주건축물|부속건축물)?제?[A-Za-z]동)\)?$",
        raw,
    )
    if m_alpha:
        return _canonical_dong_token(m_alpha.group(1))
    # 3) 한글 가~하 동 표기('한빛가동', '한빛 나동', '제다동', '가동') — 일반 지명('조치원동', '행복동')과 구분
    m_kor = re.search(
        r"(?:(?:주건축물|부속건축물)?제?)?([가나다라마바사아자차카타파하]동)\)?$",
        raw,
    )
    if m_kor:
        return _canonical_dong_token(m_kor.group(1))
    return ""


def _dong_conflicts(q_dong_raw: str, c_dong_raw: str) -> bool:
    """조회 건물의 동명이 명시되어 있을 때 대장 후보의 동명이 다르거나 누락되어 오연결 위험이 있는지 판정한다."""
    qt = _canonical_dong_token(q_dong_raw)
    if not qt:
        return False
    ct = _canonical_dong_token(c_dong_raw)
    if not ct:
        return True
    return qt != ct


def match_building_hub_record(
    dong_indexes: dict[tuple[str, str], dict[str, Any]],
    bd_mgt_sn: str,
    rd_nm: str,
    buld_no: str,
    bld_nm: str,
    dong_nm: str,
    used_hub_ids: set[int] | None = None,
    lot_building_count: int = 1,
) -> dict[str, Any] | None:
    """단일 건물에 대응하는 건축HUB 표제부 실측 레코드를 탐색한다."""
    if not dong_indexes:
        return None

    cands: list[dict[str, Any]] = []
    road_tok = _norm_text(f"{rd_nm} {buld_no}") if rd_nm and buld_no else ""
    q_full = _norm_text(f"{bld_nm} {dong_nm}")
    q_dong = _norm_text(dong_nm)
    q_bld = _norm_text(bld_nm)

    if len(bd_mgt_sn) >= 19 and bd_mgt_sn[:19].isdigit():
        sgg = OLD_SIGUNGU_REMAP.get(bd_mgt_sn[:5], bd_mgt_sn[:5])
        bjd = bd_mgt_sn[5:10]
        idx = dong_indexes.get((sgg, bjd))
        if idx:
            daeji_cd = bd_mgt_sn[10]
            # PNU 규격(1=대지, 2=산)과 구 SPBD 규격(0=대지, 1=산)이 혼재할 수 있어 주 매핑 실패 시 보조 platGbCd도 조회한다.
            plat_gb = "0" if daeji_cd in ("0", "1") else ("1" if daeji_cd == "2" else "0")
            lot_key = f"{sgg}{bjd}{plat_gb}{bd_mgt_sn[11:19]}"
            cands = idx["by_lot"].get(lot_key) or []
            if not cands and daeji_cd == "1":
                alt_key = f"{sgg}{bjd}1{bd_mgt_sn[11:19]}"
                cands = idx["by_lot"].get(alt_key) or []
            if not cands and road_tok:
                cands = idx["by_road"].get(road_tok) or []
    elif q_full or q_bld:
        # BLDGINFO 단독 보완 건물(bd_mgt_sn 미보유)은 로드된 법정동 인덱스에서 건물명+동명으로 매칭
        for idx in dong_indexes.values():
            for lot_list in idx["by_lot"].values():
                for rec in lot_list:
                    c_full = _norm_text(f"{rec['bld_nm']} {rec['dong_nm']}")
                    if q_full and c_full == q_full:
                        cands.append(rec)
                    elif q_bld and q_dong and _norm_text(rec["bld_nm"]) == q_bld and _norm_text(rec["dong_nm"]) == q_dong:
                        cands.append(rec)

    if not cands:
        return None

    # 이미 다른 건물에 1:1 연결된 건축HUB 대장 레코드의 중복 재사용을 차단한다.
    if used_hub_ids is not None:
        cands = [c for c in cands if id(c) not in used_hub_ids]
        if not cands:
            return None

    # 동일 필지에 여러 동이 있을 때 다른 동(예: 1동 대장을 2동에, 가동 대장을 나동에) 오연결하는 것을 차단한다.
    # 조회 대상과 대장 후보 양쪽 모두 dong_nm뿐만 아니라 bld_nm('A 1동', 'A1동', '한빛가동' 등)에 포함된 동 표기도 함께 추출해 비교한다.
    q_dong_effective = _extract_effective_dong(bld_nm, dong_nm)

    if q_dong_effective:
        compatible = [
            c
            for c in cands
            if not _dong_conflicts(
                q_dong_effective,
                _extract_effective_dong(c.get("bld_nm") or "", c.get("dong_nm") or ""),
            )
        ]
        cands = compatible
        if not cands:
            return None
    elif lot_building_count >= 2:
        # 동일 필지에 건물이 2개 이상 공존하는데 조회 건물에 동명이 누락된 경우,
        # 특정 동 대장('A 1동')이나 단일 대장이 임의 건물에 오적용되는 것을 막기 위해 고유 도로명 일치가 없으면 보류한다.
        cands_no_dong = [
            c for c in cands if not _extract_effective_dong(c.get("bld_nm") or "", c.get("dong_nm") or "")
        ]
        road_exact = [c for c in cands_no_dong if road_tok and c.get("road_tok") == road_tok]
        if len(road_exact) == 1:
            cands = road_exact
        else:
            return None

    if len(cands) == 1:
        best = cands[0]
        if used_hub_ids is not None:
            used_hub_ids.add(id(best))
        return best

    # 동일 필지 내 다수 건물(예: 경복궁, 아파트 단지)일 때 건물명·동명·도로명번호로 정밀 매칭
    q_full = _norm_text(f"{bld_nm} {dong_nm}")
    q_dong = _norm_text(dong_nm)
    q_bld = _norm_text(bld_nm)

    def _score_cand(c: dict[str, Any]) -> tuple[int, int, int, float]:
        c_full = _norm_text(f"{c['bld_nm']} {c['dong_nm']}")
        c_dong = _norm_text(c["dong_nm"])
        c_bld = _norm_text(c["bld_nm"])
        name_hit = 0
        if q_full and c_full == q_full:
            name_hit = 4
        elif q_dong and (c_dong == q_dong or q_dong in c_full or (c_bld and q_dong in c_bld)):
            name_hit = 3
        elif q_bld and c_bld and (c_bld == q_bld or q_bld in c_full):
            name_hit = 2
        road_hit = 1 if (road_tok and c["road_tok"] == road_tok) else 0
        has_roof = 1 if c["roof"] else 0
        return (name_hit, road_hit, has_roof, c["tot_area"])

    best = max(cands, key=_score_cand)
    if used_hub_ids is not None:
        used_hub_ids.add(id(best))
    return best
