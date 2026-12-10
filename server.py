"""재난관리구 웹 서버: 구 기준 재난 홈 + 재난별 지도 + 브이월드(V-World) 연동 건물 화재 위험도 지도.

- 첫 화면은 서울 구 하나를 기준으로 한 재난 홈 (/api/local/*, static/local.js)

- 화면 파일은 공개 목록(is_public_path)에 있는 것만 내보낸다. 저장소 폴더에는 .env(키), .git, 원본 CSV(개인 단위 기록)가 있다
- 주소창 호스트가 IP·localhost·ALLOWED_HOSTS일 때만 응답한다 (host_allowed, DNS 리바인딩 막기)
- 서버 측 .env의 VWORLD_API_KEY를 안전하게 프록시하여 전국 건물(GIS건물통합정보), 장소/주소 검색, 공식 배경지도 타일 제공
- 화면과 API는 같은 주소에서만 쓴다 (다른 사이트에 CORS를 열지 않는다). 알림 승인은 decide_rejection 규칙을 통과해야 한다
- `--demo`: 브이월드 키 없이 저장된 조치원읍 스냅샷과 공개 배경지도로 실행 (scripts/demo_data.py)
"""

from __future__ import annotations

import argparse
import hmac
import ipaddress
import json
import logging
import posixpath
import sys
import urllib.error
import urllib.parse
import urllib.request
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts import alert_service, demo_data, env_config, hazard_registry, local_service, vworld_service  # noqa: E402
from scripts import seoul_districts  # noqa: E402

ALLOWED_WMTS_LAYERS = {
    "Base": "png",
    "white": "png",
    "midnight": "png",
    "Hybrid": "png",
    "Satellite": "jpeg",
}

log = logging.getLogger("server")

# 브라우저에 내보내는 파일. 이 밖의 파일과 폴더 목록은 404다.
# 저장소 폴더를 통째로 열면 .env(API 키), .git, data/의 원본 CSV(성별·나이·시군구가 든 개인 단위 기록)가 새어 나간다.
# 화면이 새 파일을 직접 받아야 하면 여기에 더한다.
PUBLIC_FILES = {"/", "/index.html"}
PUBLIC_DATA = {
    "/" + seoul_districts.BOUNDARY_URL,  # 서울 구 경계 (static/local.js)
    "/data/jochiwon_pcy_rules.json",  # 건물 화재 규칙 (static/app.js)
    "/data/validation_report.json",
    "/data/casualty_tree.json",
}
PUBLIC_DIRS = {"/static/": (".js", ".css")}  # 바로 아래 파일만, 이 확장자만
SEARCH_MAX_CHARS = 100
CLIENT_GONE = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)  # 응답을 쓰는 중 브라우저가 연결을 끊음


def is_public_path(url_path: str) -> bool:
    """주소의 경로(%-인코딩 그대로)가 공개 목록에 있으면 True. '..', 역슬래시, 숨김 파일은 받지 않는다."""
    path = urllib.parse.unquote(url_path)
    if "\\" in path or "\x00" in path or posixpath.normpath(path) != path:
        return False
    if path in PUBLIC_FILES or path in PUBLIC_DATA:
        return True
    for prefix, extensions in PUBLIC_DIRS.items():
        name = path[len(prefix):]
        if path.startswith(prefix) and name and "/" not in name and not name.startswith(".") and name.endswith(extensions):
            return True
    return False


def host_allowed(host_header: str | None) -> bool:
    """DNS 리바인딩 막기: 다른 사이트가 자기 도메인을 127.0.0.1로 돌려 이 서버를 읽지 못하게,
    Host가 IP 숫자, localhost, 또는 .env의 ALLOWED_HOSTS(쉼표로 구분)에 있는 이름일 때만 받는다."""
    if not host_header:  # Host를 안 보내는 도구(HTTP/1.0). 브라우저는 늘 보낸다
        return True
    hostname = (urllib.parse.urlsplit("//" + host_header).hostname or "").lower()
    if not hostname:
        return False
    if hostname == "localhost" or hostname.endswith(".localhost"):
        return True
    try:
        ipaddress.ip_address(hostname)
        return True
    except ValueError:
        pass
    allowed = {h.strip().lower() for h in env_config.env_value("ALLOWED_HOSTS").split(",") if h.strip()}
    return hostname in allowed

# 바깥 서비스(예보·브이월드) 실패나 예상 못 한 오류 때 화면에 보내는 말. 자세한 내용은 서버 기록(log)에만 남긴다
UPSTREAM_ERROR = "날씨 예보나 브이월드에서 자료를 받지 못했습니다. 잠시 뒤 다시 시도해 주세요. (자세한 내용은 서버 기록)"

ADMIN_TOKEN_NAME = "ALERT_ADMIN_TOKEN"  # .env 또는 환경변수. 정하면 알림 승인에 X-Admin-Token 헤더가 필요하다


def _is_loopback(client_ip: str) -> bool:
    try:
        ip = ipaddress.ip_address(client_ip)
    except ValueError:
        return False
    return (getattr(ip, "ipv4_mapped", None) or ip).is_loopback


def _is_loopback_host(host: str) -> bool:
    return host == "localhost" or _is_loopback(host)


def decide_rejection(headers: Any, client_ip: str, admin_token: str) -> tuple[int, str] | None:
    """알림 승인 요청(POST /api/alerts/decide)을 막아야 하면 (상태 코드, 이유), 받아도 되면 None.

    - 다른 사이트가 사용자의 브라우저를 빌려 승인하지 못하게 JSON 본문만 받고, Origin이 오면 이 서버 주소와 같아야 한다.
      (JSON 요청은 브라우저가 먼저 허락을 묻는데(preflight), 이 서버는 다른 사이트를 허락하지 않는다)
    - admin_token(ALERT_ADMIN_TOKEN)을 정했으면 X-Admin-Token 헤더가 같아야 한다.
      정하지 않았으면 이 컴퓨터(127.0.0.1)에서 온 요청만 받는다.
    """
    content_type = (headers.get("Content-Type") or "").split(";")[0].strip().lower()
    if content_type != "application/json":
        return 415, "JSON(Content-Type: application/json)으로 보내야 합니다."
    origin = headers.get("Origin")
    if origin is not None and urllib.parse.urlparse(origin).netloc != (headers.get("Host") or ""):
        return 403, "다른 사이트에서 온 요청은 받지 않습니다."
    if admin_token:
        sent = (headers.get("X-Admin-Token") or "").encode("utf-8")
        if not hmac.compare_digest(sent, admin_token.encode("utf-8")):
            return 401, "관리자 토큰이 맞지 않습니다."
    elif not _is_loopback(client_ip):
        return 403, f"다른 컴퓨터에서 승인하려면 서버의 .env에 {ADMIN_TOKEN_NAME}을 정하세요."
    return None


class JochiwonRequestHandler(SimpleHTTPRequestHandler):
    """GeoJSON MIME 타입, UTF-8 인코딩 및 브이월드 백엔드 프록시 엔드포인트를 지원하는 핸들러."""

    # True면 브이월드 대신 저장된 조치원읍 데이터를 쓴다 (python server.py --demo)
    demo_mode = False

    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        ".html": "text/html; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".geojson": "application/geo+json; charset=utf-8",
    }

    server_version = "DisasterHome"  # 응답 헤더에 Python 버전을 드러내지 않는다
    sys_version = ""

    def end_headers(self) -> None:
        # CORS 헤더는 보내지 않는다: 화면이 같은 주소에서 API를 부르므로 필요 없고,
        # 열어 두면 다른 사이트가 브이월드 키로 건물·검색을 부르거나 알림을 승인할 수 있다
        if not getattr(self, "_custom_cache", False):
            self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")  # 다른 사이트가 화면을 틀에 넣어 승인 버튼을 누르게 하지 못하게
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        super().end_headers()

    def parse_request(self) -> bool:
        # 모든 요청(GET·HEAD·POST)이 여기를 지난다
        if not super().parse_request():
            return False
        if not host_allowed(self.headers.get("Host")):
            self.send_error(403, "Host not allowed")
            return False
        return True

    def send_head(self):  # type: ignore[override]
        # 정적 파일은 do_GET과 do_HEAD 모두 여기를 지난다: 공개 목록에 없으면 404
        if not is_public_path(urllib.parse.urlparse(self.path).path):
            self.send_error(404, "Not Found")
            return None
        return super().send_head()

    def list_directory(self, path):  # type: ignore[override]
        self.send_error(404, "Not Found")  # 폴더 목록은 보여주지 않는다
        return None

    def handle(self) -> None:
        try:
            super().handle()
        except CLIENT_GONE:  # 브라우저가 응답을 받기 전에 페이지를 닫거나 요청을 취소함: 오류가 아니다
            self.close_connection = True

    def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except CLIENT_GONE:  # 위 handle과 같은 경우. 여기서 잡아야 API의 except Exception이 '예보 실패'로 오해하지 않는다
            self.close_connection = True

    def _send_upstream_error(self, **extra: Any) -> None:
        """except 블록 안에서 부른다: 예외 내용(주소·키가 섞일 수 있음)은 기록에만 남기고 화면에는 UPSTREAM_ERROR."""
        log.exception("요청 처리 실패: %s", self.path)
        self._send_json({"error": UPSTREAM_ERROR, **extra}, status=502)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/weather":
            try:
                lat = float((qs.get("lat", [""])[0] or "").strip())
                lon = float((qs.get("lon", [""])[0] or "").strip())
                if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
                    raise ValueError("위경도 범위를 벗어났습니다.")
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=400)
                return

            try:
                weather = vworld_service.fetch_live_weather(lat, lon)
                self._send_json(weather)
            except Exception:
                self._send_upstream_error()
            return

        if path in ("/api/local/places", "/api/local/home", "/api/local/map"):
            # 구 기준 홈(재난관리구): 서울 구 목록 · 이 구의 재난 카드 · 재난별 25개 구 지도 (scripts/local_service.py)
            gu = (qs.get("gu", [""])[0] or "").strip() or None
            try:
                if path == "/api/local/places":
                    self._send_json(local_service.get_places())
                elif path == "/api/local/home":
                    self._send_json(local_service.get_home(gu))
                else:
                    self._send_json(local_service.get_map((qs.get("hazard", [""])[0] or "").strip(), gu))
            except ValueError as exc:  # 모르는 구·재난 이름
                self._send_json({"error": str(exc)}, status=400)
            except Exception:  # 예보 서버 연결 실패 등
                self._send_upstream_error()
            return

        if path == "/api/hazards":
            # 전국 재난 탭 목록 (화재 제외). 화면이 이 목록으로 탭 버튼을 만든다 (scripts/hazard_registry.py)
            self._send_json({"hazards": hazard_registry.list_hazards()})
            return

        if path in ("/api/hazard/overview", "/api/heat/overview", "/api/alerts"):
            # 재난 개요: 시도별 위험 단계 (?hazard=heat|cold|air|rain|wind|dry, 폭염만 ?date= 과거 날짜)
            # 알림 초안: 같은 개요에서 '주의' 이상인 시도·날짜마다 초안 (scripts/alert_service.py)
            # /api/heat/overview 는 예전 주소 호환용
            hazard = "heat" if path == "/api/heat/overview" else (qs.get("hazard", ["heat"])[0] or "heat").strip()
            date = (qs.get("date", [""])[0] or "").strip() or None
            if hazard not in hazard_registry.keys():
                self._send_json({"error": f"알 수 없는 재난입니다: {hazard}"}, status=400)
                return
            try:
                overview = hazard_registry.get_overview(hazard, date)
                if path == "/api/alerts":
                    self._send_json({"hazard": hazard, "alerts": alert_service.build_drafts(overview)})
                else:
                    self._send_json(overview)
            except ValueError as exc:
                self._send_json({"error": str(exc), "alerts": []}, status=400)
            except Exception:  # 예보 서버 연결 실패 등
                self._send_upstream_error(alerts=[])
            return

        if path == "/api/vworld/status":
            if self.demo_mode:
                self._send_json({"configured": True, "demo": True, "center": demo_data.DEMO_CENTER})
                return
            key, domain = vworld_service.load_vworld_config()
            self._send_json({"configured": bool(key), "domain": domain})
            return

        if path == "/api/vworld/search":
            q = (qs.get("q", [""])[0] or "").strip()[:SEARCH_MAX_CHARS]
            if not q:
                self._send_json({"items": []})
                return
            try:
                if self.demo_mode:
                    items = demo_data.search_demo_places(q, size=8)
                else:
                    items = vworld_service.search_vworld_places(q, size=8)
                self._send_json({"items": items})
            except Exception:
                self._send_upstream_error(items=[])
            return

        if path == "/api/vworld/buildings":
            raw_bbox = (qs.get("bbox", [""])[0] or "").strip()
            try:
                parts = [float(x) for x in raw_bbox.split(",")]
                if len(parts) != 4:
                    raise ValueError("bbox는 minLon,minLat,maxLon,maxLat 형식이어야 합니다.")
                min_lon, min_lat, max_lon, max_lat = parts
                if max_lon <= min_lon or max_lat <= min_lat:
                    raise ValueError("유효하지 않은 bbox 범위입니다.")
                if (max_lon - min_lon) > 0.065 or (max_lat - min_lat) > 0.055:
                    self._send_json(
                        {"error": "조회 영역이 너무 넓습니다. 지도를 조금 더 확대(줌 16 이상)해 주세요."},
                        status=400,
                    )
                    return
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=400)
                return

            try:
                if self.demo_mode:
                    result = demo_data.get_demo_viewport(min_lon, min_lat, max_lon, max_lat)
                else:
                    result = vworld_service.get_viewport_dataset(min_lon, min_lat, max_lon, max_lat)
                self._send_json(result)
            except Exception:
                self._send_upstream_error()
            return

        if path.startswith("/api/vworld/wmts/"):
            # /api/vworld/wmts/{layer}/{z}/{y}/{x}
            segs = path.strip("/").split("/")
            if len(segs) == 7:
                _, _, _, layer, z_s, y_s, x_s = segs
                x_clean = x_s.split(".")[0]
                if layer in ALLOWED_WMTS_LAYERS and z_s.isdigit() and y_s.isdigit() and x_clean.isdigit():
                    if self.demo_mode:
                        target = demo_data.tile_redirect_url(layer, z_s, y_s, x_clean)
                        if not target:
                            self.send_error(404, "No demo tile layer")
                            return
                        self._custom_cache = True
                        self.send_response(302)
                        self.send_header("Location", target)
                        self.send_header("Cache-Control", "public, max-age=86400")
                        self.end_headers()
                        return
                    key, _ = vworld_service.load_vworld_config()
                    if not key:
                        self.send_error(503, "VWORLD_API_KEY not configured")
                        return
                    ext = ALLOWED_WMTS_LAYERS[layer]
                    tile_url = f"https://api.vworld.kr/req/wmts/1.0.0/{key}/{layer}/{z_s}/{y_s}/{x_clean}.{ext}"
                    try:
                        req = urllib.request.Request(tile_url, headers={"User-Agent": "FireRiskMapVWorld/1.0"})
                        with urllib.request.urlopen(req, timeout=10) as resp:
                            data = resp.read()
                            ctype = resp.headers.get("Content-Type") or f"image/{ext}"
                        self._custom_cache = True
                        self.send_response(200)
                        self.send_header("Content-Type", ctype)
                        self.send_header("Content-Length", str(len(data)))
                        self.send_header("Cache-Control", "public, max-age=86400")
                        self.end_headers()
                        self.wfile.write(data)
                        return
                    except urllib.error.HTTPError as exc:
                        self.send_error(exc.code, "Tile upstream error")
                        return
                    except Exception:
                        self.send_error(502, "Tile fetch failed")
                        return

        super().do_GET()


    def do_POST(self) -> None:
        # 담당자 결정: POST /api/alerts/decide  {"id": ..., "status": "approved"|"dismissed"|"draft", "text": ...}
        if urllib.parse.urlparse(self.path).path != "/api/alerts/decide":
            self.send_error(404)
            return
        token = env_config.env_value(ADMIN_TOKEN_NAME)
        rejected = decide_rejection(self.headers, self.client_address[0], token)
        if rejected:
            status, reason = rejected
            self._send_json({"error": reason, "need_token": status == 401}, status=status)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 <= length <= 20000:
                raise ValueError("요청 본문이 너무 큽니다.")
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            if not isinstance(body, dict):
                raise ValueError("요청 본문은 JSON 객체여야 합니다.")
            text = body.get("text")
            self._send_json(alert_service.decide(str(body.get("id", "")), str(body.get("status", "")), text if isinstance(text, str) else None))
        except ValueError as exc:  # json.JSONDecodeError, UnicodeDecodeError도 ValueError
            self._send_json({"error": str(exc)}, status=400)


def main() -> None:
    parser = argparse.ArgumentParser(description="조치원읍 및 전국 브이월드 화재 위험도 지도 웹 서버")
    parser.add_argument("--host", default="127.0.0.1", help="바인딩 호스트 (기본: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="포트 번호 (기본: 8000)")
    parser.add_argument(
        "--demo",
        action="store_true",
        help="브이월드 키 없이 저장된 조치원읍 건물 데이터와 공개 배경지도로 실행",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    key, _ = vworld_service.load_vworld_config()
    vworld_state = "활성화됨 (.env 키 감지)" if key else "미설정"
    if args.demo:
        JochiwonRequestHandler.demo_mode = True
        vworld_state = "데모 모드 (키 없이 저장된 조치원읍 데이터 사용)"
    elif not key:
        print("⚠️ VWORLD_API_KEY가 없어 건물을 불러올 수 없습니다. 키 없이 보려면: python server.py --demo")

    if not _is_loopback_host(args.host):
        print("⚠️ 다른 컴퓨터에서도 접속할 수 있는 주소입니다. 같은 네트워크의 누구나 화면과 API(브이월드 키 사용량 포함)를 쓸 수 있어요."
              f" 알림 승인은 .env의 {ADMIN_TOKEN_NAME}이 있어야 다른 컴퓨터에서 됩니다. 도메인으로 접속하려면 .env에 ALLOWED_HOSTS를 적으세요.")
    handler = partial(JochiwonRequestHandler, directory=str(ROOT_DIR))
    server = ThreadingHTTPServer((args.host, args.port), handler)
    print(f"🛡️ 재난관리구 서버 실행 중: http://{args.host}:{args.port} (브이월드 API: {vworld_state})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n서버를 종료합니다.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
