"""서버 API 시험: server.py를 가짜 예보로 띄워 실제 HTTP로 부른다 (인터넷 없이).

실행: python -m unittest tests/test_server.py   (저장소 맨 위 폴더에서)
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fakes import start_server  # noqa: E402

import server  # noqa: E402  (fakes가 저장소 맨 위 폴더를 sys.path에 넣는다)
from scripts import alert_service, env_config  # noqa: E402
from scripts import forecast_hazards as fh  # noqa: E402


class ServerApiTest(unittest.TestCase):
    def setUp(self):
        self.base = start_server(self)

    def get(self, path: str, **params) -> tuple[int, dict]:
        url = self.base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        try:
            with urllib.request.urlopen(url, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_places(self):
        status, data = self.get("/api/local/places")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["places"]), 25)
        self.assertEqual(data["default"], "강남구")

    def test_home_for_gangnam(self):
        status, data = self.get("/api/local/home", gu="강남구")
        self.assertEqual(status, 200)
        self.assertEqual(data["top"], "cold")
        self.assertEqual([e["key"] for e in data["watch"]], ["cold", "air"])

    def test_map_and_bad_names(self):
        status, data = self.get("/api/local/map", hazard="air", gu="강남")
        self.assertEqual(status, 200)
        self.assertEqual((data["gu"], len(data["places"])), ("강남구", 25))
        self.assertEqual(self.get("/api/local/home", gu="해운대구")[0], 400)
        self.assertEqual(self.get("/api/local/map", hazard="tsunami", gu="강남구")[0], 400)

    def test_nationwide_tabs_and_alerts(self):
        status, data = self.get("/api/hazards")
        self.assertEqual(status, 200)
        keys = [h["key"] for h in data["hazards"]]
        self.assertEqual(keys[0], "heat")
        for key in keys:
            if key == "heat":
                continue
            status, ov = self.get("/api/hazard/overview", hazard=key)
            self.assertEqual((status, len(ov["regions"])), (200, 17), key)
        status, data = self.get("/api/alerts", hazard="cold")
        self.assertEqual(status, 200)
        self.assertEqual(data["alerts"], [])  # 시도 예보는 모두 -2도 → 초안 없음
        self.assertEqual(self.get("/api/hazard/overview", hazard="nope")[0], 400)

    def test_static_pages(self):
        for path in ("/", "/static/local.js", "/data/seoul_gu.geojson"):
            with urllib.request.urlopen(self.base + path, timeout=10) as resp:
                self.assertEqual(resp.status, 200, path)

    def test_upstream_failure_is_logged_not_shown(self):
        # 예보 서버 오류 내용(주소·키가 섞일 수 있음)은 서버 기록에만, 화면에는 정해진 문구만
        fh._cache.clear()
        with mock.patch.object(fh, "_request", side_effect=OSError("https://example.invalid/?key=SECRET")), \
                self.assertLogs(level="WARNING") as logs:  # 재난별 경고(local_service)와 서버 오류 기록
            status, data = self.get("/api/local/home", gu="강남구")
            status2, data2 = self.get("/api/hazard/overview", hazard="cold")
        self.assertEqual((status, data["error"]), (502, server.UPSTREAM_ERROR))
        self.assertEqual((status2, data2["alerts"]), (502, []))
        self.assertNotIn("SECRET", json.dumps([data, data2]))
        self.assertTrue(any(r.name == "server" and r.levelname == "ERROR" for r in logs.records))
        self.assertIn("SECRET", "\n".join(logs.output))

    def test_no_cors_headers(self):
        # 다른 사이트가 이 서버의 응답을 읽지 못하게 CORS를 열지 않는다
        with urllib.request.urlopen(self.base + "/api/hazards", timeout=10) as resp:
            self.assertIsNone(resp.headers.get("Access-Control-Allow-Origin"))


class AlertDecideTest(unittest.TestCase):
    """알림 승인 POST /api/alerts/decide: 같은 컴퓨터·같은 주소에서만, 토큰을 정했으면 토큰도 맞아야 한다."""

    ALERT_ID = "cold:서울특별시:2026-12-10:주의"

    def setUp(self):
        self.base = start_server(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state_path = Path(tmp.name) / "alerts_state.json"
        for patcher in (
            mock.patch.object(alert_service, "STATE_PATH", self.state_path),
            mock.patch.object(env_config, "ENV_PATH", Path(tmp.name) / ".env"),  # 실제 .env는 읽지 않는다
            mock.patch.dict(os.environ, {server.ADMIN_TOKEN_NAME: ""}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def post(self, payload, content_type="application/json", **headers) -> tuple[int, dict]:
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self.base + "/api/alerts/decide", data=data, method="POST")
        req.add_header("Content-Type", content_type)
        for name, value in headers.items():
            req.add_header(name.replace("_", "-"), value)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def saved(self) -> dict:
        return json.loads(self.state_path.read_text(encoding="utf-8")) if self.state_path.exists() else {}

    def test_saves_from_this_computer(self):
        status, data = self.post({"id": self.ALERT_ID, "status": "approved", "text": "고친 문구"})
        self.assertEqual((status, data["status"]), (200, "approved"))
        self.assertEqual(self.saved()[self.ALERT_ID]["text"], "고친 문구")

    def test_same_origin_is_allowed_other_sites_are_not(self):
        self.assertEqual(self.post({"id": self.ALERT_ID, "status": "approved"}, Origin=self.base)[0], 200)
        status, data = self.post({"id": self.ALERT_ID, "status": "dismissed"}, Origin="http://evil.example")
        self.assertEqual(status, 403)
        self.assertEqual(self.saved()[self.ALERT_ID]["status"], "approved")  # 바뀌지 않았다

    def test_rejects_form_posts(self):
        # 다른 사이트의 <form>이나 text/plain 요청은 사전 확인 없이 오므로 JSON만 받는다
        status, _ = self.post({"id": self.ALERT_ID, "status": "approved"}, content_type="text/plain")
        self.assertEqual(status, 415)
        self.assertEqual(self.saved(), {})

    def test_admin_token_when_configured(self):
        os.environ[server.ADMIN_TOKEN_NAME] = "s3cret"
        status, data = self.post({"id": self.ALERT_ID, "status": "approved"})
        self.assertEqual((status, data["need_token"]), (401, True))
        self.assertEqual(self.post({"id": self.ALERT_ID, "status": "approved"}, X_Admin_Token="wrong")[0], 401)
        self.assertEqual(self.post({"id": self.ALERT_ID, "status": "approved"}, X_Admin_Token="s3cret")[0], 200)

    def test_bad_bodies(self):
        self.assertEqual(self.post({"id": "cold:../../x", "status": "approved"})[0], 400)
        self.assertEqual(self.post({"id": self.ALERT_ID, "status": "sent"})[0], 400)
        self.assertEqual(self.post([1, 2])[0], 400)
        self.assertEqual(self.post(b"{not json")[0], 400)
        self.assertEqual(self.saved(), {})


class DecideRejectionTest(unittest.TestCase):
    """다른 컴퓨터에서 온 요청은 실제 소켓으로 만들기 어려워 규칙 함수를 직접 본다."""

    JSON = {"Content-Type": "application/json", "Host": "10.0.0.2:8000"}

    def test_other_computers_need_a_token(self):
        self.assertEqual(server.decide_rejection(self.JSON, "192.168.0.5", "")[0], 403)
        self.assertIsNone(server.decide_rejection({**self.JSON, "X-Admin-Token": "t"}, "192.168.0.5", "t"))

    def test_loopback_forms(self):
        for ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
            self.assertIsNone(server.decide_rejection(self.JSON, ip, ""), ip)

    def test_origin_must_match_host(self):
        self.assertIsNone(server.decide_rejection({**self.JSON, "Origin": "http://10.0.0.2:8000"}, "127.0.0.1", ""))
        self.assertEqual(server.decide_rejection({**self.JSON, "Origin": "null"}, "127.0.0.1", "")[0], 403)
        self.assertEqual(server.decide_rejection({"Content-Type": "application/json; charset=utf-8", "Origin": "http://a.b"}, "127.0.0.1", "")[0], 403)


if __name__ == "__main__":
    unittest.main()
