"""읍면동 단위 화재 자료: 소방청 '지역별 화재피해 현황' 오픈API(공공데이터포털)를 받아 집계한다.
하루 호출 한도(개발계정 1,000건)를 넘지 않도록 시도·연도별로 나눠 받고, 받은 것은 data/emd_cache에 저장해 이어받는다."""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "emd_cache"
OUT = ROOT / "data" / "emd_fire.json"
BASE = "https://apis.data.go.kr/1661000/FireDamageStatus/getOcByregionFpcnd"
SIDOS = ["서울특별시", "부산광역시", "대구광역시", "인천광역시", "광주광역시", "대전광역시", "울산광역시", "세종특별자치시", "경기도",
         "강원특별자치도", "충청북도", "충청남도", "전북특별자치도", "전라남도", "경상북도", "경상남도", "제주특별자치도"]
OLD_NAME = {"강원특별자치도": "강원도", "전북특별자치도": "전라북도"}
YEARS = [2019, 2020, 2021, 2022, 2023]
PAGE = 500
DAILY_LIMIT = 900
CALLS_F = CACHE / "_calls.json"
QUOTA_MSG = "오늘은 더 이상 호출할 수 없습니다(하루 호출 한도). 내일 다시 [자료 받기 시작]을 누르면 이어서 받습니다. 지금까지 받은 자료로 사이트는 정상 동작합니다."
PROG = {"running": False, "done": 0, "total": len(SIDOS) * len(YEARS), "calls": 0, "msg": "", "error": None, "finished": False, "quota": False}
_lock = threading.Lock()


def _today_calls() -> int:
    try:
        d = json.loads(CALLS_F.read_text(encoding="utf-8"))
        return d["n"] if d.get("date") == time.strftime("%Y-%m-%d") else 0
    except Exception:  # noqa: BLE001
        return 0


def _count_call() -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    CALLS_F.write_text(json.dumps({"date": time.strftime("%Y-%m-%d"), "n": _today_calls() + 1}), encoding="utf-8")


def _quota_hit(text: str) -> bool:
    t = str(text).upper()
    return any(w in t for w in ("LIMITED_NUMBER", "EXCEEDS", "TRAFFIC", "\"22\"", "429", "트래픽"))


def _call(key: str, sido: str, y0: str, y1: str, page: int) -> dict:
    raw = urllib.parse.unquote(key) if "%" in key else key
    qs = "&".join(f"{k}={v}" for k, v in [("serviceKey", urllib.parse.quote(raw, safe="")), ("pageNo", page), ("numOfRows", PAGE),
                                          ("resultType", "json"), ("startYmd", y0), ("endYmd", y1), ("sidoNm", urllib.parse.quote(sido))])
    last = None
    for attempt in range(4):   # 응답이 늦거나 일시 오류면 잠깐 쉬었다가 다시 시도한다
        PROG["calls"] += 1
        _count_call()
        try:
            with urllib.request.urlopen(f"{BASE}?{qs}", timeout=90) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:200]
            if e.code == 429 or _quota_hit(body):
                raise RuntimeError("LIMIT") from None
            last = f"HTTP {e.code} {body}".replace(raw, "***")
            if e.code < 500:
                raise RuntimeError(last) from None
        except Exception as e:  # noqa: BLE001  (시간 초과·연결 끊김 등)
            last = f"{type(e).__name__}: {e}".replace(raw, "***")
        if _today_calls() >= DAILY_LIMIT:
            raise RuntimeError("LIMIT")
        time.sleep(4 * (attempt + 1))
    raise RuntimeError("TRANSIENT " + str(last)[:150])


def _items(j: dict) -> tuple[list, int]:
    b = (j.get("response") or j).get("body") if isinstance(j, dict) else None
    if b is None:
        b = j.get("body")
    hd = (j.get("response") or j).get("header", {})
    if hd.get("resultCode") not in (None, "00", "0"):
        if _quota_hit(f"{hd.get('resultCode')} {hd.get('resultMsg')}") or str(hd.get("resultCode")) == "22":
            raise RuntimeError("LIMIT")
        raise RuntimeError(f"API 응답 오류 {hd.get('resultCode')} {hd.get('resultMsg')}")
    its = (b or {}).get("items") or []
    if isinstance(its, dict):
        its = its.get("item", [])
    tot = int(j.get("totalCount") or (j.get("response") or j).get("totalCount") or 0)
    return (its if isinstance(its, list) else [its]), tot


def fetch_one(key: str, sido: str, year: int) -> list:
    f = CACHE / f"{sido}_{year}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    out, page = [], 1
    names = [sido] + ([OLD_NAME[sido]] if sido in OLD_NAME else [])
    for nm in names:   # 개정 전 시도명으로만 들어 있는 해가 있을 수 있어 둘 다 시도한다
        out, page = [], 1
        while True:
            if _today_calls() >= DAILY_LIMIT:
                raise RuntimeError("LIMIT")
            j = _call(key, nm, f"{year}0101", f"{year}1231", page)
            its, tot = _items(j)
            out += its
            if len(out) >= tot or not its:
                break
            page += 1
        if out:
            break
    CACHE.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out


def norm_sgg(sido: str, g: str) -> str:
    """lab/server.py의 sgg_stats와 같은 규칙으로 시군구 이름을 지도 경계 이름에 맞춘다."""
    g = g.replace(" ", "")
    if g == "미추홀구":
        return "남구"
    g = re.sub(r"^(부천시).+구$", r"\1", g)
    return g.replace("화성시만세구", "화성시")


def parse_addr(addr: str):
    t = str(addr).split()
    if len(t) < 2:
        return None
    sido = {"강원도": "강원특별자치도", "전라북도": "전북특별자치도"}.get(t[0], t[0])
    lo = 1 if sido.startswith("세종") else 2
    cut = next((i for i, w in enumerate(t) if i >= lo and re.search(r"(읍|면|동|가)$", w)), None)
    if cut is None:
        return None
    g = "세종시" if sido.startswith("세종") else norm_sgg(sido, "".join(t[1:cut]))
    if g == "군위군" and sido == "대구광역시":
        sido = "경상북도"
    return sido, g, t[cut]


def aggregate() -> dict:
    rows, n_all, bad = {}, 0, 0
    for f in sorted(CACHE.glob("*.json")):
        if f.name.startswith("_"):   # 호출 횟수 기록 파일은 건너뛴다
            continue
        for it in json.loads(f.read_text(encoding="utf-8")):
            n_all += 1
            p = parse_addr(it.get("lawAddrName", ""))
            if not p:
                bad += 1
                continue
            r = rows.setdefault("|".join(p), {"n": 0, "dead": 0, "inj": 0})
            r["n"] += 1
            r["dead"] += int(it.get("deadPercnt") or 0)
            r["inj"] += int(it.get("injrdprPercnt") or 0)
    res = {"meta": {"period": f"{YEARS[0]}~{YEARS[-1]}", "n": n_all, "unparsed": bad, "source": "소방청 지역별 화재피해 현황(공공데이터포털 15142972)"}, "rows": rows}
    OUT.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
    return res


def _run(key: str):
    try:
        PROG.update(running=True, done=0, calls=0, quota=False, error=None, finished=False, msg="시작")
        failed = []
        for s in SIDOS:
            for y in YEARS:
                PROG["msg"] = f"{s} {y}년"
                try:
                    fetch_one(key, s, y)
                except RuntimeError as e:
                    if str(e).startswith("TRANSIENT"):
                        failed.append(f"{s} {y}")   # 응답이 계속 늦은 조합은 건너뛰고 나머지를 먼저 받는다
                        PROG["done"] += 1
                        continue
                    raise
                PROG["done"] += 1
        aggregate()
        if failed:
            PROG.update(finished=False, msg=f"{len(failed)}곳은 공공데이터포털 응답이 늦어 받지 못했습니다({', '.join(failed[:4])}{' 등' if len(failed) > 4 else ''}). 받은 부분은 저장됐고, 잠시 뒤 [자료 받기 시작]을 다시 누르면 빠진 곳만 이어서 받습니다.")
        else:
            PROG.update(finished=True, msg="완료")
    except RuntimeError as e:
        if str(e) == "LIMIT":
            aggregate()
            PROG.update(error=None, quota=True, msg=QUOTA_MSG)
        else:
            PROG["error"] = str(e)[:300]
            try:
                aggregate()
            except Exception:  # noqa: BLE001
                pass
    except Exception as e:  # noqa: BLE001
        PROG["error"] = f"{type(e).__name__}: {e}"[:300]
    finally:
        PROG["running"] = False


def start(key: str) -> bool:
    with _lock:
        if PROG["running"]:
            return False
        threading.Thread(target=_run, args=(key,), daemon=True).start()
        return True


def stats() -> dict | None:
    return json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else None
