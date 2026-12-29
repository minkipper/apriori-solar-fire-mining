"""건물 지도를 고정된 칸 단위로 만들어 저장해 두고, 다음부터는 저장한 것을 먼저 보여 주는 모듈.

- 한 칸은 가로 약 0.9km, 세로 약 0.9km이며 건물 도형과 점수 계산이 끝난 상태로 `data/map_cache/`에 저장한다.
- 저장한 칸이 있으면 바로 돌려주고, 하루가 지났으면(stale) 화면이 뜬 뒤에 다시 받아 달라진 칸만 바꾼다.
- 조치원읍은 `data/map_home/`에 담아 함께 배포하므로(share_home_map.py), API 키가 없는 컴퓨터에서도 바로 뜬다.
- 저장한 칸이 없으면 건물 도형이 오는 대로 먼저 돌려주고(pending), 가게와 건축물대장(지붕)은 이어서 반영한다.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import sys
import tempfile
import threading
import time
import zlib
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

from scripts import bldg_hub_service, vworld_service

TILE_LON = 0.01
TILE_LAT = 0.008
RECHECK_AFTER_SEC = 24 * 3600  # 저장한 지 하루가 지난 칸만 다시 확인한다
RETRY_AFTER_SEC = 10 * 60  # 가게나 건축물대장을 못 받은 칸은 이만큼 지난 뒤에 다시 받아 본다
MAX_TILES_IN_MEMORY = 80
MAX_JOBS = 120  # 받은 원본을 들고 있을 요청 수(칸 하나에 3개)
# 조치원읍 전체: 처음 켰을 때 뒤에서 미리 저장해 두는 범위 (min_lon, min_lat, max_lon, max_lat)
HOME_AREA = (127.274, 36.580, 127.314, 36.625)
HOME_DIR = vworld_service.ROOT_DIR / "data" / "map_home"
TILE_KEYS = {"features", "stations", "digest", "pending", "complete", "with_hub", "saved_at", "code"}
NO_KEY_MESSAGE = "지금은 저장해 둔 조치원읍만 볼 수 있어요. 다른 동네는 .env에 VWORLD_API_KEY를 넣으면 나와요."

_LOCK = threading.Lock()
_DONE: OrderedDict[tuple[int, int], dict[str, Any]] = OrderedDict()
_JOBS: OrderedDict[tuple[Any, ...], Future] = OrderedDict()
# 건물 도형이 가게 검색 뒤에서 차례를 기다리지 않게 일꾼을 나눈다
_SHAPE_POOL = ThreadPoolExecutor(max_workers=8)
_EXTRA_POOL = ThreadPoolExecutor(max_workers=2)
_FULL_LOCKS: dict[tuple[int, int], threading.Lock] = {}
_FAILED_AT: dict[tuple[int, int], float] = {}  # 일부를 못 받은 칸과 그 시각
_active_requests = 0


def _code_version() -> str:
    """점수 계산 코드가 바뀌면 예전에 저장한 칸을 쓰지 않도록 저장 폴더 이름에 넣는 값."""
    digest = hashlib.sha256()
    for module in (vworld_service, bldg_hub_service):
        try:
            digest.update(Path(module.__file__).read_bytes().replace(b"\r\n", b"\n"))
        except OSError:  # exe로 묶으면 원본 파일이 없으므로 exe 자체의 크기와 시각을 쓴다
            stat = Path(sys.executable).stat()
            digest.update(f"{stat.st_size}:{stat.st_mtime_ns}".encode())
    return digest.hexdigest()[:10]


CODE_VERSION = _code_version()


class MissingKeyError(RuntimeError):
    """저장해 둔 칸이 없는데 VWORLD_API_KEY도 없을 때."""


def has_key() -> bool:
    """쓸 수 있는 브이월드 키가 있는지."""
    return bool(vworld_service.load_vworld_config()[0])


def _cache_dir() -> Path:
    base = Path(sys.executable).resolve().parent if bldg_hub_service.IS_FROZEN else vworld_service.ROOT_DIR / "data"
    path = base / "map_cache" / CODE_VERSION
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        path = Path(tempfile.gettempdir()) / "fire_risk_map_cache" / CODE_VERSION
        path.mkdir(parents=True, exist_ok=True)
    return path


CACHE_DIR = _cache_dir()


def _tile_file(tile: tuple[int, int]) -> Path:
    return CACHE_DIR / f"{tile[0]}_{tile[1]}.json.gz"


def read_tile_file(path: Path) -> dict[str, Any] | None:
    """저장한 칸을 읽는다. 없거나 깨졌거나 빠진 값이 있으면 None을 돌려줘 다시 받게 한다."""
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, EOFError, ValueError, zlib.error):
        return None
    return data if isinstance(data, dict) and TILE_KEYS <= data.keys() else None


def home_tiles() -> list[tuple[int, int]]:
    """조치원읍을 덮는 칸. 가운데부터."""
    x0, y0 = math.floor(HOME_AREA[0] / TILE_LON), math.floor(HOME_AREA[1] / TILE_LAT)
    x1, y1 = math.floor(HOME_AREA[2] / TILE_LON), math.floor(HOME_AREA[3] / TILE_LAT)
    tiles = [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]
    return sorted(tiles, key=lambda t: (t[0] - (x0 + x1) / 2) ** 2 + (t[1] - (y0 + y1) / 2) ** 2)


def _load(tile: tuple[int, int]) -> dict[str, Any] | None:
    """저장해 둔 완성된 칸: 메모리, 이 컴퓨터에 저장한 것, 함께 배포한 조치원읍 순으로 찾는다."""
    with _LOCK:
        if tile in _DONE:
            _DONE.move_to_end(tile)
            return _DONE[tile]
    saved = read_tile_file(_tile_file(tile))
    if saved:
        saved["code"] = CODE_VERSION
    else:
        saved = read_tile_file(HOME_DIR / f"{tile[0]}_{tile[1]}.json.gz")
    if saved is None:
        return None
    _remember(tile, saved)
    return saved


def _remember(tile: tuple[int, int], data: dict[str, Any]) -> None:
    with _LOCK:
        _DONE[tile] = data
        _DONE.move_to_end(tile)
        if len(_DONE) > MAX_TILES_IN_MEMORY:
            _DONE.popitem(last=False)


def _save(tile: tuple[int, int], data: dict[str, Any]) -> None:
    """쓰다가 꺼져도 깨진 파일이 남지 않게 임시 파일에 쓴 뒤 이름을 바꾼다."""
    path = _tile_file(tile)
    tmp = path.with_name(f"{path.name}.{threading.get_ident()}.tmp")
    try:
        with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=5) as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)


def _shared(job_key: tuple[Any, ...], pool: ThreadPoolExecutor, fn: Any, *args: Any) -> Future:
    """같은 요청이 진행 중이면 새로 보내지 않고 그 결과를 함께 쓴다."""
    with _LOCK:
        job = _JOBS.get(job_key)
        if job is None or (job.done() and job.exception() is not None):
            job = _JOBS[job_key] = pool.submit(fn, *args)
            if len(_JOBS) > MAX_JOBS:
                _JOBS.popitem(last=False)
        return job


def _start(tile: tuple[int, int], key: str, domain: str) -> tuple[Future, Future, Future, Future]:
    """칸 하나에 필요한 요청을 모두 시작한다. 칸 가장자리 건물의 옆 건물과 가게가 잘리지 않게 100m 넓게 받는다."""
    ix, iy = tile
    pad_lat = 100.0 / vworld_service.M_PER_DEG_LAT
    pad_lon = 100.0 / (111320.0 * math.cos(math.radians(iy * TILE_LAT)))
    box = (
        round(ix * TILE_LON - pad_lon, 5),
        round(iy * TILE_LAT - pad_lat, 5),
        round((ix + 1) * TILE_LON + pad_lon, 5),
        round((iy + 1) * TILE_LAT + pad_lat, 5),
    )
    box_str = ",".join(map(str, box))
    # 119안전센터는 약 0.1도 넓이로 한 번에 찾으므로 여러 칸이 함께 쓴다
    area = (round((ix + 0.5) * TILE_LON, 1), round((iy + 0.5) * TILE_LAT, 1))
    fetch_layer = vworld_service._fetch_data_layer_bbox_checked
    return (
        _shared(("spbd", tile), _SHAPE_POOL, fetch_layer, "LT_C_SPBD", box_str, key, domain, 8),
        _shared(("bldg", tile), _SHAPE_POOL, fetch_layer, "LT_C_BLDGINFO", box_str, key, domain, 8),
        _shared(("stations", *area), _SHAPE_POOL, vworld_service.fetch_nearby_fire_stations, area[0], area[1], key),
        _shared(("poi", tile), _EXTRA_POOL, vworld_service.fetch_fire_prone_pois, *box, key),
    )


def _digest(features: list[dict[str, Any]]) -> str:
    return hashlib.sha256(json.dumps(features, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def _build(tile: tuple[int, int], wait: bool) -> dict[str, Any]:
    """칸 하나의 건물을 받아 점수까지 계산한다. wait가 False면 가게와 건축물대장을 기다리지 않는다."""
    if not has_key():
        raise MissingKeyError(NO_KEY_MESSAGE)
    key, domain = vworld_service.load_vworld_config()
    started = time.perf_counter()
    spbd_job, bldg_job, station_job, poi_job = _start(tile, key, domain)
    spbd_raw, spbd_cut = spbd_job.result()
    bldg_raw, bldg_cut = bldg_job.result()
    if spbd_cut or bldg_cut:
        raise RuntimeError("이 구역은 건물이 너무 많아 불러올 수 없습니다.")
    stations, stations_ok = station_job.result()
    if not stations_ok:
        print("[119안전센터를 받지 못함] 다음 칸에서 다시 찾습니다.", flush=True)
        with _LOCK:
            for job_key in [k for k, job in _JOBS.items() if job is station_job]:
                del _JOBS[job_key]
    shapes_at = time.perf_counter()

    pending = not wait and not poi_job.done()
    complete = stations_ok
    pois: list[dict[str, Any]] = []
    if not pending:
        try:
            pois = poi_job.result()
        except Exception as exc:  # 가게는 덧붙이는 정보라, 못 받아도 건물은 보여 준다
            print(f"[주변 가게를 받지 못함] {vworld_service.mask_keys(exc)}", flush=True)
            complete = False
    hub_dongs, hub_pending, hub_ok = bldg_hub_service.prefetch_dongs_for_spbd(spbd_raw, wait=wait)
    pending = pending or hub_pending
    extras_at = time.perf_counter()

    west, south = tile[0] * TILE_LON, tile[1] * TILE_LAT
    features, _ = vworld_service.fuse_and_score_vworld_features(
        spbd_raw=spbd_raw,
        bldg_raw=bldg_raw,
        fire_stations=stations,
        fire_pois=pois,
        viewport_bounds=(west, south, west + TILE_LON, south + TILE_LAT),
        hub_dongs=hub_dongs,
    )
    # 느릴 때 어디서 걸리는지 서버 창에서 바로 볼 수 있게 남긴다
    print(
        f"[{'건물 먼저' if pending else '칸 완성'}] {len(features):,}채: 도형 {shapes_at - started:.1f}초, "
        f"가게·대장 {extras_at - shapes_at:.1f}초, 점수 계산 {time.perf_counter() - extras_at:.1f}초",
        flush=True,
    )
    return {
        "features": features,
        "stations": stations,
        "digest": _digest(features),
        "pending": pending,
        "complete": complete and hub_ok,
        "with_hub": bool(bldg_hub_service.load_bldg_hub_key()),
        "saved_at": time.time(),
        "code": CODE_VERSION,
    }


def _full_tile(tile: tuple[int, int]) -> dict[str, Any]:
    """모두 반영한 칸. 같은 칸을 여러 곳에서 기다리면 한 번만 만들고 결과를 함께 쓴다."""
    with _LOCK:
        lock = _FULL_LOCKS.setdefault(tile, threading.Lock())
    with lock:
        data = _load(tile)
        if data is None or (_is_stale(data) and not _just_failed(tile)):
            data = _build(tile, wait=True)
            _keep(tile, data)
            if data["complete"]:
                _FAILED_AT.pop(tile, None)
            else:
                _FAILED_AT[tile] = time.time()
        return data


def _just_failed(tile: tuple[int, int]) -> bool:
    """일부를 받지 못해 방금 다시 받아 본 칸인지. 지도를 움직일 때마다 같은 실패를 되풀이하지 않게 한다."""
    return time.time() - _FAILED_AT.get(tile, 0.0) < RETRY_AFTER_SEC


def _lacks_extras(data: dict[str, Any]) -> bool:
    """가게나 건축물대장을 받지 못했거나, 건축물대장 키를 나중에 넣은 칸."""
    return not data["complete"] or (not data["with_hub"] and bool(bldg_hub_service.load_bldg_hub_key()))


def _is_stale(data: dict[str, Any]) -> bool:
    """다시 확인할 칸인지: 하루가 지났거나, 점수 코드가 달라졌거나, 일부를 받지 못했거나, 대장 키를 나중에 넣은 경우."""
    if not has_key():
        return False  # 키가 없으면 다시 받을 수 없으므로 저장한 것을 그대로 쓴다
    return (
        time.time() - data["saved_at"] > RECHECK_AFTER_SEC
        or data["code"] != CODE_VERSION
        or _lacks_extras(data)
    )


def _keep(tile: tuple[int, int], data: dict[str, Any]) -> None:
    """가게와 건축물대장까지 모두 반영한 칸을 저장한다. 일부를 못 받았으면 앞서 저장한 것을 덮어쓰지 않는다."""
    if data["complete"] or _load(tile) is None:
        _remember(tile, data)
        _save(tile, data)
    with _LOCK:  # 받은 원본은 더 쓰지 않으므로 비운다. 다음 확인 때는 새로 받는다
        for kind in ("spbd", "bldg", "poi"):
            _JOBS.pop((kind, tile), None)


def get_tile(ix: int, iy: int, full: bool = False, have: str = "") -> dict[str, Any]:
    """지도 한 칸을 돌려준다.

    기본은 지금 당장 보여 줄 수 있는 것(저장한 칸, 없으면 건물 도형부터)이다. pending이나 stale이면
    화면이 뜬 뒤 full로 다시 요청하면 되고, 그 결과가 have와 같으면 건물 대신 same만 돌려준다.
    """
    global _active_requests
    tile = (ix, iy)
    with _LOCK:
        _active_requests += 1
    try:
        data = _full_tile(tile) if full else _load(tile)
        if data is None:
            data = _build(tile, wait=False)
            if not data["pending"]:
                _keep(tile, data)
        if have and have == data["digest"]:
            return {"same": True}
        return {
            "features": data["features"],
            "stations": data["stations"],
            "digest": data["digest"],
            "pending": data["pending"],
            "stale": not full and not data["pending"] and _is_stale(data) and not _just_failed(tile),
        }
    finally:
        with _LOCK:
            _active_requests -= 1


def save_home_area() -> None:
    """조치원읍 전체를 뒤에서 한 칸씩 저장해 둔다. 사람이 지도를 보는 동안에는 잠시 멈춘다."""
    if not has_key():
        return
    todo = [t for t in home_tiles() if not (data := _load(t)) or data["code"] != CODE_VERSION or _lacks_extras(data)]
    if not todo:
        return
    time.sleep(5)
    print(f"[지도 저장] 조치원읍 {len(todo)}칸을 뒤에서 저장합니다. 지도는 그대로 쓰셔도 됩니다.", flush=True)
    failed = 0
    for tile in todo:
        while _active_requests:
            time.sleep(1)
        try:
            _full_tile(tile)
        except Exception as exc:
            failed += 1
            print(f"[지도 저장] 한 칸을 받지 못했습니다: {vworld_service.mask_keys(exc)}", flush=True)
            if failed >= 3:  # 키나 연결에 문제가 있으면 계속 요청하지 않는다
                return
    print("[지도 저장] 조치원읍 저장을 마쳤습니다. 다음부터는 바로 뜹니다.", flush=True)
    partial = sum(not data["complete"] for data in map(_load, home_tiles()) if data)
    if partial:
        print(f"[지도 저장] {partial}칸은 가게나 건축물대장 정보를 다 받지 못했습니다. python scripts/check_keys.py로 이유를 볼 수 있습니다.", flush=True)


def search_saved(query: str, size: int = 8) -> list[dict[str, Any]]:
    """API 키가 없을 때 쓰는 검색: 저장해 둔 조치원읍 건물의 이름, 주소, 마을, 쓰임에서 찾는다."""
    words = query.casefold().split()
    found: list[tuple[bool, dict[str, Any]]] = []
    seen: set[tuple[str, str]] = set()
    for tile in home_tiles():
        for feat in (_load(tile) or {}).get("features", []):
            p = feat["properties"]
            text = f"{p['name']} {p['address']} {p['subdistrict']} {p['usage']}".casefold()
            if (p["name"], p["address"]) in seen or not all(w in text for w in words):
                continue
            seen.add((p["name"], p["address"]))
            exact = all(w in text.split() for w in words)  # '으뜸길 1'이 '으뜸길 12'보다 먼저 나오게
            found.append((not exact, {
                "title": p["name"], "address": p["address"], "category": p["usage"],
                "lat": p["centroid_lat"], "lon": p["centroid_lon"],
            }))
    found.sort(key=lambda x: x[0])
    return [item for _, item in found[:size]]


def shutdown() -> None:
    """서버를 끌 때 기다리던 요청을 버린다."""
    for pool in (_SHAPE_POOL, _EXTRA_POOL):
        pool.shutdown(wait=False, cancel_futures=True)
