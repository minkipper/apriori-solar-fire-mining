"""표준 라이브러리만 쓰는 로컬 웹 서버(정적 파일 + JSON API)."""
from __future__ import annotations

import csv
import io
import json
import os
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import agent, analyses, data, emd, mining, report, special

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
PAGES = {"/settings", "/", "/info", "/lab", "/research-record", "/sources", "/facilities", "/wildfire", "/special", "/index.html"}
MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
        ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}
STATE = {"ready": False, "error": None}
_cache: dict = {}
_cache_lock = threading.Lock()


KEY_NAMES = {"UPSTAGE_API_KEY": "Upstage Solar 키", "DATA_GO_KR_KEY": "공공데이터포털 인증키(Decoding)"}


def save_key(name: str, value: str) -> None:
    """.env 파일에 키 하나를 저장(덮어쓰기)한다. 허용된 이름만 받는다."""
    if name not in KEY_NAMES:
        raise ValueError("허용되지 않은 키 이름입니다.")
    value = value.strip()
    if not value or "\n" in value or "\r" in value:
        raise ValueError("키 값이 비었거나 형식이 올바르지 않습니다.")
    p = ROOT / ".env"
    lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
    lines = [x for x in lines if not x.strip().startswith(name + "=")]
    lines.append(f"{name}={value}")
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_env() -> dict:
    env = dict(os.environ)
    p = ROOT / ".env"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env.setdefault(k.strip(), v.strip())
    return env


_SGG_CACHE: dict = {}
KIND_META = {
    "building": {"label": "건축·구조물 화재", "period": "2021~2025", "big": "대규모 소실 비율(100㎡ 이상)"},
    "wild": {"label": "산불(임야 화재)", "period": "2020~2025", "big": "진화 60분 이상 비율"},
    "natural": {"label": "자연적 요인 화재", "period": "2020~2025", "big": "진화 60분 이상 비율"},
}


def _sgg_pop() -> dict:
    """시군구 인구. 파일 이름의 한글이 압축 해제 과정에서 깨져도 읽히도록 영문 이름을 먼저 보고, 없으면 data 폴더의 비슷한 파일을 찾는다."""
    import csv
    d = ROOT / "data"
    cands = [d / "sgg_population_2025-12.csv"] + sorted(d.glob("*2025-12*.csv"))
    for p in cands:
        if p.is_file():
            with open(p, encoding="utf-8-sig", newline="") as f:
                return {r["key"]: int(r["pop"]) for r in csv.DictReader(f)}
    return {}   # 인구 자료가 없어도 화재 건수 지도는 보이게 한다(인구 기준 값만 비어 있음)


def sgg_stats(kind: str = "building", year: int | None = None) -> dict:
    """시군구별 화재 집계. 키는 '시도|시군구(공백 제거)'이며 2018년 통계청 경계의 이름에 맞춘다."""
    kind = kind if kind in KIND_META else "building"
    key = (kind, year)
    if key in _SGG_CACHE:
        return _SGG_CACHE[key]
    import pandas as pd
    a = data.get()["all"]
    if year is not None:
        a = a[a["year"] == year]
    if kind == "building":
        d = a[(a["FIRE_TYPE_NM"] == "건축,구조물") & (a["year"] >= 2021)]
        big = (pd.to_numeric(d["SO_AREA"], errors="coerce").fillna(0) >= 100)
    else:
        d = a[a["FIRE_TYPE_NM"] == "임야"] if kind == "wild" else a[a["IGTN_DMNT_LCLSF_NM"].astype(str).str.strip() == "자연적인 요인"]
        big = d["long_supp"].fillna(False)
    sido = d["CTPV_NM"].astype(str).replace({"강원도": "강원특별자치도", "전라북도": "전북특별자치도", "": "세종특별자치시"})
    sgg = d["SGG_NM"].astype(str).str.replace(" ", "", regex=False).replace({"nan": ""})
    sgg = sgg.str.replace(r"^경기도", "", regex=True).str.replace(r"^(부천시).+구$", r"\1", regex=True)
    sgg = sgg.str.replace("화성시만세구", "화성시", regex=False).replace({"미추홀구": "남구"})
    # 연간 지도는 연말 관할을 쓰며 다년간 비교는 기존 2018 경계를 유지한다.
    gunwi_sido = "대구광역시" if year is not None and year >= 2023 else "경상북도"
    sido = sido.where(sgg != "군위군", gunwi_sido)
    sgg = sgg.where(~((sido == "세종특별자치시") & (sgg == "")), "세종시")
    t = pd.DataFrame({"s": sido, "g": sgg, "cas": d["casualty"].astype(int), "big": big.astype(int)})
    t = t[(t["g"] != "") & (t["s"] != "")]
    agg = t.groupby(["s", "g"]).agg(n=("cas", "size"), cas=("cas", "sum"), big=("big", "sum")).reset_index()
    pop = _sgg_pop()
    if gunwi_sido == "대구광역시" and "경상북도|군위군" in pop:
        pop.setdefault("대구광역시|군위군", pop.pop("경상북도|군위군"))
    rows = {f"{r.s}|{r.g}": {"n": int(r.n), "cas": int(r.cas), "big": int(r.big), "pop": pop.get(f"{r.s}|{r.g}", 0)}
            for r in agg.itertuples()}
    years = 1 if year is not None else (5 if kind == "building" else 6)
    meta = dict(KIND_META[kind], years=years, pop_note="주민등록 인구(2025년 12월 말, 행정안전부)")
    if year is not None:
        meta["period"] = str(year)
        meta["boundary_note"] = "2018 경계 바탕 · 군위군 대구 편입 반영" if year >= 2023 else "통계청 2018 경계 바탕"
    _SGG_CACHE[key] = {"meta": meta, "rows": rows}
    return _SGG_CACHE[key]


def warm_up() -> None:
    try:
        data.get()
        report.rule_book()
        STATE["ready"] = True
    except Exception as e:  # noqa: BLE001
        STATE["error"] = repr(e)


def cached(key, fn):
    with _cache_lock:
        if key in _cache:
            return _cache[key]
    val = fn()
    with _cache_lock:
        _cache[key] = val
    return val


class QueryError(ValueError):
    pass


def _year(q, key, default=None, minimum=2021):
    value = q.get(key, default)
    if value is None:
        return None
    try:
        year = int(value)
    except (TypeError, ValueError):
        year = 0
    if not minimum <= year <= 2025:
        raise QueryError(f"{key}는 {minimum}~2025년 사이의 정수로 선택해 주세요.")
    return year


def _years(q) -> list[int]:
    y = (q.get("years") or q.get("year") or "all")
    if y in ("all", "전체", ""):
        return list(range(2021, 2026))
    if "-" in y:
        a, b = y.split("-")
        start, end = (_year({"years": value}, "years") for value in (a, b))
        if start > end:
            raise QueryError("시작 연도가 종료 연도보다 늦습니다.")
        return list(range(start, end + 1))
    return [_year({"year": y}, "year")]


def _f(q, k, d):
    try:
        return float(q.get(k, d))
    except ValueError:
        return d


def run_analysis(kind: str, q: dict) -> dict:
    yrs = _years(q)
    place = q.get("place", "전체")
    outcome = q.get("outcome", "heavy_prop")
    if outcome not in data.OUTCOMES:
        outcome = "heavy_prop"
    sup = _f(q, "support", 0.01)
    feats = "basic" if q.get("features") == "basic" else "full"
    nb = int(_f(q, "buckets", 1024))
    if kind == "patterns":
        return analyses.a_patterns(yrs, place, outcome, sup, feats, nb)
    if kind == "regional":
        return analyses.a_regional(yrs, place, outcome)
    if kind == "linkage":
        return analyses.a_linkage(yrs, place)
    if kind == "rare":
        return analyses.a_rare(yrs, place)
    if kind == "validate":
        outs = [o for o in (q.get("outcomes") or "").split(",") if o in data.OUTCOMES] or None
        v = mining.validate(_year(q, "test_year", 2025, minimum=2022), place, outs, sup, feats, nb, sido=q.get("sido"))
        v["kind"] = "validate"
        return v
    return {"error": "알 수 없는 분석 종류입니다."}


def slim(result: dict, kind: str) -> dict:
    """화면으로 보낼 때는 상위 규칙만 남긴다(전체는 CSV로 내려받는다)."""
    r = dict(result)
    if kind == "patterns" and "all_rules" in r:
        r.pop("all_rules")
    if kind == "validate" and r.get("rules"):
        rules = r["rules"]
        r["scatter"] = [{"x": x["train_rr"], "y": x["test"]["rr"], "s": x["test"]["status"], "o": x["outcome"]}
                        for x in rules if x["train_rr"] and x["test"]["rr"]]
        rules = sorted(rules, key=lambda x: -(min(x["train_rr"] or 0, (x["test"]["rr"] or 0))))
        r["rules"] = rules[:120]
        r["n_rules_shown"] = len(r["rules"])
    return r


def record_markdown() -> str:
    conv = json.loads((ROOT / "content" / "research_conversation.json").read_text(encoding="utf-8"))
    v = cached(("validate", 2025), lambda: mining.validate(2025))
    L = ["# 화재 피해 패턴은 다른 해에도 반복될까?", "",
         "PCY 기반 복합 화재 피해 패턴의 재현성 검증과 건물별 점검 지도 구현", "",
         "## 연구 질문", "화재 기록에서 큰 피해와 함께 나타난 조건을 PCY로 찾고, 탐색에 쓰지 않은 이후 연도에서도 그 차이가 반복되는지 확인한다.", "",
         "## 현재 검증 결과 (2025년 검증)",
         f"- 규칙 탐색 기간: {v['train_years'][0]}~{v['train_years'][1]}년, 검증 연도: {v['test_year']}년",
         f"- 훈련 {v['n_train']:,}건, 검증 {v['n_test']:,}건, 대형 재산피해 기준 {v['prop_threshold_krw_thousand']:,.0f}천원(훈련 기간 95백분위 고정)",
         f"- 후보 규칙 {v['n_candidate_rules']}개 (선별 기준: 전체 {mining.CRITERIA['min_total']}건 이상, 결과 {mining.CRITERIA['min_outcome']}건 이상, 연관 배수 {mining.CRITERIA['min_ratio']}배 이상 — 연구팀이 정한 값)"]
    for k, c in v["summary"].get("by_outcome", {}).items():
        L.append(f"  - {data.OUTCOMES[k]}: " + ", ".join(f"{a} {n}개" for a, n in c.items()))
    L += ["", "## 지금까지의 연구 대화", ""]
    for i, it in enumerate(conv["items"], 1):
        L += [f"**Q{i}. {it['q']}**", "", it["a"], ""]
    return "\n".join(L)


ESRI_URL = "https://portal.esrikr.com/arcgis/rest/services/MOIS_KR_Buildings_v2/FeatureServer/0/query"
ESRI_FIELDS = ("objectid,building_id,building_name,buld_nm_dc,bdtyp_cd,gro_flo_co,und_flo_co,"
               "sig_cd,emd_cd,li_cd,street_name,house_number,lot_number")


def esri_buildings(bbox: str, offset: int) -> dict:
    """브라우저에서 건물 도형 서비스에 직접 접속하지 못할 때 쓰는 대체 경로(이 PC의 서버가 대신 조회)."""
    try:
        w, s, e, n = (float(x) for x in bbox.split(","))
    except ValueError:
        return {"error": "bbox 형식은 서,남,동,북 입니다."}
    params = {"where": "1=1", "f": "geojson", "geometryType": "esriGeometryEnvelope",
              "geometry": f"{w:.6f},{s:.6f},{e:.6f},{n:.6f}", "inSR": "4326", "outSR": "4326",
              "spatialRel": "esriSpatialRelIntersects", "outFields": ESRI_FIELDS,
              "orderByFields": "objectid ASC", "geometryPrecision": "6",
              "resultRecordCount": "1000", "resultOffset": str(max(0, offset))}
    try:
        with urllib.request.urlopen(ESRI_URL + "?" + urllib.parse.urlencode(params), timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as ex:  # noqa: BLE001
        return {"error": f"건물 도형 서비스 호출 실패: {ex}"}


def fire_buildings() -> dict:
    """화재가 난 건물을 지도에서 다른 색으로 칠하기 위한 선택 입력 파일(data/fire_buildings.csv).
    소방청 화재 기록에는 건물 주소·좌표가 없어서, 건물과 연결된 자료가 있을 때만 쓴다.
    열: building_id(행안부 건물 ID) 또는 lat,lng(위도,경도) — 둘 중 하나만 있어도 된다."""
    p = ROOT / "data" / "fire_buildings.csv"
    if not p.exists():
        return {"exists": False, "n": 0, "ids": [], "pts": []}
    ids, pts = [], []
    with p.open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            bid = (row.get("building_id") or "").strip()
            if bid:
                ids.append(bid)
            try:
                pts.append([float(row["lat"]), float(row["lng"])])
            except (KeyError, ValueError, TypeError):
                pass
    return {"exists": True, "n": len(ids) + len(pts), "ids": ids, "pts": pts}


class Handler(BaseHTTPRequestHandler):
    server_version = "FirePatternLab/1.0"

    def log_message(self, fmt, *args):  # 조용히
        pass

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False, default=float).encode("utf-8"),
                   "application/json; charset=utf-8")

    def do_GET(self):  # noqa: N802
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        path = u.path
        try:
            if path.startswith("/api/"):
                return self._api(path, q)
            if path in PAGES:
                return self._send(200, (STATIC / "index.html").read_bytes(), MIME[".html"])
            if path.startswith("/static/"):
                f = (STATIC / path[len("/static/"):]).resolve()
                if STATIC in f.parents and f.is_file():
                    return self._send(200, f.read_bytes(), MIME.get(f.suffix, "application/octet-stream"))
            self._send(404, "찾을 수 없습니다.".encode("utf-8"), "text/plain; charset=utf-8")
        except QueryError as e:
            self._json({"error": str(e)}, 400)
        except Exception as e:  # noqa: BLE001
            self._json({"error": f"서버 오류: {e}"}, 500)

    def do_POST(self):  # noqa: N802
        try:
            n = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            if self.path == "/api/save-key":
                if self.client_address[0] not in ("127.0.0.1", "::1"):
                    return self._json({"error": "이 컴퓨터에서만 저장할 수 있습니다."}, 403)
                save_key(str(body.get("name", "")), str(body.get("value", "")))
                return self._json({"ok": True})
            if self.path == "/api/emd-start":
                if self.client_address[0] not in ("127.0.0.1", "::1"):
                    return self._json({"error": "이 컴퓨터에서만 실행할 수 있습니다."}, 403)
                key = load_env().get("DATA_GO_KR_KEY", "")
                if not key:
                    return self._json({"error": "공공데이터포털 키가 없습니다. 설정에서 먼저 저장하세요."})
                return self._json({"ok": emd.start(key)})
            if self.path == "/api/agent":
                res = agent.ask(body.get("question", ""))
                res.update(agent.solar_explain(body.get("question", ""), res, load_env()))
                return self._json(res)
            self._json({"error": "알 수 없는 요청입니다."}, 404)
        except Exception as e:  # noqa: BLE001
            self._json({"error": f"서버 오류: {e}"}, 500)

    def _api(self, path: str, q: dict):
        if path == "/api/status":
            return self._json(STATE)
        if path == "/api/emd-probe":   # 읍면동 화재 API 응답 구조 확인용(키는 응답에 포함하지 않는다)
            key = load_env().get("DATA_GO_KR_KEY", "")
            if not key:
                return self._json({"error": "공공데이터포털 키가 저장돼 있지 않습니다."})
            raw = urllib.parse.unquote(key) if "%" in key else key   # Encoding 키를 넣었어도 한 번만 인코딩되게 한다
            rt = q.get("rt", "json")
            parts = [("serviceKey", urllib.parse.quote(raw, safe="")), ("pageNo", "1"), ("numOfRows", q.get("n", "5")),
                     ("startYmd", q.get("s", "20230101")), ("endYmd", q.get("e", "20230107")),
                     ("sidoNm", urllib.parse.quote(q.get("sido", "대전광역시")))]
            if rt != "none":
                parts.insert(3, ("resultType", rt))
            url = "https://apis.data.go.kr/1661000/FireDamageStatus/getOcByregionFpcnd?" + "&".join(f"{k}={v}" for k, v in parts)
            try:
                with urllib.request.urlopen(url, timeout=20) as r:
                    txt = r.read().decode("utf-8", "replace")
                    info = f"HTTP {r.status}"
            except urllib.error.HTTPError as e:
                txt = e.read().decode("utf-8", "replace")
                info = f"HTTP {e.code}"
            except Exception as e:  # noqa: BLE001
                return self._json({"error": str(e).replace(key, "***").replace(raw, "***")[:300]})
            out = f"[{info}] 요청 변수: " + ", ".join(k for k, _ in parts) + "\n" + txt
            return self._send(200, out.replace(key, "***").replace(raw, "***")[:6000].encode("utf-8"), "text/plain; charset=utf-8")
        if path == "/api/emd-progress":
            return self._json(dict(emd.PROG, has_data=emd.OUT.exists()))
        if path == "/api/emd-stats":
            return self._json(emd.stats() or {"error": "읍면동 자료가 아직 없습니다."})
        if path == "/api/keys":   # 키가 저장돼 있는지만 알려 주고, 값은 돌려주지 않는다
            env = load_env()
            return self._json({k: {"label": v, "set": bool(env.get(k))} for k, v in KEY_NAMES.items()})
        if path == "/api/meta":
            s = data.get()
            return self._json({"years": list(range(2021, 2026)), "places": s["places"], "sidos": s["sidos"],
                               "outcomes": data.OUTCOMES, "criteria": mining.CRITERIA,
                               "n_all": int(len(s["all"])), "n_building": int(len(s["b"])),
                               "n_building_2021_2025": int((s["b"]["year"] >= 2021).sum()),
                               "structs": sorted(s["b"]["BLDG_STRCTR_NM"].replace("", "기타 조").unique().tolist())})
        if path == "/api/summary":
            y = _year(q, "year", 2025)
            return self._json(cached(("summary", y), lambda: analyses.national_summary(y)))
        if path == "/api/region":
            return self._json(analyses.region_detail(_year(q, "year", 2025), q.get("sido", "")))
        if path == "/api/mine":
            rows = data.subset(_years(q), q.get("place", "전체"))
            feats = "basic" if q.get("features") == "basic" else "full"
            m = mining.mine_pairs(rows, feats, _f(q, "support", 0.01), int(_f(q, "buckets", 1024)))
            m["pairs"] = m["pairs"][:25]
            return self._json(m)
        if path in ("/api/analysis", "/api/validate"):
            kind = "validate" if path == "/api/validate" else q.get("kind", "patterns")
            key = (kind, tuple(sorted(q.items())))
            res = cached(key, lambda: run_analysis(kind, q))
            return self._json(slim(res, kind))
        if path == "/api/export":
            kind = q.get("kind", "patterns")
            res = cached((kind, tuple(sorted(q.items()))), lambda: run_analysis(kind, q))
            head, rows = analyses.to_csv_rows(res)
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(head)
            w.writerows(rows)
            return self._send(200, ("﻿" + buf.getvalue()).encode("utf-8"), "text/csv; charset=utf-8",
                              {"Content-Disposition": f"attachment; filename*=UTF-8''{urllib.parse.quote(kind)}.csv"})
        if path == "/api/report":
            return self._json(report.build(q))
        if path == "/api/facilities":
            return self._json(special.facility_list(q.get("q", "")))
        if path == "/api/facility":
            return self._json(special.facility_profile(q.get("m", ""), q.get("s", "")))
        if path == "/api/wildfire":
            if "wildfire" not in _cache:
                _cache["wildfire"] = special.wildfire()
            return self._json(_cache["wildfire"])
        if path == "/api/sgg-stats":
            return self._json(sgg_stats(q.get("kind", "building"), _year(q, "year")))
        if path == "/api/scorecheck":
            from . import scorecheck
            return self._json(scorecheck.check(_year(q, "test_year", 2025, minimum=2022), q.get("place", "전체")))
        if path == "/api/record.md":
            return self._send(200, record_markdown().encode("utf-8"), "text/markdown; charset=utf-8",
                              {"Content-Disposition": "attachment; filename*=UTF-8''research-record.md"})
        if path == "/api/conversation":
            return self._json(json.loads((ROOT / "content" / "research_conversation.json").read_text(encoding="utf-8")))
        if path == "/api/esri-buildings":
            return self._json(esri_buildings(q.get("bbox", ""), int(_f(q, "offset", 0))))
        if path == "/api/fire-buildings":
            return self._json(fire_buildings())
        self._json({"error": "알 수 없는 API입니다."}, 404)


def serve(host="127.0.0.1", port=8765, *, open_browser=False):
    srv = ThreadingHTTPServer((host, port), Handler)
    url = f"http://{host}:{srv.server_port}"
    threading.Thread(target=warm_up, daemon=True).start()
    print(f"파이어사이트: {url}  (자료를 불러오는 중입니다)", flush=True)
    if open_browser:
        import webbrowser
        threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
    with srv:
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
