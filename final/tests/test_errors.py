"""일부러 고장을 내서 서버가 어떻게 답하는지 확인한다. 인터넷과 API 키 없이 돈다.

사용법: final 폴더에서 python tests/test_errors.py
"""

from __future__ import annotations

import contextlib
import gzip
import http.client
import io
import json
import os
import re
import socket
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from functools import partial
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import server  # noqa: E402
from scripts import bldg_hub_service, building_tiles, similar_fire_lsh, vworld_service  # noqa: E402

KEY = "TEST-KEY-1234-ABCD"
FAR = "/api/buildings/tile?x=12700&y=4694"  # 저장해 두지 않은 동네(서울)
HOME = "/api/buildings/tile?x=12729&y=4575"  # 저장해 둔 조치원역 근처
BUILDING = {"name": "시험 건물", "usage": "단독주택", "floors": 2}


class Reply(io.BytesIO):
    status = 200
    headers: dict[str, str] = {}


def json_reply(value: object) -> Reply:
    return Reply(json.dumps(value).encode("utf-8"))


def http_error(url: str, code: int, body: str) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url, code, "error", {}, io.BytesIO(body.encode("utf-8")))


def vworld_ok(url: str) -> Reply:
    """건물 한 채가 있는 동네처럼 답하는 가짜 브이월드."""
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
    if q.get("request") != "GetFeature":
        return json_reply({"response": {"status": "NOT_FOUND"}})
    x, y = 127.005, 37.556
    ring = [[x, y], [x + 0.0002, y], [x + 0.0002, y + 0.0002], [x, y + 0.0002], [x, y]]
    feat = {"geometry": {"type": "Polygon", "coordinates": [ring]}, "properties": {"buld_nm": "시험 건물"}}
    broken = {"geometry": {"type": "Polygon", "coordinates": [[[None, 1], [2, "x"], [3, 3], [None, 1]]]}, "properties": {}}
    return json_reply({"response": {"status": "OK", "result": {"featureCollection": {"features": [feat, broken]}}}})


class ServerCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.calls: list[str] = []
        self.internet = vworld_ok  # 시험마다 바꿔 끼우는 가짜 인터넷
        env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
        for patch in (
            mock.patch.object(urllib.request, "urlopen", self._urlopen),
            mock.patch.object(vworld_service, "find_external_env_path", lambda: None),
            mock.patch.object(building_tiles, "CACHE_DIR", Path(self.temp.name)),
            mock.patch.object(vworld_service.time, "sleep", lambda _: None),
            mock.patch.dict(os.environ, env, clear=True),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        for cache in (building_tiles._DONE, building_tiles._JOBS, building_tiles._FAILED_AT, vworld_service._STATION_CACHE, vworld_service._WEATHER_CACHE):
            cache.clear()
        self.window = io.StringIO()  # 서버 창에 찍히는 글
        for redirect in (contextlib.redirect_stdout(self.window), contextlib.redirect_stderr(self.window)):
            redirect.__enter__()
            self.addCleanup(redirect.__exit__, None, None, None)
        kind = getattr(server, "MapServer", server.ThreadingHTTPServer)
        self.httpd = kind(("127.0.0.1", 0), partial(server.JochiwonRequestHandler, directory=str(ROOT)))
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def _urlopen(self, req: object, *args: object, **kwargs: object) -> Reply:
        url = getattr(req, "full_url", req)
        self.calls.append(str(url))
        return self.internet(str(url))

    def ask(self, path: str, body: object = None, raw: bytes | None = None, **headers: str) -> tuple[int, dict[str, str], str]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        data = raw if raw is not None else None if body is None else json.dumps(body).encode("utf-8")
        head = {"Content-Type": "application/json"} if data is not None else {}
        conn.request("GET" if data is None else "POST", path, body=data, headers={**head, **{k.replace("_", "-"): v for k, v in headers.items()}})
        resp = conn.getresponse()
        out = resp.status, dict(resp.getheaders()), resp.read().decode("utf-8", errors="replace")
        conn.close()
        return out

    def use_key(self, name: str = "VWORLD_API_KEY", value: str = KEY) -> None:
        os.environ[name] = value


class Security(ServerCase):
    def test_key_never_leaves_server(self) -> None:
        """브이월드 연결이 실패해도 오류 문구나 서버 창에 키가 나오지 않는다."""
        self.use_key()

        def fail(url: str) -> Reply:
            raise http.client.InvalidURL(f"URL can't contain control characters. {url!r} key={KEY}")

        self.internet = fail
        for path in (FAR, "/api/vworld/search?q=" + urllib.parse.quote("없는곳"), "/api/weather?lat=36.6&lon=127.3"):
            status, _, text = self.ask(path)
            self.assertGreaterEqual(status, 500, path)
            self.assertNotIn(KEY, text, path)
        self.assertTrue(self.calls)
        self.assertNotIn(KEY, self.window.getvalue())

    def test_solar_key_never_leaves_server(self) -> None:
        """Solar가 틀린 키를 그대로 되돌려 말해도 화면에는 우리가 정한 안내만 나온다."""
        self.use_key("UPSTAGE_API_KEY")
        self.internet = lambda url: (_ for _ in ()).throw(http_error(url, 401, f"Incorrect API key provided: {KEY}"))
        status, _, text = self.ask("/api/ai/checklist", {"building": BUILDING})
        self.assertEqual(status, 502)
        self.assertNotIn(KEY, text + self.window.getvalue())
        self.assertIn("UPSTAGE_API_KEY", text)

    def test_other_site_cannot_spend_quota(self) -> None:
        """다른 웹사이트가 우리 API를 몰래 부르면 거절하고, 바깥으로 요청을 보내지 않는다."""
        self.use_key()
        for site in ("cross-site", "same-site"):
            self.assertEqual(self.ask(FAR, Sec_Fetch_Site=site)[0], 403)
        self.assertEqual(self.ask(HOME, Host="evil.example")[0], 403)
        for origin in ("https://evil.example", "null", f"http://localhost:{self.port + 1}"):
            self.assertEqual(self.ask(FAR, Origin=origin)[0], 403)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.ask(HOME, Sec_Fetch_Site="same-origin", Origin=f"http://127.0.0.1:{self.port}")[0], 200)

    def test_private_files_are_hidden(self) -> None:
        """설정, 코드, 원본 자료는 주소를 알아도 받을 수 없다."""
        for path in ("/.env", "/server.py", "/static/../.env", "/%2e%2e/.env", "/data/map_home/12729_4575.json.gz", "/static/", "/tests/test_errors.py"):
            self.assertEqual(self.ask(path)[0], 404, path)

    def test_page_runs_only_our_files(self) -> None:
        """화면은 우리 서버의 코드만 실행하고, 다른 사이트에 끼워 넣을 수 없다."""
        for path in ("/", "/report_lsh.html"):
            status, head, text = self.ask(path)
            self.assertEqual(status, 200)
            policy = head.get("Content-Security-Policy", "")
            self.assertIn("script-src 'self'", policy)
            self.assertIn("frame-ancestors 'none'", policy)
            self.assertNotRegex(text, r"<script(?![^>]*\ssrc=)|\son\w+=\"|(?:src|href)=\"https?:")
            for name in re.findall(r"(?:src|href)=\"(static/[^\"]+)\"", text):
                self.assertEqual(self.ask(f"/{name}")[0], 200, name)

    def test_example_key_is_not_a_key(self) -> None:
        """.env.example을 복사만 했으면 Solar를 부르지 않고, 어느 건물의 답인지 적힌 예시를 준다."""
        self.use_key("UPSTAGE_API_KEY", "your_upstage_api_key_here")
        status, _, text = self.ask("/api/ai/checklist", {"building": BUILDING})
        self.assertEqual(status, 200)
        self.assertIn("조치원역 1동", json.loads(text)["example_of"])
        self.assertEqual(self.calls, [])


class Failures(ServerCase):
    def test_wrong_body(self) -> None:
        """모양이 틀린 요청은 서버가 고장 난 것처럼 답하지 않고 400으로 알려 준다."""
        self.use_key("UPSTAGE_API_KEY")
        self.internet = lambda url: json_reply({"choices": [{"message": {"content": '{"summary": "시험"}'}}]})
        for path in ("/api/ai/checklist", "/api/fires/similar"):
            for raw in (b"[1, 2]", b'"abc"', b"null", b"{", b"\xff\xfe", b"[" * 90_000):
                self.assertEqual(self.ask(path, raw=raw)[0], 400, (path, raw[:10]))
        for body in ({"building": "집"}, {"matched_rules": [1]}, {"matched_rules": {"a": 1}}, {"similar_cases": [{"jaccard": "x"}]}, {"building": {"name": "가" * 50_000}}):
            self.assertEqual(self.ask("/api/ai/checklist", body)[0], 400, str(body)[:60])
        for body in ({"top_k": "abc"}, {"static_basket": "집"}, {"static_basket": [["집"]]}, {"env_items": ["a"] * 1000}):
            self.assertEqual(self.ask("/api/fires/similar", body)[0], 400, str(body)[:60])
        self.assertEqual(self.calls, [])

    def test_env_saved_by_notepad(self) -> None:
        """메모장이 저장한 .env(UTF-8 BOM, CP949)도 읽는다."""
        path = Path(self.temp.name) / "env.txt"
        for encoding in ("utf-8-sig", "cp949"):
            path.write_bytes(f"VWORLD_API_KEY={KEY}\r\n# 브이월드 키\r\n".encode(encoding))
            with mock.patch.object(vworld_service, "find_external_env_path", lambda: path):
                self.assertEqual(vworld_service.load_vworld_config()[0], KEY, encoding)

    def test_broken_saved_tile(self) -> None:
        """저장 파일이 깨졌거나 내용이 빠졌으면 그 파일을 버리고 함께 배포한 지도를 쓴다."""
        good = gzip.compress(json.dumps({"features": []}).encode())
        path = building_tiles._tile_file((12729, 4575))
        for data in (b"", b"garbage", good[:-9], good[:12] + b"\xff\xff\xff" + good[15:], good, gzip.compress(b"[]")):
            building_tiles._DONE.clear()
            path.write_bytes(data)
            status, _, text = self.ask(HOME)
            self.assertEqual(status, 200)
            self.assertGreater(len(json.loads(text)["features"]), 100)

    def test_broken_building_and_shop_search(self) -> None:
        """좌표가 깨진 건물이나 가게 검색 오류가 있어도 나머지 건물은 보여 준다."""
        self.use_key()

        def mixed(url: str) -> Reply:
            return vworld_ok(url) if "GetFeature" in url else json_reply({"response": {"status": "OK", "result": ["?"], "page": None}})

        self.internet = mixed
        status, _, text = self.ask(FAR + "&full=1")
        self.assertEqual(status, 200, text[:200])
        self.assertEqual([f["properties"]["name"] for f in json.loads(text)["features"]], ["시험 건물"])

    def test_missing_shops_are_retried_later(self) -> None:
        """가게 정보를 못 받은 칸은 지도를 움직일 때마다 다시 받지 않고, 시간이 지난 뒤에 다시 받는다."""
        self.use_key()

        def no_shops(url: str) -> Reply:
            if "GetFeature" in url:
                return vworld_ok(url)
            raise TimeoutError("timed out")

        self.internet = no_shops
        self.assertEqual(self.ask(FAR + "&full=1")[0], 200)
        first = len(self.calls)
        self.assertFalse(json.loads(self.ask(FAR)[2])["stale"])
        self.ask(FAR + "&full=1")
        self.assertEqual(len(self.calls), first)
        building_tiles._FAILED_AT[(12700, 4694)] -= building_tiles.RETRY_AFTER_SEC
        self.assertTrue(json.loads(self.ask(FAR)[2])["stale"])
        self.ask(FAR + "&full=1")
        self.assertGreater(len(self.calls), first)

    def test_wrong_vworld_key_is_told(self) -> None:
        """키가 틀렸을 때 '검색 결과가 없습니다'로 보이지 않고 이유를 알려 준다."""
        self.use_key()
        self.internet = lambda url: json_reply({"response": {"status": "ERROR", "error": {"text": "등록되지 않은 인증키입니다."}}})
        status, _, text = self.ask("/api/vworld/search?q=" + urllib.parse.quote("서울시청"))
        self.assertEqual(status, 502)
        self.assertIn("인증키", text)

    def test_search_falls_back_to_saved_map(self) -> None:
        """브이월드가 멈춰도 저장해 둔 조치원읍 주소는 찾아 준다."""
        self.use_key()
        self.internet = lambda url: (_ for _ in ()).throw(TimeoutError("timed out"))
        status, _, text = self.ask("/api/vworld/search?q=" + urllib.parse.quote("조치원역"))
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(text)["items"])

    def test_empty_weather_is_not_invented(self) -> None:
        """날씨 값이 비어 오면 15도, 습도 50% 같은 값을 지어내지 않고 실패로 알린다."""
        for current in (None, {}, {"temperature_2m": None, "relative_humidity_2m": 40, "wind_speed_10m": 1}):
            self.internet = lambda url, c=current: json_reply({"current": c})
            status, _, text = self.ask("/api/weather?lat=36.6&lon=127.3")
            self.assertEqual(status, 502)
            self.assertIn("날씨", json.loads(text)["error"])

    def test_bad_solar_answers(self) -> None:
        """Solar의 답이 비었거나 모양이 달라도 알아볼 수 있는 말로 알려 준다."""
        self.use_key("UPSTAGE_API_KEY")
        for answer in ({}, {"choices": []}, {"choices": [{"message": {"content": "죄송합니다"}}]}, {"choices": [{"message": {"content": '{"items": {"a": 1}}'}}]}):
            self.internet = lambda url, a=answer: json_reply(a)
            status, _, text = self.ask("/api/ai/checklist", {"building": BUILDING})
            self.assertEqual(status, 502)
            self.assertRegex(json.loads(text)["error"], "^Solar의 답변")

    def test_unexpected_error_is_logged(self) -> None:
        """예상 못 한 오류는 화면에는 짧게, 서버 창에는 어디서 났는지 자세히 남긴다."""
        with mock.patch.object(similar_fire_lsh, "get_lsh_index", side_effect=ZeroDivisionError("secret detail")):
            status, _, text = self.ask("/api/fires/similar", {})
        self.assertEqual(status, 500)
        self.assertNotIn("secret detail", text)
        self.assertIn("ZeroDivisionError", self.window.getvalue())

    def test_silent_client_is_dropped(self) -> None:
        """연결만 하고 아무 말이 없는 상대를 계속 붙들고 있지 않는다."""
        with mock.patch.object(server.JochiwonRequestHandler, "timeout", 0.3) if server.JochiwonRequestHandler.timeout else contextlib.nullcontext():
            with socket.create_connection(("127.0.0.1", self.port), timeout=3) as conn:
                conn.sendall(b"POST /api/fires/similar HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\nContent-Length: 10\r\n\r\n{")
                self.assertEqual(conn.recv(100), b"")

    def test_bad_addresses(self) -> None:
        """이상한 주소를 보내도 서버가 멈추지 않는다."""
        for path in (FAR.replace("12700", "abc"), "/api/buildings/tile", "/api/buildings/tile?x=1&y=1", "/api/weather?lat=nan&lon=0", "/api/weather"):
            self.assertEqual(self.ask(path)[0], 400, path)
        self.assertEqual(self.ask("x://[/")[0], 400)
        self.assertEqual(self.ask("/api/nothing")[0], 404)

    def test_building_register_broken_cache(self) -> None:
        """건축물대장 저장 파일이 깨져 있어도 지도가 멈추지 않는다."""
        folder = Path(self.temp.name)
        with gzip.open(folder / "36110_25021.json.gz", "wt", encoding="utf-8") as f:
            json.dump([{"없는": "값"}], f, ensure_ascii=False)
        with mock.patch.object(bldg_hub_service, "_get_cache_dir", lambda: folder):
            self.assertIsNone(bldg_hub_service.get_dong_index("36110", "25021", ""))


def square(size: float = 0.0002) -> dict[str, object]:
    x, y = 127.29, 36.6
    return {"type": "Polygon", "coordinates": [[[x, y], [x + size, y], [x + size, y + size], [x, y + size], [x, y]]]}


class Data(unittest.TestCase):
    """건물과 화재 자료를 다루는 규칙."""

    def build(self, road: dict[str, str], info: list[dict[str, object]], hub: dict[str, object] | None = None) -> list[dict[str, object]]:
        station = {"name": "시험센터", "lat": 36.6, "lon": 127.3, "address": ""}
        with mock.patch.object(bldg_hub_service, "match_building_hub_record", lambda **_: hub):
            features, _ = vworld_service.fuse_and_score_vworld_features([{"geometry": square(), "properties": road}], info, [station])
        return [f["properties"] for f in features]

    def test_same_building_is_drawn_once(self) -> None:
        """건물이 옆 건물의 대장과 이어져도, 자기 도형이 한 번 더 들어가지 않는다."""
        near = {"geometry": square(0.0003), "properties": {"useapr_day": "20000101", "strct_cd": "21", "usability": "01000"}}
        twin = {"geometry": square(), "properties": {"bld_nm": "1동"}}
        self.assertEqual(len(self.build({"buld_nm": "시험 건물"}, [near, twin])), 1)

    def test_register_fills_missing_floors(self) -> None:
        """브이월드의 층수가 "0"이면 건축물대장의 층수를 쓰고, 추정이라고 적지 않으며, 연면적도 그 층수로 다시 센다."""
        b = self.build({"buld_nm": "시험 건물", "gro_flo_co": "0"}, [], {"grnd_flr": 5})[0]
        self.assertEqual((b["floors"], b["has_real_floors"]), (5, True))
        self.assertAlmostEqual(b["total_area_m2"], b["footprint_area_m2"] * 5, delta=0.5)

    def test_old_district_codes(self) -> None:
        """옛 연기군, 옛 청원군 건물은 지금 쓰는 법정동 코드로 건축물대장을 찾는다."""
        for old, now in (("4473025021", ("36110", "25021")), ("4473032021", ("36110", "36021")), ("4371040030", ("43113", "25030")), ("1111010100", ("11110", "10100"))):
            self.assertEqual(bldg_hub_service.dong_of(old + "100010001000000"), now)

    def test_saved_map(self) -> None:
        """함께 배포한 조치원읍 지도에는 같은 건물이 두 번 없고, 영어 대소문자나 쓰임으로도 찾을 수 있다."""
        ids = [f["properties"]["id"] for t in building_tiles.home_tiles() for f in building_tiles._load(t)["features"]]
        self.assertGreater(len(ids), 12_000)
        self.assertEqual(len(ids), len(set(ids)))
        for words in ("apt", "신흥리 창고"):
            self.assertTrue(building_tiles.search_saved(words), words)


if __name__ == "__main__":
    unittest.main(verbosity=2)
