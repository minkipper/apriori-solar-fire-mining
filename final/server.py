"""조치원읍 및 전국 브이월드(V-World) 연동 건물 화재 위험도 평가 지도 웹 서버.

- 화면에 필요한 HTML/CSS/JS/JSON 파일만 골라서 내보낸다.
- API 키는 .env에서 서버만 읽는다. 화면에는 건물, 주소 검색, 날씨, Solar의 결과만 보내고 키는 보내지 않는다.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

IS_FROZEN = getattr(sys, "frozen", False)
ROOT_DIR = Path(__file__).resolve().parent
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", ROOT_DIR)).resolve()
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(BUNDLE_DIR) not in sys.path:
    sys.path.insert(0, str(BUNDLE_DIR))

from scripts import building_tiles, vworld_service  # noqa: E402

SOLAR_API_URL = "https://api.upstage.ai/v1/chat/completions"
SOLAR_HTTP_MESSAGES = {
    401: "UPSTAGE_API_KEY가 맞지 않습니다. .env의 값을 확인해 주세요.",
    403: "이 UPSTAGE_API_KEY로는 Solar를 쓸 수 없습니다. 키의 권한을 확인해 주세요.",
    429: "Solar 사용량 한도에 걸렸습니다. 조금 뒤에 다시 눌러 주세요.",
}
MAX_PROMPT_CHARS = 12_000  # 보통 2천 자 안팎. 잘못된 요청 하나가 Solar 사용량을 크게 쓰지 못하게 한다
# 키가 없을 때 보여 줄 실제 Solar 답변 1건. "example_of"에 어느 건물의 답변인지 적혀 있다.
DEMO_CHECKLIST_PATH = BUNDLE_DIR / "data" / "demo_checklist.json"
DEFAULT_SOLAR_MODELS = ("solar-pro4", "solar-pro3", "solar-pro2")


class BadRequest(ValueError):
    """화면이 보낸 내용이 잘못되어 400으로 답할 때."""


def load_upstage_config() -> tuple[str, str]:
    """시스템 환경변수 또는 외부 .env 파일에서 UPSTAGE_API_KEY와 UPSTAGE_MODEL을 읽어온다."""
    env_vals, _ = vworld_service.read_external_env()
    key = vworld_service.load_key("UPSTAGE_API_KEY")
    model = (os.environ.get("UPSTAGE_MODEL") or env_vals.get("UPSTAGE_MODEL") or "").strip()
    return key, model


def _extract_json_object(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if m:
        cleaned = m.group(1)
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    return json.loads(cleaned)


def _checklist_prompt(payload: dict[str, Any]) -> str:
    """화면에서 받은 건물 분석 결과를 Solar에게 보낼 글로 옮긴다."""
    b = payload.get("building") or {}
    ev = payload.get("evaluation") or {}
    env_ctx = payload.get("environment") or {}
    rules = payload.get("matched_rules") or []

    rules_lines = []
    for i, r in enumerate(rules[:3], 1):
        items_str = " + ".join(r.get("items") or [])
        rules_lines.append(
            f"{i}) [{items_str}] -> {r.get('primary_target', '위험')} 평균의 {r.get('max_lift', r.get('max_ratio', 1.0))}배(향상도) "
            f"(발화: {r.get('top_cause', '미상')}, 확산: {r.get('top_spread', '미상')})"
        )
    rules_text = "\n".join(rules_lines) if rules_lines else "발동된 고위험 PCY 규칙 없음"

    poi_names = ", ".join((b.get("fire_poi_names") or [])[:5])
    poi_types = ", ".join(b.get("fire_poi_types") or [])
    factors_text = ", ".join(b.get("risk_factors") or []) or "특이 취약 요인 없음"

    similar_cases = payload.get("similar_cases") or []
    cases_block = ""
    if similar_cases:
        case_lines = []
        for i, c in enumerate(similar_cases[:4], 1):
            tag = "동일지역" if c.get("is_same_region") else "전국유사(LSH)"
            case_lines.append(
                f"{i}) [{tag} · 유사도 {round(float(c.get('jaccard', 0)) * 100)}%] "
                f"{c.get('date', '-')} {c.get('region', '')} ({c.get('center', '')}) | "
                f"{c.get('place', '')} · {c.get('structure', '')} | "
                f"원인: {c.get('cause', '')} · 피해: {c.get('property_display', '')} ({c.get('casualties', '')})"
            )
        cases_block = "\n- 실제 과거 유사 화재 사례 (지역 이력 + MinHash·LSH 매칭):\n" + "\n".join(case_lines)

    cas = payload.get("casualty") or {}
    if cas.get("n"):
        score_text = (
            f"- 화면에 보이는 점수(인명피해): {cas.get('score', 0)}점 / 100점 ({cas.get('level', '-')})\n"
            f"- 근거: 조건이 같은 과거 화재 {cas['n']:,}건 중 {cas.get('pos', 0):,}건에서 인명피해 (전체 건물 화재 평균의 {float(cas.get('lift') or 0):.1f}배)"
        )
    else:
        score_text = (
            f"- 화면에 보이는 점수(재산피해): {ev.get('dynamicScore', 0)}점 / 100점 ({ev.get('dynamicGrade', '-')})\n"
            f"- 점수 구성: PCY(k=2) {ev.get('pcyBonus', 0)}/60점 + 물리·공간 {ev.get('spatialBase', 0)}/40점"
        )

    return f"""다음 건물의 실시간 화재 위험도 분석 결과를 바탕으로, 건물 관리자·거주자·점검자가 지금 바로 실행할 수 있는 맞춤형 화재 예방 브리핑과 체크리스트를 작성해 주세요.

[건물 정보]
- 건물명: {b.get('name') or '건물'} ({b.get('subdistrict') or '-'})
- 주소: {b.get('address') or '-'}
- 주용도: {b.get('usage') or '-'} / 주구조: {b.get('structure') or '-'} / 지붕: {b.get('roof_type') or '-'}
- 준공연도: {f"{b.get('built_year')}년 (경과 {b.get('age')}년)" if b.get('built_year') else '미기재'} / 지상 {b.get('floors') or '-'}층 / 연면적 {b.get('total_area_m2') or '-'}㎡
- 외곽선 20m 이내 인접 건물: {b.get('neighbor_count_30m', 0)}동
- 최근접 소방서: {b.get('nearest_fire_station') or '-'} ({b.get('dist_fire_station_m', '-')}m){f" / 소화전 거리: {b.get('dist_hydrant_m')}m" if b.get('dist_hydrant_m') is not None else ""}
- 입점 화기 취급 업소(POI): {b.get('fire_poi_count', 0)}곳 ({poi_types or '없음'}{f' / 예: {poi_names}' if poi_names else ''})

[위험도 분석 결과]
{score_text}
- 물리·공간 취약 요인: {factors_text}
- 현재 환경 조건: {env_ctx.get('time', '-')}, {env_ctx.get('season', '-')}, 습도 {env_ctx.get('humidity', '-')}%, 풍속 {env_ctx.get('wind', '-')} m/s
- 발동된 PCY(k=2) 복합 위험 규칙:
{rules_text}{cases_block}

[출력 형식 — 반드시 아래 JSON 객체만 출력하고 다른 텍스트는 넣지 마세요]
{{
  "summary": "이 건물이 현재 조건에서 왜 위험한지(또는 양호한지) 핵심 원인을 짚어주는 2~3문장의 한국어 브리핑",
  "items": [
    {{
      "priority": "긴급",
      "title": "짧고 명확한 점검 항목 제목 (15자 내외)",
      "detail": "해당 건물 속성과 PCY 규칙·현재 기상에 맞춘 구체적 실행 조치 1문장"
    }}
  ]
}}
- items는 중요도 순으로 정확히 4~5개 작성하고, priority는 반드시 "긴급", "중요", "권장" 중 하나만 사용하세요.
- 추상적인 일반론 대신 위 건물 데이터(구조, 용도, 노후도, 입점 화기업소, 발동된 PCY 규칙, 기상)를 직접 근거로 언급하세요."""


def generate_solar_checklist(payload: dict[str, Any]) -> dict[str, Any]:
    """건물 분석 결과를 바탕으로 Upstage Solar 실시간 맞춤 예방 체크리스트를 생성한다."""
    api_key, configured_model = load_upstage_config()
    if not api_key and DEMO_CHECKLIST_PATH.is_file():
        return json.loads(DEMO_CHECKLIST_PATH.read_text(encoding="utf-8"))
    if not api_key:
        raise RuntimeError("UPSTAGE_API_KEY가 설정되어 있지 않습니다. (.env 또는 시스템 환경변수 확인)")
    try:
        user_prompt = _checklist_prompt(payload)
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise BadRequest("건물 정보의 형식이 올바르지 않습니다.") from exc
    if len(user_prompt) > MAX_PROMPT_CHARS:
        raise BadRequest("건물 정보가 너무 깁니다.")

    models_to_try = [configured_model] if configured_model else []
    for m in DEFAULT_SOLAR_MODELS:
        if m not in models_to_try:
            models_to_try.append(m)

    for model_name in models_to_try:
        req_body = json.dumps(
            {
                "model": model_name,
                "messages": [
                    {
                        "role": "system",
                        "content": "당신은 대한민국 소방안전 및 화재 데이터 분석 전문가입니다. 항상 유효한 JSON 객체만 출력합니다.",
                    },
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.25,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        req = urllib.request.Request(
            SOLAR_API_URL,
            data=req_body,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "User-Agent": "FireRiskMapSolar/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            content = raw["choices"][0]["message"]["content"]
            parsed = _extract_json_object(content)
            items = parsed.get("items")
        except urllib.error.HTTPError as exc:
            err_body = exc.read(2000).decode("utf-8", errors="ignore")
            if exc.code in (400, 404) and "model" in err_body.lower():
                continue  # 이 키로는 쓸 수 없는 모델이면 다음 모델로
            print(f"[Solar] HTTP {exc.code}: {vworld_service.mask_keys(err_body[:300])}", flush=True)
            raise RuntimeError(SOLAR_HTTP_MESSAGES.get(exc.code, f"Solar가 답하지 못했습니다. (HTTP {exc.code})")) from exc
        except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
            raise RuntimeError("Solar의 답변을 읽지 못했습니다. 다시 눌러 주세요.") from exc
        except OSError as exc:
            raise RuntimeError("Solar에 연결하지 못했습니다. 잠시 뒤에 다시 눌러 주세요.") from exc

        clean_items = []
        for it in items[:5] if isinstance(items, list) else []:
            if not isinstance(it, dict):
                continue
            prio = str(it.get("priority") or "중요").strip()
            if prio not in {"긴급", "중요", "권장"}:
                prio = "중요"
            title = str(it.get("title") or "").strip()
            detail = str(it.get("detail") or "").strip()
            if title or detail:
                clean_items.append({"priority": prio, "title": title, "detail": detail})
        summary = str(parsed.get("summary") or "").strip()
        if not summary and not clean_items:
            raise RuntimeError("Solar의 답변이 비어 있습니다. 다시 눌러 주세요.")
        return {"summary": summary, "items": clean_items, "model": model_name}

    raise RuntimeError("이 키로 쓸 수 있는 Solar 모델이 없습니다. .env의 UPSTAGE_MODEL을 확인해 주세요.")


# 화면이 직접 받는 파일만 내보낸다. 그 밖의 파일(.env, 코드, 원본 CSV, 캐시, 폴더 목록)은 404.
# 화면이 새 정적 파일을 받아야 하면 여기에 경로를 추가한다.
PUBLIC_FILES = frozenset(
    {
        "/index_lsh.html",
        "/report_lsh.html",
        "/static/app_lsh.js",
        "/static/report_lsh.js",
        "/static/style.css",
        "/static/leaflet/leaflet.css",
        "/static/leaflet/leaflet.js",
        "/data/jochiwon_pcy_bonferroni_rules.json",
        "/data/casualty_tree.json",
    }
)
# 브라우저 주소창이나 다른 사이트가 이 서버를 다른 이름으로 부르는 것(DNS 리바인딩)을 막는다.
ALLOWED_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "[::1]"})
# 이 서버에서 받은 파일만 실행한다. 자료에 이상한 글이 섞여 들어와도 코드로 돌지 않고, 다른 사이트가 이 화면을 끼워 넣지 못한다.
CONTENT_SECURITY_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


def _texts(value: Any, limit: int = 60) -> list[str]:
    """화면에서 받은 목록이 정말 글자 목록인지 확인한다."""
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > limit or not all(isinstance(x, str) for x in value):
        raise BadRequest("요청 내용의 형식이 올바르지 않습니다.")
    return value


class JochiwonRequestHandler(SimpleHTTPRequestHandler):
    """허용한 정적 파일과 /api 주소만 답하는 핸들러."""

    server_version = "FireRiskMap"  # 파이썬 버전을 알려 주지 않는다
    sys_version = ""
    timeout = 30  # 연결만 해 놓고 아무것도 보내지 않는 상대를 계속 기다리지 않는다
    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        ".html": "text/html; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
        ".json": "application/json; charset=utf-8",
    }

    def end_headers(self) -> None:
        # CORS 헤더를 보내지 않는다: 화면과 API가 같은 주소라 필요 없고,
        # "*"로 열어 두면 사용자가 방문한 아무 웹사이트가 이 서버의 응답을 읽을 수 있다.
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_OPTIONS(self) -> None:
        self.send_error(405, "Method Not Allowed")

    def do_HEAD(self) -> None:
        self.send_error(405, "Method Not Allowed")

    def _host_allowed(self) -> bool:
        server_host = self.server.server_address[0] if self.server else "127.0.0.1"
        if server_host not in ("127.0.0.1", "localhost", "::1"):
            return True  # --host로 다른 주소에 연 경우는 사용자가 의도한 공개 실행
        host = (self.headers.get("Host") or "").strip().lower()
        hostname = host.rsplit(":", 1)[0] if not host.endswith("]") else host
        return hostname in ALLOWED_HOSTNAMES

    def _open_path(self) -> urllib.parse.SplitResult | None:
        """주소를 나누고, 받아도 되는 요청인지 확인한다. 안 되면 거절하는 답을 보내고 None."""
        try:
            parsed = urllib.parse.urlsplit(self.path)
        except ValueError:
            self.send_error(400, "Bad Request")
            return None
        if not self._host_allowed():
            self.send_error(403, "Forbidden host")
            return None
        # 다른 사이트가 <img> 같은 것으로 우리 API를 몰래 불러 키의 하루 사용량을 쓰는 것을 막는다.
        # 요청을 보낸 곳은 브라우저가 이 헤더에 적는다. 주소창에 직접 친 경우는 none이다.
        if parsed.path.startswith("/api/") and self.headers.get("Sec-Fetch-Site", "none") not in ("same-origin", "none"):
            self.send_error(403, "Cross-site request")
            return None
        # 그 헤더를 안 보내는 브라우저(오래된 것, 다른 컴퓨터에서 http로 연 것)는 Origin으로 한 번 더 확인한다
        origin = self.headers.get("Origin")
        if origin and origin.split("//")[-1].lower() != (self.headers.get("Host") or "").strip().lower():
            self.send_error(403, "Cross-site request")
            return None
        return parsed

    def _read_json(self, max_bytes: int) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= max_bytes:
                raise BadRequest("요청 본문 크기가 올바르지 않습니다.")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except BadRequest:
            raise
        except (ValueError, RecursionError) as exc:
            raise BadRequest("요청이 올바른 JSON이 아닙니다.") from exc
        if not isinstance(payload, dict):
            raise BadRequest("요청 내용의 형식이 올바르지 않습니다.")
        return payload

    def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _answer(self, work: Callable[[], dict[str, Any]]) -> None:
        """API 하나를 처리한다. 실패하면 화면에는 짧은 이유를, 서버 창에는 자세한 내용을 남긴다. 둘 다 키는 가린다."""
        try:
            result, status = work(), 200
        except (ConnectionError, TimeoutError):  # 본문을 받다가 끊김
            raise
        except BadRequest as exc:
            result, status = {"error": str(exc)}, 400
        except building_tiles.MissingKeyError as exc:
            result, status = {"error": str(exc), "no_key": True}, 503
        except Exception as exc:
            known = type(exc) is RuntimeError  # 우리 코드가 이유를 적어 던진 것
            detail = f"{exc} / {exc.__cause__ or ''}" if known else traceback.format_exc()
            print(f"[오류] {self.command} {self.path.split('?')[0]}: {vworld_service.mask_keys(detail)}", flush=True)
            message = str(exc) if known else "처리하다 문제가 생겼습니다. 서버 창에 적힌 내용을 확인해 주세요."
            result, status = {"error": vworld_service.mask_keys(message)}, 502 if known else 500
        self._send_json(result, status)

    def do_POST(self) -> None:
        parsed = self._open_path()
        if parsed is None:
            return
        # 다른 사이트가 사용자 몰래 보낸 요청(예: Solar API 사용량 소모)을 막는다.
        # application/json 요청은 브라우저가 사전 확인을 거치는데, 이 서버는 CORS를 허용하지 않으므로 막힌다.
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            self._send_json({"error": "Content-Type은 application/json이어야 합니다."}, status=415)
        elif parsed.path == "/api/ai/checklist":
            self._answer(lambda: generate_solar_checklist(self._read_json(200_000)))
        elif parsed.path == "/api/fires/similar":
            self._answer(self._similar_fires)
        else:
            self._send_json({"error": "지원하지 않는 POST 경로입니다."}, status=404)

    def _similar_fires(self) -> dict[str, Any]:
        from scripts import similar_fire_lsh

        payload = self._read_json(100_000)
        top_k = payload.get("top_k", 3)
        if not isinstance(top_k, int):
            raise BadRequest("top_k는 숫자여야 합니다.")
        question: dict[str, Any] = {
            "nearest_station": str(payload.get("nearest_fire_station") or "")[:200],
            "top_k": max(1, min(10, top_k)),
            "prefer_casualty": bool(payload.get("prefer_casualty")),
        }
        for name in ("address", "subdistrict", "usage", "building_name"):
            question[name] = str(payload.get(name) or "")[:200]
        for name in ("static_basket", "env_items", "fire_poi_types"):
            question[name] = _texts(payload.get(name))
        return similar_fire_lsh.get_lsh_index().query(**question)

    def do_GET(self) -> None:
        parsed = self._open_path()
        if parsed is None:
            return
        query = {k: v[0].strip() for k, v in urllib.parse.parse_qs(parsed.query).items()}
        api = {
            "/api/weather": self._weather,
            "/api/vworld/search": self._search,
            "/api/buildings/tile": self._tile,
        }.get(parsed.path)
        if api:
            self._answer(lambda: api(query))
            return
        path = "/index_lsh.html" if parsed.path == "/" else parsed.path
        if path not in PUBLIC_FILES:
            self.send_error(404, "Not Found")
            return
        self.path = path
        super().do_GET()

    def _weather(self, query: dict[str, str]) -> dict[str, Any]:
        try:
            lat, lon = float(query.get("lat", "")), float(query.get("lon", ""))
        except ValueError:
            raise BadRequest("위경도가 올바르지 않습니다.") from None
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            raise BadRequest("위경도 범위를 벗어났습니다.")
        return vworld_service.fetch_live_weather(lat, lon)

    def _search(self, query: dict[str, str]) -> dict[str, Any]:
        q = query.get("q", "")[:100]
        if not q:
            return {"items": []}
        if not building_tiles.has_key():
            return {"items": building_tiles.search_saved(q)}
        try:
            return {"items": vworld_service.search_vworld_places(q, size=8)}
        except RuntimeError:
            saved = building_tiles.search_saved(q)  # 브이월드가 안 되면 저장해 둔 조치원읍에서라도 찾는다
            if saved:
                return {"items": saved}
            raise

    def _tile(self, query: dict[str, str]) -> dict[str, Any]:
        try:
            ix, iy = int(query.get("x", "")), int(query.get("y", ""))
        except ValueError:
            ix = iy = 0
        if not (12400 <= ix <= 13200 and 4100 <= iy <= 4875):  # 우리나라를 덮는 범위
            raise BadRequest("지도 칸 번호가 올바르지 않습니다.")
        return building_tiles.get_tile(ix, iy, full=query.get("full") == "1", have=query.get("have", ""))


class MapServer(ThreadingHTTPServer):
    # 윈도우에서는 이 값이 켜져 있으면 같은 포트에 서버가 두 개 켜지고, 새로 켠 것 대신 예전 것이 답한다
    allow_reuse_address = os.name != "nt"

    def handle_error(self, request: Any, client_address: Any) -> None:
        # 지도를 옮기면 브라우저가 앞의 요청을 끊는다. 받을 사람이 없을 뿐이므로 넘어간다
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)


def main(default_path: str = "") -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(errors="replace")
            except Exception:
                pass

    parser = argparse.ArgumentParser(description="조치원읍 및 전국 브이월드 화재 위험도 지도 웹 서버")
    parser.add_argument("--host", default="127.0.0.1", help="바인딩 호스트 (기본: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="포트 번호 (기본: 8000)")
    parser.add_argument("--open", dest="open_browser", action="store_true", help="서버 시작 후 브라우저 자동 열기")
    parser.add_argument("--no-browser", dest="no_browser", action="store_true", help="브라우저 자동 열기 비활성화")
    args = parser.parse_args()

    _, env_file = vworld_service.read_external_env()
    vworld_state = "활성화됨" if building_tiles.has_key() else "미설정 (저장해 둔 조치원읍만 볼 수 있음)"
    solar_key, _ = load_upstage_config()
    solar_state = "활성화됨" if solar_key else "미설정 (UPSTAGE_API_KEY 필요)"

    raw_fire_csv = BUNDLE_DIR / "data" / "소방청_화재현황_2020_2025.csv.gz"
    csv_state = f"포함됨 ({raw_fire_csv.stat().st_size / (1024 * 1024):.1f}MB)" if raw_fire_csv.is_file() else "없음"
    env_source = str(env_file) if env_file else "시스템 환경변수 전용 (.env 미감지)"

    handler = partial(JochiwonRequestHandler, directory=str(BUNDLE_DIR))
    chosen_port = args.port
    server: MapServer | None = None
    for candidate_port in range(args.port, args.port + 11):
        try:
            server = MapServer((args.host, candidate_port), handler)
            chosen_port = candidate_port
            break
        except OSError:
            continue

    if server is None:
        print(f"[오류] 포트 {args.port}-{args.port + 10} 바인딩에 실패했습니다.")
        if IS_FROZEN:
            input("엔터 키를 누르면 종료합니다...")
        sys.exit(1)

    url = f"http://localhost:{chosen_port}" if args.host in ("127.0.0.1", "0.0.0.0", "localhost") else f"http://{args.host}:{chosen_port}"
    open_url = f"{url}{default_path}"
    print("=" * 68)
    print(f"[실행] 대한민국 건물 화재 위험도 지도 서버: {open_url}")
    print(f"   - 환경설정 소스 : {env_source}")
    print(f"   - 브이월드 API  : {vworld_state}")
    print(f"   - Solar AI API  : {solar_state}")
    print(f"   - 소방청 6개년 원본 데이터 : {csv_state}")
    if chosen_port != args.port:
        print(f"   - 포트 {args.port}번은 이미 쓰는 중이라 {chosen_port}번으로 열었습니다. 예전 서버 창이 켜져 있으면 닫아 주세요.")
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print("   - 주의: 같은 네트워크의 다른 사람도 이 지도를 열고 내 API 키의 사용량을 쓸 수 있습니다.")
    print("   - 종료하려면 이 창을 닫거나 Ctrl+C를 누르세요.")
    print("=" * 68)

    should_open = (IS_FROZEN or args.open_browser or bool(default_path)) and not args.no_browser
    if should_open:
        threading.Thread(
            target=lambda: (time.sleep(0.45), webbrowser.open(open_url)),
            daemon=True,
        ).start()

    threading.Thread(target=building_tiles.save_home_area, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n서버를 종료합니다.")
    finally:
        server.server_close()
        building_tiles.shutdown()


if __name__ == "__main__":
    main()
