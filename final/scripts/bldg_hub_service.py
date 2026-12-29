"""국토교통부 건축HUB(건축물대장정보 서비스) 표제부 API 연동 및 법정동 단위 영구 캐싱 모듈.

- 브이월드 `bd_mgt_sn` 앞 10자리(`sigunguCd` + `bjdongCd`)를 추출해 법정동 단위로 `getBrTitleInfo` 일괄 조회
- 조회한 법정동은 메모리 LRU + 로컬 디스크(`.json.gz`)에 영구 캐싱하여 재조회 시 지연 0초
- 실측 지붕 재질(`roofCdNm` + `etcRoof` -> PCY 규칙 표준 지붕명), 실측 사용승인일(`useAprDay`),
  실측 주구조(`strctCdNm` + `etcStrct`), 실측 주용도(`mainPurpsCdNm`)를 제공한다.
"""

from __future__ import annotations

import gzip
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from scripts.vworld_service import load_key, mask_keys

ROOT_DIR = Path(__file__).resolve().parent.parent
IS_FROZEN = getattr(sys, "frozen", False)
BLDG_HUB_URL = "https://apis.data.go.kr/1613000/BldRgstHubService/getBrTitleInfo"
HTTP_HEADERS = {"User-Agent": "FireRiskMapBldgHub/1.0"}

# 도로명 건물에는 옛 연기군(44730), 옛 청원군(43710) 코드가 남아 있는데 건축물대장은 지금 코드로만 찾을 수 있다.
# 면이 읍으로 바뀌면서 뒤쪽 번호까지 달라진 곳이 있어(서면 320 -> 연서면 360) 동 단위로 바꾼다.
OLD_DONG_CODES: dict[str, str] = json.loads((ROOT_DIR / "data" / "old_dong_codes.json").read_text(encoding="utf-8"))["codes"]


def dong_of(bd_mgt_sn: str) -> tuple[str, str]:
    """건물관리번호의 앞 10자리를 지금 쓰는 (시군구, 법정동) 코드로 바꾼다."""
    code = OLD_DONG_CODES.get(bd_mgt_sn[:10], bd_mgt_sn[:10])
    return code[:5], code[5:]


_MEM_LOCK = threading.Lock()
_DONG_MEM_CACHE: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()
_DONG_FETCH_LOCKS: dict[tuple[str, str], threading.Lock] = {}
MAX_MEM_DONGS = 128
ROWS_PER_PAGE = 100  # 한 번에 받을 수 있는 최대 건수
MAX_PAGES = 25  # 법정동 하나에 최대 2,500건
RETRY_AFTER_SEC = 60.0  # 실패한 법정동은 잠시 다시 묻지 않는다(지도를 옮길 때마다 기다리지 않도록)
_PAGE_POOL = ThreadPoolExecutor(max_workers=8)
_DONG_POOL = ThreadPoolExecutor(max_workers=6)
_DONG_FAILED_AT: dict[tuple[str, str], float] = {}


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
    key = load_key("BLDG_HUB_API_KEY", "FIRE_API_KEY")
    # 포털의 '인코딩' 키(%2B 등이 든 것)를 넣어도 되게 푼다. 요청할 때 다시 인코딩한다
    return urllib.parse.unquote(key) if "%" in key else key


def normalize_hub_roof(roof_cd_nm: str, etc_roof: str) -> str | None:
    """건축HUB 지붕코드명·기타지붕 텍스트를 PCY 표준 지붕 분류로 정규화한다."""
    combined = f"{roof_cd_nm or ''} {etc_roof or ''}".strip()
    if not combined:
        return None
    if any(k in combined for k in ("샌드위치", "판넬", "패널", "조립식")):
        return "샌드위치패널"
    if any(k in combined for k in ("스레트", "스레이트", "슬레이트")):
        return "스레트가"
    if "기와" in combined:
        return "기와"
    if any(k in combined for k in ("콘크리트", "슬라브", "스라브", "라멘", "철근")):
        return "슬라브가"
    return None


def normalize_hub_structure(strct_cd_nm: str, etc_strct: str) -> str | None:
    """건축HUB 구조명·기타구조를 표준 주구조로 정규화한다."""
    combined = f"{strct_cd_nm or ''} {etc_strct or ''}".strip()
    if not combined:
        return None
    if any(k in combined for k in ("경량철골", "조립식", "샌드위치", "판넬", "패널")):
        return "경량철골조(샌드위치패널)"
    if "목조" in combined or "목구조" in combined or "통나무" in combined:
        return "일반목구조"
    if "철골" in combined and "철근콘크리트" not in combined:
        return "일반철골조"
    if any(k in combined for k in ("벽돌", "조적", "블록", "시멘트벽돌", "연와")):
        return "벽돌조"
    if any(k in combined for k in ("철근콘크리트", "철골철근콘크리트", "프리캐스트", "PC")):
        return "철근콘크리트조"
    return None


def _norm_text(s: str) -> str:
    return re.sub(r"[\s()·\-]+", "", (s or "").strip()).lower()


def _extract_road_token(new_plat_plc: str) -> str:
    """'서울특별시 종로구 삼청로 37 (세종로)' -> '삼청로 37' 형태로 도로명+건물번호 추출."""
    s = (new_plat_plc or "").split("(")[0].strip()
    m = re.search(r"([가-힣0-9]+(?:로|길)\s*\d+(?:-\d+)?)", s)
    if m:
        return _norm_text(m.group(1))
    return ""


def _parse_apr_year(use_apr_day: str) -> int | None:
    s = (use_apr_day or "").strip()
    if len(s) >= 4 and s[:4].isdigit():
        yr = int(s[:4])
        if 1900 <= yr <= 2026:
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


def _request_json(url: str) -> dict[str, Any]:
    """건축HUB에 요청한다. 잠깐 막힌 경우를 위해 두 번까지 다시 묻고, 안 되면 포털이 알려 준 이유로 예외를 던진다."""
    reason = ""
    for attempt in range(3):
        if attempt:
            time.sleep(attempt)
        try:
            req = urllib.request.Request(url, headers=HTTP_HEADERS)
            with urllib.request.urlopen(req, timeout=12) as resp:
                body = resp.read().decode("utf-8", errors="replace")
            return json.loads(body)
        except urllib.error.HTTPError as exc:
            detail = " ".join(exc.read(300).decode("utf-8", errors="replace").split())
            reason = f"HTTP {exc.code} {detail}".strip()
            if exc.code in (401, 403):  # 키 문제는 다시 물어도 같다
                break
        except ValueError:  # 키가 틀리면 JSON 대신 XML로 이유를 준다
            found = re.search(r"<returnAuthMsg>([^<]+)<", body) or re.search(r"<(?:errMsg|resultMsg)>([^<]+)<", body)
            reason = found.group(1) if found else " ".join(body.split())[:120]
            if "SERVICE_KEY" in reason or "ACCESS_DENIED" in reason:
                break
        except OSError as exc:
            reason = f"연결 실패: {exc}"
    raise RuntimeError(reason)


def _fetch_dong_page(sigungu_cd: str, bjdong_cd: str, api_key: str, page: int) -> tuple[list[dict[str, Any]], int]:
    """표제부 한 쪽(최대 100건)과 전체 건수를 반환한다."""
    params = urllib.parse.urlencode({
        "serviceKey": api_key,
        "sigunguCd": sigungu_cd,
        "bjdongCd": bjdong_cd,
        "numOfRows": str(ROWS_PER_PAGE),
        "pageNo": str(page),
        "_type": "json",
    })
    payload = _request_json(f"{BLDG_HUB_URL}?{params}")
    header = payload.get("response", {}).get("header", {})
    code = str(header.get("resultCode") or "")
    if code in ("3", "03"):  # 자료가 없는 법정동(없어진 옛 코드 등). 실패가 아니다
        return [], 0
    if code not in ("0", "00"):
        raise RuntimeError(f"{header.get('resultMsg') or '알 수 없는 응답'} (코드 {code or '없음'})")
    body = payload.get("response", {}).get("body", {})
    items_obj = body.get("items") or {}
    raw_items = items_obj.get("item") or [] if isinstance(items_obj, dict) else []
    if isinstance(raw_items, dict):
        raw_items = [raw_items]
    return [_simplify_item(it) for it in raw_items], int(body.get("totalCount") or 0)


def _fetch_dong_from_api(sigungu_cd: str, bjdong_cd: str, api_key: str) -> list[dict[str, Any]]:
    """법정동 하나를 모두 받는다. 첫 쪽에서 전체 건수를 알아낸 뒤 나머지 쪽은 동시에 요청한다.

    한 쪽이라도 실패하면 예외를 던져, 일부만 받은 결과가 디스크에 저장되지 않게 한다.
    """
    records, total_count = _fetch_dong_page(sigungu_cd, bjdong_cd, api_key, 1)
    last_page = min(MAX_PAGES, -(-total_count // ROWS_PER_PAGE))
    jobs = [_PAGE_POOL.submit(_fetch_dong_page, sigungu_cd, bjdong_cd, api_key, p) for p in range(2, last_page + 1)]
    for job in jobs:
        records.extend(job.result()[0])
    return records


def _recently_failed(key: tuple[str, str]) -> bool:
    failed_at = _DONG_FAILED_AT.get(key)
    return failed_at is not None and time.monotonic() - failed_at < RETRY_AFTER_SEC


def _is_ready(key: tuple[str, str]) -> bool:
    """API를 부르지 않고 바로 쓸 수 있는지(메모리나 디스크에 있거나, 방금 실패해 건너뛸 법정동)."""
    with _MEM_LOCK:
        if key in _DONG_MEM_CACHE:
            return True
    return _recently_failed(key) or (_get_cache_dir() / f"{key[0]}_{key[1]}.json.gz").is_file()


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
                lookup = _build_dong_lookup(records)
            except Exception:  # 깨진 저장 파일은 버리고 다시 받는다
                records = None

        if records is None:
            if not api_key or _recently_failed(key):
                return None
            try:
                records = _fetch_dong_from_api(sigungu_cd, bjdong_cd, api_key)
                if records:
                    try:
                        with gzip.open(cache_file, "wt", encoding="utf-8") as f:
                            json.dump(records, f, ensure_ascii=False, separators=(",", ":"))
                    except OSError:
                        pass
            except Exception as exc:
                print(f"[건축물대장을 받지 못함] 법정동 {sigungu_cd}{bjdong_cd}: {mask_keys(exc)}", flush=True)
                _DONG_FAILED_AT[key] = time.monotonic()
                return None
            lookup = _build_dong_lookup(records)

        with _MEM_LOCK:
            _DONG_MEM_CACHE[key] = lookup
            if len(_DONG_MEM_CACHE) > MAX_MEM_DONGS:
                _DONG_MEM_CACHE.popitem(last=False)
        return lookup


def prefetch_dongs_for_spbd(
    spbd_raw: list[dict[str, Any]],
    wait: bool = True,
) -> tuple[dict[tuple[str, str], dict[str, Any]], bool, bool]:
    """SPBD 피처 목록의 `bd_mgt_sn`에서 법정동 코드들을 추출해 병렬로 일괄 로드한다.

    wait가 False면 이미 받아 둔 법정동만 돌려주고 나머지는 뒤에서 계속 받는다.
    두 번째 값은 아직 받는 중인 법정동이 있는지, 세 번째 값은 받지 못한 법정동이 없는지이다.
    """
    api_key = load_bldg_hub_key()
    if not api_key:
        return {}, False, True

    dong_keys: set[tuple[str, str]] = set()
    for feat in spbd_raw:
        sn = str((feat.get("properties") or {}).get("bd_mgt_sn") or "").strip()
        if len(sn) >= 19 and sn[:10].isdigit():
            dong_keys.add(dong_of(sn))

    if not dong_keys:
        return {}, False, True

    ready = {dk for dk in dong_keys if wait or _is_ready(dk)}
    jobs = {dk: _DONG_POOL.submit(get_dong_index, dk[0], dk[1], api_key) for dk in dong_keys}
    result = {dk: idx for dk in ready if (idx := jobs[dk].result()) is not None}
    return result, len(ready) < len(dong_keys), len(result) == len(ready)


def match_building_hub_record(
    dong_indexes: dict[tuple[str, str], dict[str, Any]],
    bd_mgt_sn: str,
    rd_nm: str,
    buld_no: str,
    bld_nm: str,
    dong_nm: str,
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
        sgg, bjd = dong_of(bd_mgt_sn)
        idx = dong_indexes.get((sgg, bjd))
        if idx:
            daeji_cd = bd_mgt_sn[10]
            plat_gb = "0" if daeji_cd == "1" else ("1" if daeji_cd == "2" else "0")
            lot_key = f"{sgg}{bjd}{plat_gb}{bd_mgt_sn[11:19]}"
            cands = idx["by_lot"].get(lot_key) or []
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
    if len(cands) == 1:
        return cands[0]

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

    return max(cands, key=_score_cand)
