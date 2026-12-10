"""서버 API 시험: server.py를 가짜 예보로 띄워 실제 HTTP로 부른다 (인터넷 없이).

실행: python -m unittest tests/test_server.py   (저장소 맨 위 폴더에서)
"""

from __future__ import annotations

import json
import sys
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fakes import start_server  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
