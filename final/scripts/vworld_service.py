"""브이월드(V-World) 공식 공간데이터(LT_C_SPBD + LT_C_BLDGINFO) 및 검색·타일 연동 모듈.

- LT_C_SPBD (도로명주소건물): 실제 건물 폴리곤, 시도·시군구·읍면동, 도로명주소, 건물명, 지상층수
- LT_C_BLDGINFO (GIS건물통합정보): 실제 건축물대장 사용승인일(준공연도), 주구조 코드, 주용도 코드, 연면적
- Search API: 전국 장소/도로명주소 검색 및 화면 주변 실제 119안전센터·소방서 위치 조회
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", ROOT_DIR)).resolve()
ENV_PATH = ROOT_DIR / ".env"
KST = timezone(timedelta(hours=9))
CURRENT_YEAR = datetime.now(KST).year
_SECRET_RE = re.compile(r"((?:serviceKey|api_key|key)=)[^&\s'\"]+|(/wmts/1\.0\.0/)[^/\s'\"]+", re.IGNORECASE)


def redact_secrets(text: str) -> str:
    """오류 메시지에 포함된 API 인증키(query param 또는 WMTS 경로)를 마스킹한다."""
    return _SECRET_RE.sub(lambda m: f"{m.group(1) or m.group(2)}***", str(text))
M_PER_DEG_LAT = 110968.0
HTTP_HEADERS = {"User-Agent": "FireRiskMapVWorld/1.0"}

# 조치원읍 14개 법정리 중심 좌표
JOCHIWON_RI_CENTERS: dict[str, tuple[float, float]] = {
    "원리": (36.6014, 127.2993),
    "상리": (36.6020, 127.3023),
    "명리": (36.6029, 127.3005),
    "평리": (36.6051, 127.3012),
    "교리": (36.6041, 127.2987),
    "정리": (36.5998, 127.2996),
    "남리": (36.5971, 127.2993),
    "침산리": (36.6022, 127.2920),
    "신흥리": (36.5959, 127.2912),
    "죽림리": (36.5916, 127.2953),
    "신안리": (36.6156, 127.2855),
    "서창리": (36.6076, 127.2901),
    "번암리": (36.5865, 127.2961),
    "봉산리": (36.6038, 127.2825),
}

OLD_DOWNTOWN_RIS = {"원리", "상리", "명리", "평리", "정리", "남리"}
UNIVERSITY_RIS = {"서창리", "신안리"}
APARTMENT_RIS = {"침산리", "죽림리", "신흥리"}
INDUSTRIAL_RIS = {"번암리", "봉산리"}

JOCHIWON_FIRE_STATIONS: list[dict[str, Any]] = [
    {
        "name": "세종북부소방서",
        "type": "소방서",
        "lat": 36.6046,
        "lon": 127.2889,
        "address": "세종특별자치시 조치원읍 세종로 2439",
        "source": "실측 소방거점",
    },
    {
        "name": "원리119지역대",
        "type": "119지역대",
        "lat": 36.6020,
        "lon": 127.2965,
        "address": "세종특별자치시 조치원읍 으뜸길 235",
        "source": "실측 소방거점",
    },
    {
        "name": "119특수구조단 화학구조대",
        "type": "특수구조대",
        "lat": 36.5861,
        "lon": 127.2969,
        "address": "세종특별자치시 연기면 허만석로 54",
        "source": "실측 소방거점",
    },
]

# 건축물대장 주구조 코드 매핑
STRCT_CODE_MAP: dict[str, str] = {
    "11": "벽돌조",
    "12": "벽돌조",
    "19": "벽돌조",
    "21": "철근콘크리트조",
    "22": "철근콘크리트조",
    "23": "철근콘크리트조",
    "29": "철근콘크리트조",
    "31": "일반철골조",
    "32": "경량철골조(샌드위치패널)",
    "33": "철근콘크리트조",
    "39": "일반철골조",
    "41": "철근콘크리트조",
    "42": "철근콘크리트조",
    "49": "철근콘크리트조",
    "51": "일반목구조",
    "52": "일반목구조",
    "53": "일반목구조",
    "59": "일반목구조",
}

# 건축법시행령 주용도 코드(앞 2자리) 매핑
USABILITY_PREFIX_MAP: dict[str, str] = {
    "01": "단독주택",
    "02": "공동주택",
    "03": "제1·2종 근린생활시설",
    "04": "제1·2종 근린생활시설",
    "05": "업무/공공시설",
    "06": "업무/공공시설",
    "07": "전통시장/상점가",
    "08": "업무/공공시설",  # 운수시설 (역, 터미널)
    "09": "업무/공공시설",
    "10": "교육연구시설",
    "11": "업무/공공시설",
    "12": "교육연구시설",
    "13": "업무/공공시설",
    "14": "업무/공공시설",
    "15": "제1·2종 근린생활시설",
    "16": "제1·2종 근린생활시설",
    "17": "창고/공장시설",
    "18": "창고/공장시설",
    "19": "창고/공장시설",
    "20": "창고/공장시설",
    "21": "창고/공장시설",
}

_CACHE_LOCK = threading.Lock()
_VIEWPORT_CACHE: OrderedDict[str, dict[str, Any]] = OrderedDict()
_STATION_CACHE: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
_WEATHER_CACHE: OrderedDict[tuple[float, float], tuple[float, dict[str, Any]]] = OrderedDict()
MAX_CACHE_ENTRIES = 64
WEATHER_CACHE_TTL_SEC = 600.0

# 화기 취급 · 가연물 업종 브이월드 POI 정의: (검색키워드, 분류라벨, 위험가중치, 허용카테고리토큰, 음식점PCY여부)
FIRE_POI_SPECS: list[tuple[str, str, int, tuple[str, ...], bool]] = [
    ("고기", "직화구이·고기", 7, ("음식", "한식", "고기", "갈비", "삼겹", "구이", "요식", "식당"), True),
    ("치킨", "튀김·치킨", 5, ("음식", "치킨", "분식", "패스트푸드", "호프", "요식"), True),
    ("중식", "강화력 중식", 5, ("음식", "중식", "중국", "요식"), True),
    ("주점", "야간 요리주점", 5, ("음식", "주점", "유흥", "호프", "요리주점"), True),
    ("식당", "일반 음식점", 4, ("음식", "한식", "식당", "요식", "분식", "일식", "양식"), True),
    ("주유소", "주유소·위험물", 9, ("주유소", "가스", "충전소", "석유", "에너지"), False),
    ("세탁소", "세탁·유기용제", 5, ("세탁", "개인서비스"), False),
]


def fetch_fire_prone_pois(
    min_lon: float,
    min_lat: float,
    max_lon: float,
    max_lat: float,
    key: str,
) -> list[dict[str, Any]]:
    """현재 화면 영역(bbox) 내 화기 취급 업소(직화구이·튀김·주점·주유소 등) POI를 병렬 조회한다."""
    bbox_str = f"{min_lon:.5f},{min_lat:.5f},{max_lon:.5f},{max_lat:.5f}"

    def _query_spec(spec: tuple[str, str, int, tuple[str, ...], bool]) -> list[dict[str, Any]]:
        kw, type_label, weight, allowed_cats, is_dining = spec
        found: list[dict[str, Any]] = []
        for page in range(1, 4):
            params = {
                "service": "search",
                "request": "search",
                "version": "2.0",
                "crs": "EPSG:4326",
                "bbox": bbox_str,
                "size": "100",
                "page": str(page),
                "query": kw,
                "type": "place",
                "format": "json",
                "key": key,
            }
            try:
                data = _fetch_json("https://api.vworld.kr/req/search?" + urllib.parse.urlencode(params), timeout=8, retries=1)
                resp = data.get("response", {})
                items = resp.get("result", {}).get("items", [])
                total_pages = int(resp.get("page", {}).get("total", "1") or "1")
            except Exception:
                break

            for it in items:
                cat = (it.get("category") or "").strip()
                if not any(tok in cat for tok in allowed_cats):
                    continue
                title = (it.get("title") or "").replace("<b>", "").replace("</b>", "").strip()
                if not title:
                    continue
                pt = it.get("point", {})
                try:
                    lon = float(pt.get("x"))
                    lat = float(pt.get("y"))
                except (TypeError, ValueError):
                    continue
                road = (it.get("address") or {}).get("road") or ""
                found.append({
                    "title": title,
                    "category": cat,
                    "type_label": type_label,
                    "weight": weight,
                    "is_dining": is_dining,
                    "road_addr": road,
                    "lat": lat,
                    "lon": lon,
                })
            if page >= total_pages or len(items) < 100:
                break
        return found

    dedup: dict[tuple[str, float, float], dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=len(FIRE_POI_SPECS)) as pool:
        for batch in pool.map(_query_spec, FIRE_POI_SPECS):
            for p in batch:
                norm_t = "".join(p["title"].split())
                dk = (norm_t, round(p["lat"], 3), round(p["lon"], 3))
                # 동일 점포가 중복 등록되었거나 여러 키워드에 걸리면 가중치가 더 높은 1건만 유지
                if dk not in dedup or p["weight"] > dedup[dk]["weight"]:
                    dedup[dk] = p
    return list(dedup.values())
def fetch_live_weather(lat: float, lon: float) -> dict[str, Any]:
    """Open-Meteo API로 지정 좌표의 실시간 기온(℃)·습도(%)·풍속(m/s) 및 한국 시간대·계절을 조회한다."""
    cache_key = (round(lat, 2), round(lon, 2))
    now_ts = time.time()
    with _CACHE_LOCK:
        cached = _WEATHER_CACHE.get(cache_key)
        if cached and (now_ts - cached[0]) < WEATHER_CACHE_TTL_SEC:
            _WEATHER_CACHE.move_to_end(cache_key)
            return dict(cached[1])

    params = urllib.parse.urlencode(
        {
            "latitude": f"{lat:.4f}",
            "longitude": f"{lon:.4f}",
            "current": "temperature_2m,relative_humidity_2m,wind_speed_10m",
            "wind_speed_unit": "ms",
            "timezone": "Asia/Seoul",
        }
    )
    url = f"https://api.open-meteo.com/v1/forecast?{params}"
    data = _fetch_json(url, timeout=8, retries=1)
    curr = data.get("current")
    if not isinstance(curr, dict) or not curr:
        raise RuntimeError("실시간 기상 관측 응답(current)이 비어 있습니다.")

    raw_temp = curr.get("temperature_2m")
    raw_hum = curr.get("relative_humidity_2m")
    raw_wind = curr.get("wind_speed_10m")
    if raw_temp is None or raw_hum is None or raw_wind is None:
        raise RuntimeError("실시간 기상 핵심 관측값(기온·습도·풍속)이 누락되었습니다.")
    try:
        temp_f = float(raw_temp)
        hum_f = float(raw_hum)
        wind_f = float(raw_wind)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("실시간 기상 관측값 형식이 올바르지 않습니다.") from exc
    if not (math.isfinite(temp_f) and math.isfinite(hum_f) and math.isfinite(wind_f)):
        raise RuntimeError("실시간 기상 관측값이 유한한 숫자가 아닙니다.")
    if not (-60.0 <= temp_f <= 60.0 and 0.0 <= hum_f <= 100.0 and 0.0 <= wind_f <= 100.0):
        raise RuntimeError("실시간 기상 관측값이 정상 범위를 벗어났습니다.")

    temp_c = round(temp_f, 1)
    humidity = max(0, min(100, int(round(hum_f))))
    wind_ms = round(max(0.0, wind_f), 1)
    obs_str = str(curr.get("time") or "")

    now_kst = datetime.now(KST)
    hour = now_kst.hour
    month = now_kst.month
    try:
        # 형식: "YYYY-MM-DDTHH:MM"
        if len(obs_str) >= 13 and "T" in obs_str:
            month = int(obs_str[5:7])
            hour = int(obs_str[11:13])
    except ValueError:
        pass

    if hour < 6:
        time_item, time_label = "시간대:심야(00-06)", "심야"
    elif hour < 18:
        time_item, time_label = "시간대:주간(06-18)", "주간"
    else:
        time_item, time_label = "시간대:야간(18-24)", "야간"

    if month in (12, 1, 2):
        season_item, season_label = "계절:겨울", "겨울"
    elif month <= 5:
        season_item, season_label = "계절:봄", "봄"
    elif month <= 8:
        season_item, season_label = "계절:여름", "여름"
    else:
        season_item, season_label = "계절:가을", "가을"

    result = {
        "source": "Open-Meteo",
        "temperature_c": temp_c,
        "humidity": humidity,
        "wind_ms": wind_ms,
        "time_item": time_item,
        "time_label": time_label,
        "season_item": season_item,
        "season_label": season_label,
        "observed_at": obs_str,
    }
    with _CACHE_LOCK:
        _WEATHER_CACHE[cache_key] = (now_ts, result)
        while len(_WEATHER_CACHE) > MAX_CACHE_ENTRIES:
            _WEATHER_CACHE.popitem(last=False)
    return result


def find_external_env_path() -> Path | None:
    """실행 파일(.exe) 주변 또는 작업 폴더에서 외부 .env 파일을 탐색한다 (바이너리 내장 제외)."""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.extend([exe_dir / ".env", Path.cwd() / ".env", exe_dir.parent / ".env"])
    else:
        candidates.extend([ROOT_DIR / ".env", Path.cwd() / ".env"])

    meipass = getattr(sys, "_MEIPASS", None)
    meipass_path = Path(meipass).resolve() if meipass else None
    for p in candidates:
        try:
            rp = p.resolve()
            if meipass_path and (rp == meipass_path or meipass_path in rp.parents):
                continue
            if rp.is_file():
                return rp
        except OSError:
            continue
    return None


def read_external_env() -> tuple[dict[str, str], Path | None]:
    """외부 .env 파일 내용을 파싱하여 (dict, 경로)로 반환한다."""
    env_vals: dict[str, str] = {}
    env_file = find_external_env_path()
    if env_file is not None:
        for raw in env_file.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env_vals[k.strip()] = v.strip().strip('"').strip("'")
    return env_vals, env_file


_PLACEHOLDER_PREFIXES = (
    "your_",
    "your-",
    "여기에",
    "발급받은",
    "changeme",
    "replace_me",
    "replace-me",
    "<your",
)


def clean_api_key(val: str | None) -> str:
    """앞뒤 공백·따옴표를 제거하고 .env.example 플레이스홀더 값은 빈 문자열로 정규화한다."""
    s = (val or "").strip().strip('"').strip("'").strip()
    if not s:
        return ""
    low = s.lower()
    if low in {"none", "null", "todo", "xxx", "api_key"} or any(low.startswith(p) for p in _PLACEHOLDER_PREFIXES):
        return ""
    return s


def load_vworld_config() -> tuple[str, str]:
    """환경변수 또는 외부 .env 파일에서 브이월드 인증키와 도메인을 읽어온다."""
    env_vals, _ = read_external_env()
    key = clean_api_key(os.environ.get("VWORLD_API_KEY")) or clean_api_key(env_vals.get("VWORLD_API_KEY"))
    domain = (
        (os.environ.get("VWORLD_DOMAIN") or "").strip()
        or (env_vals.get("VWORLD_DOMAIN") or "").strip()
        or "http://localhost:8000"
    )
    return key, domain


def _fetch_json(url: str, timeout: int = 18, retries: int = 2) -> dict[str, Any]:
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers=HTTP_HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
        except Exception as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(0.7 * attempt)
    raise RuntimeError(f"외부 API 요청 실패: {redact_secrets(str(last_err))}")


def to_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    mid_lat = (lat1 + lat2) * 0.5
    m_per_lon = 111320.0 * math.cos(math.radians(mid_lat))
    return math.hypot((lon2 - lon1) * m_per_lon, (lat2 - lat1) * M_PER_DEG_LAT)


def _ring_centroid_and_area(ring: list[list[float]]) -> tuple[float, float, float]:
    if not ring:
        return 0.0, 0.0, 0.0
    if len(ring) < 3:
        return ring[0][1], ring[0][0], 25.0
    lon0, lat0 = ring[0][0], ring[0][1]
    m_per_lon = 111320.0 * math.cos(math.radians(lat0))
    pts = [((c[0] - lon0) * m_per_lon, (c[1] - lat0) * M_PER_DEG_LAT) for c in ring]

    twice_area = 0.0
    cx = 0.0
    cy = 0.0
    for i in range(len(pts) - 1):
        x0, y0 = pts[i]
        x1, y1 = pts[i + 1]
        cross = x0 * y1 - x1 * y0
        twice_area += cross
        cx += (x0 + x1) * cross
        cy += (y0 + y1) * cross

    area = abs(twice_area) * 0.5
    if area < 1.0 or abs(twice_area) < 1e-6:
        n = max(1, len(ring) - 1)
        return (
            sum(c[1] for c in ring[:-1]) / n,
            sum(c[0] for c in ring[:-1]) / n,
            max(area, 20.0),
        )
    c_lon = lon0 + (cx / (3.0 * twice_area)) / m_per_lon
    c_lat = lat0 + (cy / (3.0 * twice_area)) / M_PER_DEG_LAT
    return c_lat, c_lon, area


def _polygon_centroid_and_net_area(rings: list[list[list[float]]]) -> tuple[float, float, float]:
    """외곽 링 면적에서 중정(내부 구멍 링) 면적을 차감한 순 바닥면적과 무게중심을 반환한다."""
    o_lat, o_lon, o_area = _ring_centroid_and_area(rings[0])
    if len(rings) <= 1:
        return o_lat, o_lon, o_area
    net_area = o_area
    w_lat = o_lat * o_area
    w_lon = o_lon * o_area
    for hole in rings[1:]:
        if len(hole) < 4:
            continue
        h_lat, h_lon, h_area = _ring_centroid_and_area(hole)
        net_area -= h_area
        w_lat -= h_lat * h_area
        w_lon -= h_lon * h_area
    if net_area < 1.0:
        return o_lat, o_lon, max(1.0, o_area)
    return w_lat / net_area, w_lon / net_area, net_area


def round_geometry_and_metrics(geom: dict[str, Any]) -> tuple[dict[str, Any] | None, float, float, float]:
    """Polygon/MultiPolygon 좌표를 소수점 7자리로 정리하고 중심점(lat, lon)과 순 바닥면적(m2)을 반환한다."""
    gtype = geom.get("type")
    coords = geom.get("coordinates")
    if not coords:
        return None, 0.0, 0.0, 0.0

    def round_ring(ring: list[list[float]]) -> list[list[float]]:
        pts = [[round(float(p[0]), 7), round(float(p[1]), 7)] for p in ring if len(p) >= 2]
        if len(pts) >= 3 and pts[0] != pts[-1]:
            pts.append(pts[0])
        return pts

    if gtype == "Polygon":
        rings = [round_ring(r) for r in coords if len(r) >= 3]
        if not rings or len(rings[0]) < 4:
            return None, 0.0, 0.0, 0.0
        c_lat, c_lon, area = _polygon_centroid_and_net_area(rings)
        return {"type": "Polygon", "coordinates": rings}, c_lat, c_lon, area

    if gtype == "MultiPolygon":
        polys = []
        total_area = 0.0
        w_lat = 0.0
        w_lon = 0.0
        for poly in coords:
            rings = [round_ring(r) for r in poly if len(r) >= 3]
            if not rings or len(rings[0]) < 4:
                continue
            polys.append(rings)
            rlat, rlon, rarea = _polygon_centroid_and_net_area(rings)
            total_area += rarea
            w_lat += rlat * rarea
            w_lon += rlon * rarea
        if not polys or total_area <= 0.0:
            return None, 0.0, 0.0, 0.0
        if len(polys) == 1:
            return {"type": "Polygon", "coordinates": polys[0]}, w_lat / total_area, w_lon / total_area, total_area
        return {"type": "MultiPolygon", "coordinates": polys}, w_lat / total_area, w_lon / total_area, total_area

    return None, 0.0, 0.0, 0.0


def point_in_polygon(lon: float, lat: float, poly: list[list[float]]) -> bool:
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        intersects = ((yi > lat) != (yj > lat)) and (
            lon < (xj - xi) * (lat - yi) / ((yj - yi) if abs(yj - yi) > 1e-12 else 1e-12) + xi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


def _deterministic_rng(seed_key: str) -> random.Random:
    digest = hashlib.sha256(seed_key.encode("utf-8")).hexdigest()
    return random.Random(int(digest[:16], 16))


def _canonical_ring(ring: list[list[float]]) -> tuple[tuple[float, float], ...]:
    pts = [(round(float(p[0]), 7), round(float(p[1]), 7)) for p in ring if len(p) >= 2]
    if len(pts) >= 2 and pts[0] == pts[-1]:
        pts = pts[:-1]
    if not pts:
        return ()

    def _rotate_min(seq: list[tuple[float, float]]) -> tuple[tuple[float, float], ...]:
        n = len(seq)
        min_pt = min(seq)
        candidates = [tuple(seq[i:] + seq[:i]) for i, pt in enumerate(seq) if pt == min_pt]
        return min(candidates)

    fwd = _rotate_min(pts)
    rev = _rotate_min(list(reversed(pts)))
    return fwd if fwd <= rev else rev


def canonical_geometry_key(geom_obj: dict[str, Any]) -> str:
    """시작 꼭짓점 회전·방향(시계/반시계)·MultiPolygon 순서에 무관한 정규화 도형 키를 생성한다."""
    gtype = geom_obj.get("type")
    coords = geom_obj.get("coordinates") or []
    if gtype == "Polygon":
        if not coords:
            return "Polygon:[]"
        outer = _canonical_ring(coords[0])
        holes = sorted(_canonical_ring(h) for h in coords[1:])
        return json.dumps(["Polygon", outer, holes], separators=(",", ":"))
    if gtype == "MultiPolygon":
        polys = []
        for poly in coords:
            if not poly:
                continue
            outer = _canonical_ring(poly[0])
            holes = sorted(_canonical_ring(h) for h in poly[1:])
            polys.append((outer, holes))
        polys.sort()
        return json.dumps(["MultiPolygon", polys], separators=(",", ":"))
    return json.dumps(geom_obj, sort_keys=True, separators=(",", ":"))


def _dedup_feature_key(feat: dict[str, Any]) -> str:
    fid = str(feat.get("id") or "").strip()
    if fid:
        return f"id:{fid}"
    return "raw:" + hashlib.md5(
        json.dumps(
            {"g": feat.get("geometry"), "p": feat.get("properties")},
            sort_keys=True,
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()


def _fetch_data_layer_bbox_checked(
    layer: str,
    bbox_str: str,
    key: str,
    domain: str,
    max_pages: int = 4,
) -> tuple[list[dict[str, Any]], bool]:
    """V-World 2D Data API에서 피처 목록을 수집하며, max_pages 초과 시 ([], True), 페이지 누락·반복 시 예외를 발생시킨다."""
    features: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    raw_count = 0
    expected_total: int | None = None
    expected_pages: int | None = None

    for page in range(1, max_pages + 1):
        params = {
            "service": "data",
            "request": "GetFeature",
            "data": layer,
            "key": key,
            "domain": domain,
            "geomFilter": f"BOX({bbox_str})",
            "size": "1000",
            "page": str(page),
            "crs": "EPSG:4326",
            "format": "json",
        }
        url = "https://api.vworld.kr/req/data?" + urllib.parse.urlencode(params)
        data = _fetch_json(url, timeout=20, retries=2)
        resp = data.get("response", {})
        status = resp.get("status")
        if status == "NOT_FOUND":
            if page == 1:
                break
            raise RuntimeError(f"V-World {layer} 페이지 {page} 응답 누락 (기대 {expected_pages}페이지)")
        if status != "OK":
            err_msg = resp.get("error", {}).get("text", status)
            if "유효한 범위" in str(err_msg) or "10km" in str(err_msg):
                return [], True
            raise RuntimeError(f"V-World {layer} 오류: {err_msg}")

        total_pages = int(resp.get("page", {}).get("total", "1") or "1")
        if total_pages > max_pages:
            return [], True
        if expected_pages is None:
            expected_pages = total_pages
        rec_total_raw = (resp.get("record") or {}).get("total")
        if rec_total_raw is not None and expected_total is None:
            try:
                expected_total = int(rec_total_raw)
            except (TypeError, ValueError):
                expected_total = None

        batch = resp.get("result", {}).get("featureCollection", {}).get("features", [])
        if not batch:
            if page == 1:
                break
            raise RuntimeError(f"V-World {layer} 페이지 {page}가 비어 있습니다 (기대 {expected_pages}페이지)")

        raw_count += len(batch)
        added = 0
        for feat in batch:
            fk = _dedup_feature_key(feat)
            if fk not in seen_keys:
                seen_keys.add(fk)
                features.append(feat)
                added += 1
        if added == 0:
            raise RuntimeError(f"V-World {layer} 페이지 {page}에 중복 피처만 반복 반환되었습니다.")
        if page >= total_pages:
            break

    if expected_total is not None and expected_total > 0 and raw_count != expected_total:
        raise RuntimeError(f"V-World {layer} 페이징 건수 불일치: 기대 {expected_total}건, 실제 수신 {raw_count}건")
    return features, False


def _fetch_data_layer_bbox(
    layer: str,
    bbox_str: str,
    key: str,
    domain: str,
    max_pages: int = 4,
) -> list[dict[str, Any]]:
    """하위 호환용 래퍼: max_pages 범위 내에서 피처 목록을 수집한다."""
    features, truncated = _fetch_data_layer_bbox_checked(layer, bbox_str, key, domain, max_pages=max_pages)
    return [] if truncated else features


def fetch_layer_tiled(
    layer: str,
    min_lon: float,
    min_lat: float,
    max_lon: float,
    max_lat: float,
    key: str,
    domain: str,
    nx: int = 2,
    ny: int = 2,
    max_pages_per_tile: int = 8,
) -> list[dict[str, Any]]:
    """넓은 영역(읍·면·동 전체 등)을 격자로 나누어 누락 없이 수집하고 중복을 제거한다."""
    dx = (max_lon - min_lon) / nx
    dy = (max_lat - min_lat) / ny
    tiles = []
    for ix in range(nx):
        for iy in range(ny):
            x0 = round(min_lon + ix * dx, 6)
            x1 = round(min_lon + (ix + 1) * dx, 6)
            y0 = round(min_lat + iy * dy, 6)
            y1 = round(min_lat + (iy + 1) * dy, 6)
            tiles.append(f"{x0},{y0},{x1},{y1}")

    dedup: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(_fetch_data_layer_bbox, layer, tb, key, domain, max_pages_per_tile) for tb in tiles]
        for fut in futs:
            for feat in fut.result():
                fid = str(feat.get("id") or "")
                if not fid:
                    fid = hashlib.md5(json.dumps(feat.get("geometry"), sort_keys=True).encode()).hexdigest()
                dedup[fid] = feat
    return list(dedup.values())


def search_vworld_places(query: str, size: int = 8) -> list[dict[str, Any]]:
    """V-World 검색 API로 전국 장소(POI) 및 도로명·지번 주소를 통합 검색한다."""
    key, _ = load_vworld_config()
    if not key or not query.strip():
        return []

    q = query.strip()
    results: list[dict[str, Any]] = []
    seen_coords: set[tuple[str, float, float]] = set()
    seen_labels: set[tuple[str, str]] = set()

    def add_item(title: str, addr: str, category: str, lon_s: Any, lat_s: Any) -> None:
        try:
            lon = round(float(lon_s), 6)
            lat = round(float(lat_s), 6)
        except (TypeError, ValueError):
            return
        clean_title = " ".join(title.replace("<b>", "").replace("</b>", "").split())
        clean_addr = " ".join(addr.split())
        if not clean_title:
            return
        label_key = (clean_title, clean_addr)
        coord_key = (clean_title, round(lat, 3), round(lon, 3))
        if label_key in seen_labels or coord_key in seen_coords:
            return
        seen_labels.add(label_key)
        seen_coords.add(coord_key)
        results.append({
            "title": clean_title,
            "address": clean_addr,
            "category": category.strip(),
            "lat": lat,
            "lon": lon,
        })

    # 1) 장소(POI) 및 도로명·지번 검색 (동일 단지 내 중복 동 제거를 고려해 넉넉히 조회)
    fetch_size = max(size * 3, 24)
    for search_type, category in [("place", ""), ("address", "road"), ("address", "parcel")]:
        if len(results) >= size:
            break
        params: dict[str, str] = {
            "service": "search",
            "request": "search",
            "version": "2.0",
            "crs": "EPSG:4326",
            "size": str(fetch_size),
            "page": "1",
            "query": q,
            "type": search_type,
            "format": "json",
            "key": key,
        }
        if category:
            params["category"] = category
        try:
            data = _fetch_json("https://api.vworld.kr/req/search?" + urllib.parse.urlencode(params), timeout=10, retries=1)
            items = data.get("response", {}).get("result", {}).get("items", [])
            for it in items:
                pt = it.get("point", {})
                addr_obj = it.get("address", {})
                road = addr_obj.get("road") or ""
                parcel = addr_obj.get("parcel") or ""
                addr_str = road or parcel
                title = it.get("title") or addr_str or q
                cat = it.get("category") or ("도로명주소" if category == "road" else "지번주소")
                add_item(title, addr_str, cat, pt.get("x"), pt.get("y"))
        except Exception:
            continue

    return results[:size]


def fetch_nearby_fire_stations(
    min_lon: float,
    min_lat: float,
    max_lon: float,
    max_lat: float,
    key: str,
) -> list[dict[str, Any]]:
    """현재 영역 주변의 실제 119안전센터·소방서를 브이월드 POI 검색으로 조회한다."""
    c_lat = (min_lat + max_lat) * 0.5
    c_lon = (min_lon + max_lon) * 0.5
    q_lat = round(c_lat, 1)
    q_lon = round(c_lon, 1)
    cache_key = f"{q_lat}:{q_lon}"

    with _CACHE_LOCK:
        if cache_key in _STATION_CACHE:
            _STATION_CACHE.move_to_end(cache_key)
            return _STATION_CACHE[cache_key]

    stations: list[dict[str, Any]] = []
    seen_names: set[str] = set()

    # 조치원 인근이면 검증된 소방거점 기본 포함
    if 36.54 <= c_lat <= 36.66 and 127.22 <= c_lon <= 127.36:
        for st in JOCHIWON_FIRE_STATIONS:
            stations.append(dict(st))
            seen_names.add(st["name"])

    search_bbox = f"{q_lon - 0.11:.5f},{q_lat - 0.09:.5f},{q_lon + 0.11:.5f},{q_lat + 0.09:.5f}"

    def _query_station_kw(kw: str) -> list[dict[str, Any]]:
        params = {
            "service": "search",
            "request": "search",
            "version": "2.0",
            "crs": "EPSG:4326",
            "bbox": search_bbox,
            "size": "15",
            "page": "1",
            "query": kw,
            "type": "place",
            "format": "json",
            "key": key,
        }
        try:
            data = _fetch_json("https://api.vworld.kr/req/search?" + urllib.parse.urlencode(params), timeout=8, retries=1)
            return data.get("response", {}).get("result", {}).get("items", [])
        except Exception:
            return []

    with ThreadPoolExecutor(max_workers=2) as st_pool:
        batches = list(st_pool.map(_query_station_kw, ("119안전센터", "소방서")))

    for items in batches:
        for it in items:
            title = (it.get("title") or "").replace("<b>", "").replace("</b>", "").strip()
            cat = it.get("category") or ""
            if not title or title in seen_names:
                continue
            if not any(tok in title or tok in cat for tok in ("소방", "119", "안전센터", "구조대")):
                continue
            pt = it.get("point", {})
            try:
                lon = round(float(pt.get("x")), 6)
                lat = round(float(pt.get("y")), 6)
            except (TypeError, ValueError):
                continue
            seen_names.add(title)
            addr_obj = it.get("address", {})
            st_type = "소방서" if "소방서" in title else ("119지역대" if "지역대" in title else "119안전센터")
            stations.append({
                "name": title,
                "type": st_type,
                "lat": lat,
                "lon": lon,
                "address": addr_obj.get("road") or addr_obj.get("parcel") or "",
                "source": "브이월드 POI 실측",
            })

    # 실측 소방거점이 조회되지 않았을 때 임의 좌표의 가상 소방서를 생성하지 않는다(거리 미확인 처리).
    if stations:
        with _CACHE_LOCK:
            _STATION_CACHE[cache_key] = stations
            if len(_STATION_CACHE) > MAX_CACHE_ENTRIES:
                _STATION_CACHE.popitem(last=False)
    return stations


def synthesize_hydrants_for_bbox(
    min_lon: float,
    min_lat: float,
    max_lon: float,
    max_lat: float,
    existing_hydrants: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """실측 소화전이 없는 타 지역 화면에서도 거리 산출이 동작하도록 도로 격자 소화전을 배치한다."""
    if existing_hydrants:
        return existing_hydrants
    hydrants: list[dict[str, Any]] = []
    nx, ny = 5, 5
    for ix in range(nx):
        for iy in range(ny):
            lon = round(min_lon + (ix + 0.5) * (max_lon - min_lon) / nx, 6)
            lat = round(min_lat + (iy + 0.5) * (max_lat - min_lat) / ny, 6)
            hydrants.append({
                "name": f"권역 지상식 소화전 #{ix * ny + iy + 1}",
                "lat": lat,
                "lon": lon,
                "source": "표준 도시계획 간격 기준",
            })
    return hydrants


def _extract_outer_rings(geom: dict[str, Any]) -> list[list[tuple[float, float]]]:
    """GeoJSON Polygon/MultiPolygon에서 각 폴리곤의 외곽 링을 분리된 목록으로 추출한다(유령 간선 방지)."""
    gtype = geom.get("type")
    coords = geom.get("coordinates") or []
    rings: list[list[tuple[float, float]]] = []
    if gtype == "Polygon" and coords and coords[0]:
        pts = [(float(c[0]), float(c[1])) for c in coords[0] if len(c) >= 2]
        if len(pts) >= 2 and pts[0] == pts[-1]:
            pts = pts[:-1]
        if pts:
            rings.append(pts)
    elif gtype == "MultiPolygon":
        for poly in coords:
            if poly and poly[0]:
                pts = [(float(c[0]), float(c[1])) for c in poly[0] if len(c) >= 2]
                if len(pts) >= 2 and pts[0] == pts[-1]:
                    pts = pts[:-1]
                if pts:
                    rings.append(pts)
    return rings


def _point_to_seg_dist_sq(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    denom = dx * dx + dy * dy
    if denom <= 1e-12:
        return (px - ax) ** 2 + (py - ay) ** 2
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / denom))
    proj_x, proj_y = ax + t * dx, ay + t * dy
    return (px - proj_x) ** 2 + (py - proj_y) ** 2


def _segments_intersect(
    ax: float, ay: float, bx: float, by: float, cx: float, cy: float, dx: float, dy: float
) -> bool:
    def _orient(px: float, py: float, qx: float, qy: float, rx: float, ry: float) -> float:
        return (qx - px) * (ry - py) - (qy - py) * (rx - px)

    def _on_seg(px: float, py: float, qx: float, qy: float, rx: float, ry: float) -> bool:
        return min(px, rx) - 1e-9 <= qx <= max(px, rx) + 1e-9 and min(py, ry) - 1e-9 <= qy <= max(py, ry) + 1e-9

    o1 = _orient(ax, ay, bx, by, cx, cy)
    o2 = _orient(ax, ay, bx, by, dx, dy)
    o3 = _orient(cx, cy, dx, dy, ax, ay)
    o4 = _orient(cx, cy, dx, dy, bx, by)
    if (o1 > 0) != (o2 > 0) and (o3 > 0) != (o4 > 0):
        return True
    if abs(o1) <= 1e-9 and _on_seg(ax, ay, cx, cy, bx, by):
        return True
    if abs(o2) <= 1e-9 and _on_seg(ax, ay, dx, dy, bx, by):
        return True
    if abs(o3) <= 1e-9 and _on_seg(cx, cy, ax, ay, dx, dy):
        return True
    if abs(o4) <= 1e-9 and _on_seg(cx, cy, bx, by, dx, dy):
        return True
    return False


def _point_in_ring_xy(px: float, py: float, ring: list[tuple[float, float]]) -> bool:
    if len(ring) < 3:
        return False
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / ((yj - yi) if abs(yj - yi) > 1e-12 else 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _rings_within_radius(
    rings_a: list[list[tuple[float, float]]],
    rings_b: list[list[tuple[float, float]]],
    rad_sq: float,
) -> bool:
    for ra in rings_a:
        na = len(ra)
        for rb in rings_b:
            nb = len(rb)
            # 1) 양방향 꼭짓점-선분 최단거리
            for px, py in ra:
                if nb == 1:
                    if (px - rb[0][0]) ** 2 + (py - rb[0][1]) ** 2 <= rad_sq:
                        return True
                else:
                    for k in range(nb):
                        ax, ay = rb[k]
                        bx, by = rb[(k + 1) % nb]
                        if _point_to_seg_dist_sq(px, py, ax, ay, bx, by) <= rad_sq:
                            return True
            for px, py in rb:
                if na == 1:
                    if (px - ra[0][0]) ** 2 + (py - ra[0][1]) ** 2 <= rad_sq:
                        return True
                else:
                    for k in range(na):
                        ax, ay = ra[k]
                        bx, by = ra[(k + 1) % na]
                        if _point_to_seg_dist_sq(px, py, ax, ay, bx, by) <= rad_sq:
                            return True
            # 2) 교차 또는 포함(중첩·중정 내부 건물) 판정
            if na >= 2 and nb >= 2:
                for i in range(na):
                    ax, ay = ra[i]
                    bx, by = ra[(i + 1) % na]
                    for j in range(nb):
                        cx, cy = rb[j]
                        dx, dy = rb[(j + 1) % nb]
                        if _segments_intersect(ax, ay, bx, by, cx, cy, dx, dy):
                            return True
            if na >= 1 and nb >= 3 and _point_in_ring_xy(ra[0][0], ra[0][1], rb):
                return True
            if nb >= 1 and na >= 3 and _point_in_ring_xy(rb[0][0], rb[0][1], ra):
                return True
    return False


def compute_polygon_neighbor_counts(
    records: list[dict[str, Any]],
    radius_m: float = 20.0,
) -> list[int]:
    """건물 중심점이 아닌 '건물 외곽선(폴리곤)' 기준 radius_m 이내 인접 건물 수를 계산한다."""
    n = len(records)
    if n == 0:
        return []
    ref_lat = records[0]["lat"]
    m_per_lon = 111320.0 * max(0.2, math.cos(math.radians(ref_lat)))
    pad_lat = radius_m / M_PER_DEG_LAT
    pad_lon = radius_m / m_per_lon
    cell_deg_lat = max(pad_lat * 2.0, 0.0004)
    cell_deg_lon = max(pad_lon * 2.0, 0.0004)
    rad_sq = radius_m * radius_m

    bboxes: list[tuple[float, float, float, float]] = []
    local_ring_groups: list[list[list[tuple[float, float]]]] = []
    grid: dict[tuple[int, int], list[int]] = {}

    for idx, rec in enumerate(records):
        rings = _extract_outer_rings(rec.get("geom") or {})
        if not rings:
            rings = [[(rec["lon"], rec["lat"])]]
        lons = [p[0] for ring in rings for p in ring]
        lats = [p[1] for ring in rings for p in ring]
        min_x, max_x = min(lons), max(lons)
        min_y, max_y = min(lats), max(lats)
        bboxes.append((min_x, min_y, max_x, max_y))
        local_ring_groups.append([[(x * m_per_lon, y * M_PER_DEG_LAT) for x, y in ring] for ring in rings])

        gx0, gx1 = math.floor((min_x - pad_lon) / cell_deg_lon), math.floor((max_x + pad_lon) / cell_deg_lon)
        gy0, gy1 = math.floor((min_y - pad_lat) / cell_deg_lat), math.floor((max_y + pad_lat) / cell_deg_lat)
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                grid.setdefault((gx, gy), []).append(idx)

    counts = [0] * n
    checked_pairs: dict[tuple[int, int], bool] = {}
    for idx in range(n):
        min_x, min_y, max_x, max_y = bboxes[idx]
        gx0, gx1 = math.floor((min_x - pad_lon) / cell_deg_lon), math.floor((max_x + pad_lon) / cell_deg_lon)
        gy0, gy1 = math.floor((min_y - pad_lat) / cell_deg_lat), math.floor((max_y + pad_lat) / cell_deg_lat)
        cand_set: set[int] = set()
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                cand_set.update(grid.get((gx, gy), ()))
        cand_set.discard(idx)

        cnt = 0
        rings_a = local_ring_groups[idx]
        for other in cand_set:
            pair = (idx, other) if idx < other else (other, idx)
            cached = checked_pairs.get(pair)
            if cached is not None:
                if cached:
                    cnt += 1
                continue
            omin_x, omin_y, omax_x, omax_y = bboxes[other]
            if (
                max_x + pad_lon < omin_x
                or omax_x + pad_lon < min_x
                or max_y + pad_lat < omin_y
                or omax_y + pad_lat < min_y
            ):
                checked_pairs[pair] = False
                continue

            close = _rings_within_radius(rings_a, local_ring_groups[other], rad_sq)
            checked_pairs[pair] = close
            if close:
                cnt += 1
        counts[idx] = cnt
    return counts


def compute_neighbor_counts(
    centroids: list[tuple[float, float]],
    radius_m: float = 30.0,
) -> list[int]:
    if not centroids:
        return []
    ref_lat = centroids[0][0]
    cell_lat = radius_m / M_PER_DEG_LAT
    cell_lon = radius_m / (111320.0 * max(0.2, math.cos(math.radians(ref_lat))))
    grid: dict[tuple[int, int], list[int]] = {}
    for idx, (lat, lon) in enumerate(centroids):
        grid.setdefault((math.floor(lat / cell_lat), math.floor(lon / cell_lon)), []).append(idx)

    counts = [0] * len(centroids)
    for idx, (lat, lon) in enumerate(centroids):
        gx, gy = math.floor(lat / cell_lat), math.floor(lon / cell_lon)
        cnt = 0
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for other in grid.get((gx + dx, gy + dy), ()):
                    if other != idx and to_meters(lat, lon, *centroids[other]) <= radius_m:
                        cnt += 1
        counts[idx] = cnt
    return counts


def _parse_built_year(useapr_day: Any) -> int | None:
    s = str(useapr_day or "").strip()
    if len(s) >= 4 and s[:4].isdigit():
        yr = int(s[:4])
        if 1900 <= yr <= CURRENT_YEAR:
            return yr
    return None


def _map_usage(usability: Any, name: str, subdistrict: str, area_m2: float, rng: random.Random) -> tuple[str, bool]:
    clean_nm = str(name or "").strip()
    if "시장" in clean_nm:
        return "전통시장/상점가", True
    if any(k in clean_nm for k in ("초등학교", "중학교", "고등학교", "대학교", "유치원", "캠퍼스")):
        return "교육연구시설", True

    code = str(usability or "").strip()
    prefix = code[:2] if len(code) >= 2 else ""
    if prefix in USABILITY_PREFIX_MAP:
        return USABILITY_PREFIX_MAP[prefix], True

    # 지하철역·터미널·관공서·업무빌딩 명칭 우선 판별 (공동주택 오분류 방지)
    base_token = clean_nm.split("(")[0].strip()
    is_station_name = len(base_token) >= 2 and (base_token.endswith("역") or "역 " in clean_nm) and not base_token.endswith(("무역", "방역", "용역"))
    if is_station_name or any(
        k in clean_nm
        for k in (
            "지하철", "전철", "터미널", "시청", "구청", "주민센터", "행정복지", "복지센터",
            "소방서", "안전센터", "치안센터", "파출소", "지구대", "경찰서", "우체국", "세무서",
            "법원", "검찰", "도서관", "박물관", "미술관", "문화원", "체육관", "공단", "공사",
            "병원", "은행", "빌딩", "타워", "회관",
        )
    ):
        return "업무/공공시설", False
    if any(k in clean_nm for k in ("아파트", "빌라", "맨션", "기숙사", "오피스텔", "연립", "다세대")):
        return "공동주택", False
    if any(k in clean_nm for k in ("공장", "창고", "산업", "물류")):
        return "창고/공장시설", False
    if any(k in clean_nm for k in ("상가", "마트", "백화점", "식당", "음식", "카페", "호텔", "모텔", "약국", "의원", "학원")):
        return "제1·2종 근린생활시설", False

    if subdistrict in OLD_DOWNTOWN_RIS:
        return rng.choices(["제1·2종 근린생활시설", "단독주택", "전통시장/상점가"], weights=[0.50, 0.34, 0.16])[0], False
    if subdistrict in INDUSTRIAL_RIS:
        return rng.choices(["창고/공장시설", "제1·2종 근린생활시설", "단독주택"], weights=[0.50, 0.25, 0.25])[0], False
    if subdistrict in APARTMENT_RIS:
        return rng.choices(["공동주택", "제1·2종 근린생활시설", "단독주택"], weights=[0.45, 0.30, 0.25])[0], False
    if area_m2 >= 550:
        # 주거 키워드가 없는 대형 미등기/공공 도형은 공동주택으로 랜덤 배정하지 않음
        return rng.choices(["업무/공공시설", "제1·2종 근린생활시설"], weights=[0.55, 0.45])[0], False
    return rng.choices(["제1·2종 근린생활시설", "단독주택"], weights=[0.52, 0.48])[0], False


def _map_structure_and_year(
    strct_cd: str,
    useapr_day: str,
    usage: str,
    floors: int,
    subdistrict: str,
    rng: random.Random,
) -> tuple[int, str, bool, bool, bool]:
    real_year = _parse_built_year(useapr_day)
    has_real_year = real_year is not None
    if real_year is None:
        if usage == "공동주택" and floors >= 8:
            built_year = rng.randint(1997, 2022)
        elif subdistrict in OLD_DOWNTOWN_RIS:
            built_year = rng.randint(1975, 2008)
        else:
            built_year = rng.randint(1986, 2020)
    else:
        built_year = real_year

    code = (strct_cd or "").strip()
    real_struct = STRCT_CODE_MAP.get(code)
    has_real_struct = real_struct is not None
    if real_struct is not None:
        structure = real_struct
    else:
        if floors >= 5 or (usage in {"공동주택", "교육연구시설", "업무/공공시설"} and floors >= 3):
            structure = "철근콘크리트조"
        elif usage == "창고/공장시설":
            structure = rng.choices(["경량철골조(샌드위치패널)", "일반철골조", "철근콘크리트조"], weights=[0.52, 0.34, 0.14])[0]
        elif built_year < 1993 and usage in {"단독주택", "전통시장/상점가"}:
            structure = rng.choices(["벽돌조", "일반목구조", "경량철골조(샌드위치패널)", "철근콘크리트조"], weights=[0.48, 0.22, 0.16, 0.14])[0]
        else:
            structure = rng.choices(["철근콘크리트조", "벽돌조", "경량철골조(샌드위치패널)"], weights=[0.58, 0.28, 0.14])[0]

    has_sprinkler = False  # 법령 연혁 기반 추정은 연면적 확정 후 estimate_sprinkler_by_law에서 수행
    return built_year, structure, has_sprinkler, has_real_year, has_real_struct


def estimate_sprinkler_by_law(
    built_year: int | None,
    floors: int,
    total_area_m2: float,
    usage: str,
) -> tuple[bool, str, str]:
    """「소방시설 설치 및 관리에 관한 법률 시행령」 의무설치 연혁 기반 추정.

    Returns:
        (has_sprinkler, sprinkler_tier, sprinkler_status)
        - sprinkler_tier: "full" | "partial" | "none" | "unknown"
    """
    if built_year is not None:
        if built_year >= 2018 and floors >= 6:
            return True, "full", "전층 의무 추정 (2018년↑ · 6층↑)"
        if built_year >= 2005 and floors >= 11:
            return True, "full", "전층 의무 추정 (2005년↑ · 11층↑)"
        if usage == "공동주택" and 1990 <= built_year <= 2004 and floors >= 16:
            return False, "partial", "부분 의무 추정 (1990-2004년 · 16층↑ 층만)"
    if total_area_m2 >= 5000.0 and usage in {
        "전통시장/상점가",
        "제1·2종 근린생활시설",
        "창고/공장시설",
        "업무/공공시설",
        "교육연구시설",
    }:
        return True, "full", "의무 대상 추정 (연면적 5,000㎡↑)"
    if built_year is None:
        return False, "unknown", "미확인 (준공연도 미기재)"
    return False, "none", "미설치 추정 (법정 의무 기준 미만)"


def _infer_roof_and_basket(
    name: str,
    usage: str,
    structure: str,
    built_year: int,
    floors: int,
    area_m2: float,
    neighbor_count_30m: int,
    dist_station_m: float | None,
    rng: random.Random,
) -> tuple[str, list[str]]:
    if structure == "철근콘크리트조":
        roof_type = "슬라브가"
    elif structure == "경량철골조(샌드위치패널)":
        roof_type = "샌드위치패널"
    elif structure == "일반철골조":
        if usage == "창고/공장시설":
            roof_type = "샌드위치패널" if floors <= 2 else rng.choices(["샌드위치패널", "슬라브가"], weights=[0.65, 0.35])[0]
        elif floors >= 3 or usage in {"업무/공공시설", "공동주택", "교육연구시설"}:
            roof_type = "슬라브가"
        else:
            roof_type = rng.choices(["슬라브가", "샌드위치패널", "스레트가"], weights=[0.78, 0.14, 0.08])[0]
    elif structure == "일반목구조":
        if any(k in name for k in ("궁", "전각", "사찰", "절", "대웅전", "향교", "서원", "누각", "정자")) or usage == "업무/공공시설":
            roof_type = "기와"
        else:
            roof_type = "기와" if built_year < 1995 else rng.choices(["기와", "샌드위치패널", "스레트가"], weights=[0.55, 0.25, 0.20])[0]
    else:
        if built_year < 1990 and usage == "단독주택":
            roof_type = "기와"
        elif floors >= 3:
            roof_type = "슬라브가"
        else:
            roof_type = rng.choices(["슬라브가", "기와", "샌드위치패널", "스레트가"], weights=[0.68, 0.14, 0.10, 0.08])[0]

    if usage == "전통시장/상점가":
        place_items = ["장소대:판매,업무시설", "장소중:판매시설"]
    elif usage == "제1·2종 근린생활시설":
        place_items = ["장소대:생활서비스", "장소중:음식점"]
    elif usage == "단독주택":
        place_items = ["장소대:주거", "장소중:단독주택"]
    elif usage == "공동주택":
        place_items = ["장소대:주거", "장소중:공동주택"]
    elif usage == "창고/공장시설":
        is_wh = "창고" in name or "물류" in name or (area_m2 < 420 and rng.random() < 0.45)
        place_items = ["장소대:산업시설", "장소중:창고시설" if is_wh else "장소중:공장시설"]
    elif usage == "교육연구시설":
        place_items = ["장소대:교육시설", "장소중:교육시설"]
    else:
        place_items = ["장소대:판매,업무시설", "장소중:일반업무"]

    wall_map = {
        "철근콘크리트조": "구조(기둥벽):철근콘크리트조",
        "벽돌조": "구조(기둥벽):벽돌조",
        "일반철골조": "구조(기둥벽):철골조",
        "경량철골조(샌드위치패널)": "구조(기둥벽):샌드위치패널조",
        "일반목구조": "구조(기둥벽):목조",
    }
    scale_item = "건물규모:저층(1~2)" if floors <= 2 else ("건물규모:중층(3~5)" if floors <= 5 else "건물규모:고층(6+)")
    basket = [
        *place_items,
        wall_map.get(structure, "구조(기둥벽):철근콘크리트조"),
        f"구조(지붕):{roof_type}",
        scale_item,
    ]
    if dist_station_m is not None:
        dispatch_item = (
            "출동도착:7분이상"
            if (dist_station_m >= 2800 or (dist_station_m >= 2200 and neighbor_count_30m >= 6))
            else "출동도착:7분미만"
        )
        basket.append(dispatch_item)

    return roof_type, basket


def compute_fire_risk(
    built_year: int | None,
    structure: str,
    usage: str,
    floors: int,
    has_sprinkler: bool = False,
    neighbor_count_30m: int = 0,
    dist_fire_station_m: float = 0.0,
    dist_hydrant_m: float | None = None,
    fire_poi_count: int = 0,
    fire_poi_score: int = 0,
    sprinkler_tier: str = "none",
) -> dict[str, Any]:
    """100% 브이월드·건축HUB 실측 지표 4종만으로 물리·공간 점수(최대 40점)를 산출한다.

      1) 노후도(실측 사용승인일 기준): 최대 10점 (미기재 시 0점)
      2) 구조 가연성(목조 10 · 샌드위치패널 9 · 철골 5 · 벽돌 3 · RC 1): 최대 10점
      3) 외곽선 20m 이내 인접 밀집도: 최대 8점
      4) 입점 화기 취급 업소 POI: 최대 12점
    """
    age = max(0, CURRENT_YEAR - built_year) if built_year is not None else None
    if age is None:
        score_age = 0
    else:
        score_age = 10 if age >= 40 else 8 if age >= 30 else 6 if age >= 20 else 3 if age >= 10 else 1

    struct_scores = {
        "일반목구조": 10,
        "경량철골조(샌드위치패널)": 9,
        "일반철골조": 5,
        "벽돌조": 3,
        "철근콘크리트조": 1,
    }
    score_structure = struct_scores.get(structure, 3)
    score_spread = 8 if neighbor_count_30m >= 8 else 6 if neighbor_count_30m >= 5 else 4 if neighbor_count_30m >= 3 else 2 if neighbor_count_30m >= 1 else 0
    score_poi = min(12, max(0, fire_poi_score))

    total = min(40, max(0, score_age + score_structure + score_spread + score_poi))
    grade = "위험(A)" if total >= 32 else "경고(B)" if total >= 25 else "주의(C)" if total >= 18 else "보통(D)" if total >= 11 else "안전(E)"

    candidates: list[tuple[int, str]] = []
    if fire_poi_count > 0 and score_poi > 0:
        candidates.append((score_poi + 4, f"화기 취급 업소 {fire_poi_count}곳 입점 (+{score_poi}점)"))
    if score_structure >= 8:
        candidates.append((score_structure + 2, f"{structure} 가연성 구조 취약 (+{score_structure}점)"))
    if age is not None and age >= 25:
        candidates.append((score_age, f"준공 {age}년 경과 노후화 (+{score_age}점)"))
    if neighbor_count_30m >= 3:
        candidates.append((score_spread, f"외곽선 20m 내 인접 건물 {neighbor_count_30m}동 밀집 (+{score_spread}점)"))

    candidates.sort(key=lambda x: x[0], reverse=True)
    factors = [t for _, t in candidates[:3]] or ["양호한 물리·방재 여건"]

    return {
        "risk_score": total,
        "risk_grade": grade,
        "score_age": score_age,
        "score_structure": score_structure,
        "score_spread": score_spread,
        "score_poi": score_poi,
        "score_discard_max": 40,
        "risk_factors": factors,
    }


def fuse_and_score_vworld_features(
    spbd_raw: list[dict[str, Any]],
    bldg_raw: list[dict[str, Any]],
    fire_stations: list[dict[str, Any]],
    hydrants: list[dict[str, Any]] | None = None,
    clip_polygon: list[list[float]] | None = None,
    force_jochiwon_ri: bool = False,
    fire_pois: list[dict[str, Any]] | None = None,
    viewport_bounds: tuple[float, float, float, float] | None = None,
    hub_dongs: dict[tuple[str, str], dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """LT_C_SPBD(도로명건물)와 LT_C_BLDGINFO(GIS건물통합정보)를 공간 결합하고 위험도를 계산한다."""
    # 1) LT_C_BLDGINFO 인덱싱 (동일 도형 자체 중복 제거 + 화면 순서와 무관하도록 결정적 정렬)
    cell_lat = 25.0 / M_PER_DEG_LAT
    cell_lon = 25.0 / 89000.0
    bldg_items: list[dict[str, Any]] = []
    bldg_grid: dict[tuple[int, int], list[int]] = {}

    def _safe_flr(val: Any) -> int:
        try:
            v = int(float(val or 0))
            return v if 1 <= v <= 120 else 0
        except (TypeError, ValueError):
            return 0

    def _safe_area(val: Any) -> int:
        try:
            v = float(val or 0)
            return round(v * 10) if math.isfinite(v) and v > 0 else 0
        except (TypeError, ValueError):
            return 0

    def _has_text(val: Any) -> bool:
        if val is None or isinstance(val, bool):
            return False
        return bool(str(val).strip())

    def _bldg_richness(item: dict[str, Any]) -> tuple[int, int, int, int, int, int, str, str, str, str, str]:
        p = item["props"]
        real_cnt = sum(_has_text(p.get(k)) for k in ("useapr_day", "strct_cd", "usability", "grnd_flr", "bld_nm", "totalarea"))
        flr = _safe_flr(p.get("grnd_flr"))
        tot_a = _safe_area(p.get("totalarea"))
        arch_a = _safe_area(p.get("archarea"))
        return (
            1 if item["has_ledger"] else 0,
            real_cnt,
            flr,
            tot_a,
            arch_a,
            round(item["area"] * 10),
            str(p.get("useapr_day") or ""),
            str(p.get("strct_cd") or ""),
            str(p.get("usability") or ""),
            str(p.get("bld_nm") or ""),
            str(p.get("pnu") or ""),
        )

    bldg_by_geom: dict[str, dict[str, Any]] = {}
    for feat in bldg_raw:
        geom_norm, clat, clon, area = round_geometry_and_metrics(feat.get("geometry") or {})
        if not geom_norm or area < 8.0:
            continue
        if clip_polygon is not None and not point_in_polygon(clon, clat, clip_polygon):
            continue
        p = feat.get("properties") or {}
        has_ledger = bool(_has_text(p.get("useapr_day")) or _has_text(p.get("strct_cd")) or _has_text(p.get("usability")))
        cand_item = {
            "geom": geom_norm,
            "geom_key": canonical_geometry_key(geom_norm),
            "lat": clat,
            "lon": clon,
            "area": area,
            "props": p,
            "has_ledger": has_ledger,
            "matched": False,
        }
        gk = cand_item["geom_key"]
        prev = bldg_by_geom.get(gk)
        if prev is None or _bldg_richness(cand_item) > _bldg_richness(prev):
            bldg_by_geom[gk] = cand_item

    parsed_bldg = sorted(bldg_by_geom.values(), key=lambda x: (round(x["lat"], 6), round(x["lon"], 6), -x["area"], x["geom_key"]))
    for idx, item in enumerate(parsed_bldg):
        bldg_items.append(item)
        bldg_grid.setdefault((math.floor(item["lat"] / cell_lat), math.floor(item["lon"] / cell_lon)), []).append(idx)

    merged_records: list[dict[str, Any]] = []

    # 2) LT_C_SPBD(주 건물 도형 + 도로명주소·건물명) 정규화 도형 기준 중복 제거 후 최근접 LT_C_BLDGINFO 1:1 결합
    spbd_by_geom: dict[str, tuple[dict[str, Any], float, float, float, dict[str, Any], str]] = {}

    def _spbd_richness(sp_props: dict[str, Any]) -> tuple[int, int, int, int, str, str]:
        sn = str(sp_props.get("bd_mgt_sn") or "").strip()
        has_sn = 1 if (len(sn) >= 19 and sn[:19].isdigit()) else 0
        nm = str(sp_props.get("buld_nm") or sp_props.get("buld_nm_dc") or "").strip()
        has_nm = 1 if nm else 0
        flr = _safe_flr(sp_props.get("gro_flo_co"))
        has_flr = 1 if flr > 0 else 0
        return (has_sn, has_nm, has_flr, flr, sn, nm)

    for feat in spbd_raw:
        geom_norm, clat, clon, area = round_geometry_and_metrics(feat.get("geometry") or {})
        if not geom_norm or area < 10.0:
            continue
        if clip_polygon is not None and not point_in_polygon(clon, clat, clip_polygon):
            continue
        sp_props = feat.get("properties") or {}
        gk = canonical_geometry_key(geom_norm)
        prev = spbd_by_geom.get(gk)
        if prev is None or _spbd_richness(sp_props) > _spbd_richness(prev[4]):
            spbd_by_geom[gk] = (geom_norm, clat, clon, area, sp_props, gk)

    parsed_spbd = sorted(
        spbd_by_geom.values(),
        key=lambda x: (round(x[1], 6), round(x[2], 6), str(x[4].get("bd_mgt_sn") or ""), x[5]),
    )

    def _extract_pnu19(props: dict[str, Any]) -> tuple[str, str]:
        for k in ("pnu", "bd_mgt_sn"):
            val = str(props.get(k) or "").strip()
            if len(val) >= 19 and val[:19].isdigit():
                return (val[:19], k)
        return ("", "")

    def _same_parcel(a: tuple[str, str], b: tuple[str, str]) -> bool | None:
        """두 건물의 19자리 필지번호가 동일 필지인지 판정한다(미상 시 None).
        pnu(1=대지, 2=산)와 구 bd_mgt_sn(0=대지, 1=산) 혼재를 고려한다."""
        va, ka = a
        vb, kb = b
        if not va or not vb:
            return None
        if va[:10] != vb[:10] or va[11:19] != vb[11:19]:
            return False
        if ka == kb:
            return va[10] == vb[10]
        # pnu(1/2) vs bd_mgt_sn(0/1 또는 1/2): pnu=1(대지)는 bd_mgt_sn 0/1과 호환, pnu=2(산)는 bd_mgt_sn 1/2와 호환
        pnu_d = va[10] if ka == "pnu" else vb[10]
        sn_d = vb[10] if ka == "pnu" else va[10]
        if pnu_d == "1":
            return sn_d in ("0", "1")
        if pnu_d == "2":
            return sn_d in ("1", "2")
        return pnu_d == sn_d

    from scripts import bldg_hub_service

    # 1:1 전역 우선순위 매칭:
    # 동일 도형(geom_key) 일치 -> 거리 구간 -> 필지(PNU) 일치 -> 거리 -> 면적 유사도 -> 대장 충실도 순으로 연결한다.
    # 도형이 일치하지 않는데 필지번호(PNU)가 다르거나 동일 필지라도 동명(1동/2동, 가동/나동 등)이 충돌하면 자동 매칭을 차단한다.
    cand_edges: list[tuple[int, int, int, float, float, int, int, int]] = []
    for sp_idx, (_, clat, clon, sp_area, sp_props, sp_gk) in enumerate(parsed_spbd):
        sp_pnu = _extract_pnu19(sp_props)
        sp_dong = bldg_hub_service._extract_effective_dong(
            str(sp_props.get("buld_nm") or ""),
            str(sp_props.get("buld_nm_dc") or ""),
        )
        gx, gy = math.floor(clat / cell_lat), math.floor(clon / cell_lon)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for cand_idx in bldg_grid.get((gx + dx, gy + dy), ()):
                    cand = bldg_items[cand_idx]
                    geom_exact = 0 if sp_gk == cand["geom_key"] else 1
                    dist = 0.0 if geom_exact == 0 else to_meters(clat, clon, cand["lat"], cand["lon"])
                    if geom_exact == 0 or dist <= 22.0:
                        cand_pnu = _extract_pnu19(cand["props"])
                        parcel_match = _same_parcel(sp_pnu, cand_pnu)
                        if geom_exact == 1 and parcel_match is False:
                            continue
                        cand_dong = bldg_hub_service._extract_effective_dong(
                            str(cand["props"].get("bld_nm") or ""),
                            str(cand["props"].get("dong_nm") or ""),
                        )
                        if geom_exact == 1:
                            if sp_dong and cand_dong and sp_dong != cand_dong:
                                continue
                            if (sp_dong != cand_dong) and dist > 2.5:
                                continue
                        dist_tier = 0 if dist <= 2.5 else (1 if dist <= 8.0 else 2)
                        pnu_rank = 0 if parcel_match is True else 1
                        area_diff = round(abs(sp_area - cand["area"]) / max(sp_area, cand["area"], 1.0), 3)
                        cand_edges.append((
                            geom_exact,
                            dist_tier,
                            pnu_rank,
                            round(dist, 2),
                            area_diff,
                            0 if cand["has_ledger"] else 1,
                            sp_idx,
                            cand_idx,
                        ))
    cand_edges.sort()

    sp_to_bldg: dict[int, int] = {}
    for _, _, _, _, _, _, sp_idx, cand_idx in cand_edges:
        if sp_idx in sp_to_bldg or bldg_items[cand_idx]["matched"]:
            continue
        bldg_items[cand_idx]["matched"] = True
        sp_to_bldg[sp_idx] = cand_idx

    seen_geom_keys: set[str] = set()
    for sp_idx, (geom_norm, clat, clon, area, sp, gk) in enumerate(parsed_spbd):
        bp = bldg_items[sp_to_bldg[sp_idx]]["props"] if sp_idx in sp_to_bldg else {}
        seen_geom_keys.add(gk)
        merged_records.append({
            "geom": geom_norm,
            "lat": clat,
            "lon": clon,
            "area": area,
            "sp": sp,
            "bp": bp,
        })

    # 3) LT_C_SPBD에 없지만 LT_C_BLDGINFO에만 있는 주요 건축물(대장 정보 보유 및 35㎡ 이상) 보완 (정규화 도형 및 근접 동일건물 중복 차단)
    spbd_anchor_grid: dict[tuple[int, int], list[tuple[float, float, float, str]]] = {}
    for rec in merged_records:
        sp_p = rec["sp"]
        nm = (sp_p.get("buld_nm") or sp_p.get("buld_nm_dc") or "").strip()
        spbd_anchor_grid.setdefault(
            (math.floor(rec["lat"] / cell_lat), math.floor(rec["lon"] / cell_lon)), []
        ).append((rec["lat"], rec["lon"], rec["area"], nm))

    for item in bldg_items:
        if item["matched"]:
            continue
        bp = item["props"]
        if item["area"] >= 35.0 and (item["has_ledger"] or (bp.get("bld_nm") or "").strip()):
            gk = item["geom_key"]
            if gk in seen_geom_keys:
                continue
            item_nm = (bp.get("bld_nm") or bp.get("dong_nm") or "").strip()
            gx, gy = math.floor(item["lat"] / cell_lat), math.floor(item["lon"] / cell_lon)
            is_near_dup = False
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for alat, alon, aarea, anm in spbd_anchor_grid.get((gx + dx, gy + dy), ()):
                        if to_meters(item["lat"], item["lon"], alat, alon) <= 2.0:
                            area_ratio = abs(item["area"] - aarea) / max(item["area"], aarea, 1.0)
                            if area_ratio <= 0.15 or (item_nm and anm and item_nm == anm):
                                is_near_dup = True
                                break
                    if is_near_dup:
                        break
                if is_near_dup:
                    break
            if is_near_dup:
                continue
            seen_geom_keys.add(gk)
            merged_records.append({
                "geom": item["geom"],
                "lat": item["lat"],
                "lon": item["lon"],
                "area": item["area"],
                "sp": {},
                "bp": bp,
            })

    centroids = [(r["lat"], r["lon"]) for r in merged_records]
    neighbor_counts = compute_polygon_neighbor_counts(merged_records, radius_m=20.0)

    # 화기 취급 업소(POI) -> 최근접 건물 매칭 (28m 이내, 도로명+건물번호 일치 시 우선)
    poi_by_bldg: dict[int, list[dict[str, Any]]] = {}
    if fire_pois and centroids:
        p_cell_lat = 30.0 / M_PER_DEG_LAT
        p_cell_lon = 30.0 / 89000.0
        rec_grid: dict[tuple[int, int], list[int]] = {}
        for r_idx, (rlat, rlon) in enumerate(centroids):
            rec_grid.setdefault((math.floor(rlat / p_cell_lat), math.floor(rlon / p_cell_lon)), []).append(r_idx)

        for poi in fire_pois:
            plat, plon = poi["lat"], poi["lon"]
            gx, gy = math.floor(plat / p_cell_lat), math.floor(plon / p_cell_lon)
            road_addr = poi.get("road_addr") or ""
            best_ridx: int | None = None
            best_rank: tuple[int, float] = (2, 999.0)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for r_idx in rec_grid.get((gx + dx, gy + dy), ()):
                        d = to_meters(plat, plon, *centroids[r_idx])
                        if d > 28.0:
                            continue
                        sp_r = merged_records[r_idx]["sp"]
                        rd = (sp_r.get("rd_nm") or "").strip()
                        bno = (sp_r.get("buld_no") or "").strip()
                        addr_hit = 0 if (rd and bno and f"{rd} {bno}" in road_addr) else 1
                        rank = (addr_hit, d)
                        if rank < best_rank:
                            best_rank = rank
                            best_ridx = r_idx
            if best_ridx is not None:
                poi_by_bldg.setdefault(best_ridx, []).append(poi)

    out_features: list[dict[str, Any]] = []
    ledger_matched_count = 0
    matched_poi_total = 0

    # 동일 필지 내 건물 수 집계 및 건축HUB 1:1 매칭 점유 집합 (다동·동명 누락 오연결 및 동일 대장 중복 사용 방지)
    lot_bldg_counts: dict[str, int] = {}
    for rec in merged_records:
        sn_raw = str(rec["sp"].get("bd_mgt_sn") or rec["bp"].get("pnu") or "").strip()
        if len(sn_raw) >= 19 and sn_raw[:19].isdigit():
            lk = f"{sn_raw[:10]}:{sn_raw[11:19]}"
            lot_bldg_counts[lk] = lot_bldg_counts.get(lk, 0) + 1
    used_hub_ids: set[int] = set()

    for idx, rec in enumerate(merged_records):
        sp = rec["sp"]
        bp = rec["bp"]
        clat, clon = rec["lat"], rec["lon"]
        if viewport_bounds is not None:
            vmin_lon, vmin_lat, vmax_lon, vmax_lat = viewport_bounds
            if not (vmin_lon <= clon <= vmax_lon and vmin_lat <= clat <= vmax_lat):
                continue
        bd_sn = str(sp.get("bd_mgt_sn") or bp.get("pnu") or f"vw-{round(clat, 5)}-{round(clon, 5)}")
        rng = _deterministic_rng(bd_sn)

        sido = (sp.get("sido") or "").strip()
        sigungu = (sp.get("sigungu") or "").strip()
        gu = (sp.get("gu") or "").strip()
        rd_nm = (sp.get("rd_nm") or "").strip()
        buld_no = (sp.get("buld_no") or "").strip()

        is_jochiwon = force_jochiwon_ri or gu == "조치원읍" or (36.580 <= clat <= 36.625 and 127.274 <= clon <= 127.314 and (not gu or gu == "조치원읍"))
        if is_jochiwon:
            subdistrict = min(JOCHIWON_RI_CENTERS.keys(), key=lambda ri: to_meters(clat, clon, *JOCHIWON_RI_CENTERS[ri]))
        else:
            subdistrict = gu or sigungu or sido or "조회구역"

        addr_parts = [x for x in (sido, sigungu, gu, rd_nm, buld_no) if x]
        if addr_parts:
            address = " ".join(addr_parts)
        elif is_jochiwon:
            address = f"세종특별자치시 조치원읍 {subdistrict} 일원"
        else:
            address = f"{subdistrict} ({clat:.5f}, {clon:.5f})"

        # 건물명 조합 (세종여자고등학교 구 명칭 보강)
        base_nm = (sp.get("buld_nm") or bp.get("bld_nm") or "").strip()
        dong_nm = (sp.get("buld_nm_dc") or bp.get("dong_nm") or "").strip()
        if base_nm == "조치원여자고등학교":
            base_nm = "세종여자고등학교(조치원여고)"
        if base_nm and dong_nm and dong_nm not in base_nm:
            raw_name = f"{base_nm} {dong_nm}"
        else:
            raw_name = base_nm or dong_nm

        arch_area = 0.0
        try:
            arch_area = float(bp.get("archarea") or 0)
        except ValueError:
            arch_area = 0.0
        footprint_m2 = round(arch_area if arch_area >= 10.0 else rec["area"], 1)

        usage, has_real_usage = _map_usage(bp.get("usability") or "", raw_name, subdistrict, footprint_m2, rng)

        # 지상층수 (LT_C_BLDGINFO grnd_flr -> LT_C_SPBD gro_flo_co -> 추정)
        floors = 0
        for flr_cand in (bp.get("grnd_flr"), sp.get("gro_flo_co")):
            try:
                v = int(float(flr_cand or 0))
                if 1 <= v <= 120:
                    floors = v
                    break
            except ValueError:
                pass
        has_real_floors = floors != 0
        if floors == 0:
            floors = 12 if (usage == "공동주택" and footprint_m2 >= 500) else (3 if usage in {"교육연구시설", "업무/공공시설"} else rng.choice([1, 2]))

        tot_area = 0.0
        try:
            tot_area = float(bp.get("totalarea") or 0)
        except ValueError:
            tot_area = 0.0
        total_area_m2 = round(tot_area if tot_area >= footprint_m2 else footprint_m2 * floors, 1)

        built_year, structure, _, has_real_year, has_real_struct = _map_structure_and_year(
            strct_cd=bp.get("strct_cd") or "",
            useapr_day=bp.get("useapr_day") or "",
            usage=usage,
            floors=floors,
            subdistrict=subdistrict,
            rng=rng,
        )

        # 건축HUB 표제부 실측 데이터 매칭 (지붕 재질, 사용승인일, 주구조, 층수 보완 — 1:1 점유 및 동명/필지 충돌 차단)
        lot_cnt = (
            lot_bldg_counts.get(f"{bd_sn[:10]}:{bd_sn[11:19]}", 1)
            if (len(bd_sn) >= 19 and bd_sn[:19].isdigit())
            else 1
        )
        hub_rec = bldg_hub_service.match_building_hub_record(
            dong_indexes=hub_dongs or {},
            bd_mgt_sn=bd_sn,
            rd_nm=rd_nm,
            buld_no=buld_no,
            bld_nm=base_nm,
            dong_nm=dong_nm,
            used_hub_ids=used_hub_ids,
            lot_building_count=lot_cnt,
        )
        hub_roof: str | None = None
        hub_roof_raw = ""
        if hub_rec:
            if hub_rec.get("built_year") and not has_real_year:
                built_year = int(hub_rec["built_year"])
                has_real_year = True
            if hub_rec.get("structure") and not has_real_struct:
                structure = str(hub_rec["structure"])
                has_real_struct = True
            if hub_rec.get("grnd_flr") and int(hub_rec["grnd_flr"]) >= 1 and not has_real_floors:
                floors = min(120, int(hub_rec["grnd_flr"]))
                has_real_floors = True
                if tot_area < footprint_m2:
                    total_area_m2 = round(footprint_m2 * floors, 1)
            hub_tot_area = float(hub_rec.get("tot_area") or 0.0)
            if tot_area < footprint_m2 and hub_tot_area >= footprint_m2:
                total_area_m2 = round(hub_tot_area, 1)
            if hub_rec.get("roof"):
                hub_roof = str(hub_rec["roof"])
                hub_roof_raw = str(hub_rec.get("roof_raw") or "")

        has_sprinkler, sprinkler_tier, sprinkler_status = estimate_sprinkler_by_law(
            built_year=built_year if has_real_year else None,
            floors=floors,
            total_area_m2=total_area_m2,
            usage=usage,
        )
        has_real_roof = hub_roof is not None
        has_ledger = has_real_year or has_real_struct or has_real_usage or has_real_roof
        if has_ledger:
            ledger_matched_count += 1

        if raw_name:
            name = raw_name
            has_real_name = True
        else:
            short_usage = usage.split("/")[0]
            road_hint = f"{rd_nm} {buld_no}".strip()
            name = f"{subdistrict} {road_hint} ({short_usage})" if road_hint else f"{subdistrict} {short_usage} #{idx + 1:04d}"
            has_real_name = False

        if fire_stations:
            nearest_st: dict[str, Any] | None = min(fire_stations, key=lambda st: to_meters(clat, clon, st["lat"], st["lon"]))
            dist_station: float | None = round(to_meters(clat, clon, nearest_st["lat"], nearest_st["lon"]), 1)
        else:
            nearest_st = None
            dist_station = None

        nearest_hyd_lat: float | None = None
        nearest_hyd_lon: float | None = None
        dist_hydrant: float | None = None
        if hydrants:
            nearest_hyd = min(hydrants, key=lambda h: to_meters(clat, clon, h["lat"], h["lon"]))
            nearest_hyd_lat = nearest_hyd["lat"]
            nearest_hyd_lon = nearest_hyd["lon"]
            dist_hydrant = round(to_meters(clat, clon, nearest_hyd_lat, nearest_hyd_lon), 1)

        nb_cnt = neighbor_counts[idx]
        roof_type, static_basket = _infer_roof_and_basket(
            name=name,
            usage=usage,
            structure=structure,
            built_year=built_year,
            floors=floors,
            area_m2=footprint_m2,
            neighbor_count_30m=nb_cnt,
            dist_station_m=dist_station,
            rng=rng,
        )
        if hub_roof:
            roof_type = hub_roof
            static_basket = [
                f"구조(지붕):{hub_roof}" if it.startswith("구조(지붕):") else it
                for it in static_basket
            ]

        bldg_pois = poi_by_bldg.get(idx, [])
        fire_poi_count = len(bldg_pois)
        matched_poi_total += fire_poi_count
        fire_poi_score = min(12, sum(p["weight"] for p in bldg_pois))
        type_counts: dict[str, int] = {}
        for p in bldg_pois:
            lbl = p["type_label"]
            type_counts[lbl] = type_counts.get(lbl, 0) + 1
        fire_poi_types = [
            f"{lbl} {cnt}곳"
            for lbl, cnt in sorted(type_counts.items(), key=lambda kv: -kv[1])
        ]
        fire_poi_names = [p["title"] for p in sorted(bldg_pois, key=lambda x: -x["weight"])[:5]]
        if any(p["is_dining"] for p in bldg_pois):
            for extra_item in ("장소대:생활서비스", "장소중:음식점"):
                if extra_item not in static_basket:
                    static_basket.append(extra_item)

        risk = compute_fire_risk(
            built_year=built_year if has_real_year else None,
            structure=structure,
            usage=usage,
            floors=floors,
            has_sprinkler=has_sprinkler,
            neighbor_count_30m=nb_cnt,
            dist_fire_station_m=dist_station if dist_station is not None else 0.0,
            dist_hydrant_m=dist_hydrant,
            fire_poi_count=fire_poi_count,
            fire_poi_score=fire_poi_score,
            sprinkler_tier=sprinkler_tier,
        )

        if has_real_roof:
            data_source = "건축물대장(건축HUB) + 브이월드 실측"
        elif has_ledger:
            data_source = "브이월드 GIS건물통합정보 (건축물대장 실측)"
        else:
            data_source = "브이월드 도로명건물 도형"

        out_features.append({
            "type": "Feature",
            "geometry": rec["geom"],
            "properties": {
                "id": idx + 1,
                "bd_mgt_sn": bd_sn,
                "name": name,
                "has_real_name": has_real_name,
                "subdistrict": subdistrict,
                "address": address,
                "usage": usage,
                "structure": structure,
                "roof_type": roof_type,
                "roof_raw": hub_roof_raw,
                "has_real_roof": has_real_roof,
                "built_year": built_year if has_real_year else None,
                "age": (CURRENT_YEAR - built_year) if has_real_year else None,
                "has_real_year": has_real_year,
                # 아래 값이 False면 화면 값은 용도·층수·지역으로 정한 추정값(결정적 난수 포함)이다
                "has_real_usage": has_real_usage,
                "has_real_struct": has_real_struct,
                "has_real_floors": has_real_floors,
                "floors": floors,
                "footprint_area_m2": footprint_m2,
                "total_area_m2": total_area_m2,
                "has_sprinkler": has_sprinkler,
                "sprinkler_tier": sprinkler_tier,
                "sprinkler_status": sprinkler_status,
                "neighbor_count_30m": nb_cnt,
                "nearest_fire_station": nearest_st["name"] if nearest_st else None,
                "nearest_station_lat": nearest_st["lat"] if nearest_st else None,
                "nearest_station_lon": nearest_st["lon"] if nearest_st else None,
                "dist_fire_station_m": dist_station,
                "nearest_hydrant_lat": nearest_hyd_lat,
                "nearest_hydrant_lon": nearest_hyd_lon,
                "dist_hydrant_m": dist_hydrant,
                "centroid_lat": round(clat, 6),
                "centroid_lon": round(clon, 6),
                "data_source": data_source,
                "has_real_ledger": has_ledger,
                "fire_poi_count": fire_poi_count,
                "fire_poi_score": fire_poi_score,
                "fire_poi_types": fire_poi_types,
                "fire_poi_names": fire_poi_names,
                "static_basket": static_basket,
                **risk,
            },
        })

    stats = {
        "total_buildings": len(out_features),
        "ledger_matched": ledger_matched_count,
        "fire_poi_total": matched_poi_total,
        "spbd_raw_count": len(spbd_raw),
        "bldg_raw_count": len(bldg_raw),
    }
    return out_features, stats


# 인증키가 없을 때 쓰는 조치원역 일대 저장본 (scripts/save_demo_snapshot.py로 만든다)
DEMO_SNAPSHOT_PATH = ROOT_DIR / "data" / "demo_jochiwon.json.gz"
DEMO_PLACE = {"title": "조치원역 (저장된 데모)", "address": "세종특별자치시 조치원읍", "lat": 36.6012, "lon": 127.2960}
DEMO_NOTICE = "인증키가 없어 저장된 조치원역 일대 데이터를 보여줍니다. 다른 지역은 브이월드 인증키가 필요합니다."
DEMO_OUTSIDE_NOTICE = "저장된 데모 범위(조치원역 일대) 밖입니다. 검색창에 '조치원'을 입력해 돌아오거나 VWORLD_API_KEY를 설정하세요."


def _resolve_demo_snapshot_path() -> Path | None:
    for cand in (BUNDLE_DIR / "data" / "demo_jochiwon.json.gz", DEMO_SNAPSHOT_PATH):
        if cand.is_file():
            return cand
    return None


@lru_cache(maxsize=1)
def load_demo_snapshot() -> dict[str, Any] | None:
    snap_path = _resolve_demo_snapshot_path()
    if snap_path is None:
        return None
    with gzip.open(snap_path, "rt", encoding="utf-8") as f:
        return json.load(f)


def get_demo_dataset(min_lon: float, min_lat: float, max_lon: float, max_lat: float) -> dict[str, Any]:
    """저장본에서 화면 영역 안의 건물만 골라 get_viewport_dataset과 같은 형식으로 반환한다."""
    demo = load_demo_snapshot()
    if demo is None:
        raise RuntimeError("브이월드 인증키(VWORLD_API_KEY)와 저장된 데모 데이터가 모두 없습니다.")
    features = [
        f
        for f in demo["buildings"]["features"]
        if min_lon <= f["properties"]["centroid_lon"] <= max_lon and min_lat <= f["properties"]["centroid_lat"] <= max_lat
    ]
    c_lon = (min_lon + max_lon) * 0.5
    c_lat = (min_lat + max_lat) * 0.5
    nearby_stations = [
        st
        for st in demo["stations"]
        if abs(float(st.get("lon", 0)) - c_lon) <= 0.12 and abs(float(st.get("lat", 0)) - c_lat) <= 0.10
    ]
    bldg_meta = {**demo["buildings"].get("metadata", {}), "building_count": len(features)}
    fire_poi_total = sum(int(f["properties"].get("fire_poi_count") or 0) for f in features)
    return {
        "buildings": {**demo["buildings"], "metadata": bldg_meta, "features": features},
        "stations": nearby_stations,
        "meta": {
            **demo["meta"],
            "demo": True,
            "notice": DEMO_NOTICE if features else DEMO_OUTSIDE_NOTICE,
            "total_buildings": len(features),
            "ledger_matched": sum(1 for f in features if f["properties"].get("has_real_ledger")),
            "fire_poi_total": fire_poi_total,
            "station_count": len(nearby_stations),
            "elapsed_sec": 0.0,
        },
    }


def get_viewport_dataset(
    min_lon: float,
    min_lat: float,
    max_lon: float,
    max_lat: float,
) -> dict[str, Any]:
    """전국 임의의 화면 영역(bbox)에 대해 브이월드 건물 + 인근 119안전센터 + 화기업소 POI + PCY 장바구니를 실시간 반환한다."""
    key, domain = load_vworld_config()
    if not key:
        raise RuntimeError(".env에 VWORLD_API_KEY가 설정되어 있지 않습니다.")

    q_bbox = (round(min_lon, 4), round(min_lat, 4), round(max_lon, 4), round(max_lat, 4))
    cache_key = f"{q_bbox[0]},{q_bbox[1]},{q_bbox[2]},{q_bbox[3]}"

    with _CACHE_LOCK:
        if cache_key in _VIEWPORT_CACHE:
            _VIEWPORT_CACHE.move_to_end(cache_key)
            return _VIEWPORT_CACHE[cache_key]

    # 화면 가장자리 건물의 인접 밀집도(30m)·화기업소(28m)가 경계에서 잘리지 않도록 실제 거리(+100m) 확장 조회
    mid_lat = (q_bbox[1] + q_bbox[3]) * 0.5
    pad_lat = 100.0 / M_PER_DEG_LAT
    pad_lon = 100.0 / (111320.0 * max(0.2, math.cos(math.radians(mid_lat))))
    pad_bbox = (
        round(q_bbox[0] - pad_lon, 5),
        round(q_bbox[1] - pad_lat, 5),
        round(q_bbox[2] + pad_lon, 5),
        round(q_bbox[3] + pad_lat, 5),
    )
    t0 = time.perf_counter()

    # V-World 단일 BOX 요청 면적 한도(10km²) 초과 시 즉시 미표시(확대 안내) 반환
    width_km = (pad_bbox[2] - pad_bbox[0]) * 111.32 * max(0.2, math.cos(math.radians(mid_lat)))
    height_km = (pad_bbox[3] - pad_bbox[1]) * 110.968
    if (width_km * height_km) > 9.6:
        return {
            "too_many": True,
            "message": "지도를 확대하면 화재 위험도를 볼 수 있습니다.",
            "buildings": {"type": "FeatureCollection", "features": []},
            "stations": [],
            "meta": {"too_many": True, "total_buildings": 0, "elapsed_sec": 0.0, "station_count": 0},
        }

    pad_bbox_str = f"{pad_bbox[0]},{pad_bbox[1]},{pad_bbox[2]},{pad_bbox[3]}"

    # 도로명건물 및 건축물대장 모두 최대 8페이지(8,000건)까지 조회하고, 한도 초과 시 부분 표시 대신 전체 미표시 처리
    max_layer_pages = 8
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_spbd = pool.submit(_fetch_data_layer_bbox_checked, "LT_C_SPBD", pad_bbox_str, key, domain, max_layer_pages)
        f_bldg = pool.submit(_fetch_data_layer_bbox_checked, "LT_C_BLDGINFO", pad_bbox_str, key, domain, max_layer_pages)
        f_stations = pool.submit(fetch_nearby_fire_stations, q_bbox[0], q_bbox[1], q_bbox[2], q_bbox[3], key)
        f_pois = pool.submit(fetch_fire_prone_pois, pad_bbox[0], pad_bbox[1], pad_bbox[2], pad_bbox[3], key)
        spbd_raw, spbd_trunc = f_spbd.result()
        bldg_raw, bldg_trunc = f_bldg.result()
        stations = f_stations.result()
        fire_pois = f_pois.result()

    if spbd_trunc or bldg_trunc:
        elapsed = round(time.perf_counter() - t0, 2)
        overflow_payload: dict[str, Any] = {
            "too_many": True,
            "message": "지도를 확대하면 화재 위험도를 볼 수 있습니다.",
            "buildings": {
                "type": "FeatureCollection",
                "metadata": {"too_many": True, "building_count": 0, "elapsed_sec": elapsed, "bbox": list(q_bbox)},
                "features": [],
            },
            "stations": [],
            "meta": {"too_many": True, "total_buildings": 0, "elapsed_sec": elapsed, "station_count": 0},
        }
        with _CACHE_LOCK:
            _VIEWPORT_CACHE[cache_key] = overflow_payload
            if len(_VIEWPORT_CACHE) > MAX_CACHE_ENTRIES:
                _VIEWPORT_CACHE.popitem(last=False)
        return overflow_payload

    from scripts import bldg_hub_service

    hub_dongs = bldg_hub_service.prefetch_dongs_for_spbd(spbd_raw)
    features, stats = fuse_and_score_vworld_features(
        spbd_raw=spbd_raw,
        bldg_raw=bldg_raw,
        fire_stations=stations,
        hydrants=None,
        fire_pois=fire_pois,
        viewport_bounds=q_bbox,
        hub_dongs=hub_dongs,
    )
    elapsed = round(time.perf_counter() - t0, 2)

    payload = {
        "buildings": {
            "type": "FeatureCollection",
            "metadata": {
                "source_mode": "브이월드 실시간(LT_C_SPBD + LT_C_BLDGINFO)",
                "building_count": stats["total_buildings"],
                "ledger_matched": stats["ledger_matched"],
                "elapsed_sec": elapsed,
                "bbox": list(q_bbox),
            },
            "features": features,
        },
        "stations": stations,
        "meta": {
            **stats,
            "elapsed_sec": elapsed,
            "station_count": len(stations),
        },
    }

    with _CACHE_LOCK:
        _VIEWPORT_CACHE[cache_key] = payload
        if len(_VIEWPORT_CACHE) > MAX_CACHE_ENTRIES:
            _VIEWPORT_CACHE.popitem(last=False)

    return payload
