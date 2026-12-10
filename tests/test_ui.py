"""화면 시험 (Playwright): 가짜 예보로 서버를 띄우고 브라우저로 구 홈 → 재난 지도 흐름을 눌러 본다.

실행 (저장소 맨 위 폴더에서):
    pip install -r requirements-dev.txt
    python -m playwright install chromium
    RUN_UI_TESTS=1 python -m unittest tests.test_ui -v        (Windows PowerShell: $env:RUN_UI_TESTS=1)

RUN_UI_TESTS가 없으면 건너뛴다 (단위 시험만 돌릴 때 브라우저가 필요 없게).
PLAYWRIGHT_CHROMIUM: 이미 설치된 크롬 실행 파일을 쓸 때 경로. LEAFLET_DIST: 인터넷 없이 Leaflet을 로컬 폴더에서 줄 때.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fakes import start_server  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # requirements-dev.txt 를 설치하지 않았으면
    sync_playwright = None

# 배경지도 타일은 받지 않는다 (데모 서버의 /api/vworld/wmts/는 외부 타일로 넘겨주는 주소라 여기서 막는다)
TILES = r"(/api/vworld/wmts/|basemaps\.cartocdn|arcgisonline|tile\.openstreetmap|api\.vworld\.kr)"


@unittest.skipUnless(sync_playwright and os.environ.get("RUN_UI_TESTS"), "RUN_UI_TESTS=1 과 playwright가 있을 때만")
class LocalHomeUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        exe = os.environ.get("PLAYWRIGHT_CHROMIUM")
        cls.browser = cls.pw.chromium.launch(**({"executable_path": exe} if exe else {}))

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def open(self, viewport: dict):
        base = start_server(self)
        page = self.browser.new_page(viewport=viewport)
        self.addCleanup(page.close)
        self.errors: list[str] = []
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.route("**/*", lambda route: route.abort() if _is_tile(route.request.url) else route.fallback())
        page.route("**/api/weather*", lambda route: route.fulfill(json={"error": "시험에서는 실시간 날씨를 부르지 않음"}, status=502))
        dist = os.environ.get("LEAFLET_DIST")
        if dist:
            page.route("https://unpkg.com/**", lambda route: route.fulfill(path=os.path.join(dist, route.request.url.split("/dist/")[1])))
        page.goto(base + "/")
        page.wait_for_selector(".home-card")
        return page

    def test_home_then_hazard_map_then_back(self):
        page = self.open({"width": 1400, "height": 900})
        hero = page.inner_text("#home-hero")
        self.assertIn("강남구", hero)
        self.assertIn("한파", hero)
        self.assertGreaterEqual(page.locator(".home-card").count(), 3)  # 한파·대설, 미세먼지, 화재
        self.assertIn("철 아님", page.inner_text("#home-calm"))  # 12월 폭염
        self.assertIn("Open-Meteo", page.inner_text("#home-foot"))  # 출처 표시

        page.click('.home-card[href="#map/air"]')
        page.wait_for_selector(".gp-title")
        self.assertEqual(page.evaluate("location.hash"), "#map/air")
        self.assertTrue(page.is_visible("#gu-panel"))
        self.assertFalse(page.is_visible("#home"))
        self.assertIn("강남구 미세먼지", page.inner_text(".gp-title"))
        self.assertIn("13시", page.inner_text(".gp-rows"))  # 가장 나쁜 때
        self.assertEqual(page.locator(".gu-label").count(), 25)

        page.click("#gu-back")
        page.wait_for_selector("#home", state="visible")
        page.select_option("#gu-select", "노원구")
        page.wait_for_function("document.querySelector('#home-hero').innerText.includes('오늘 노원구')")
        self.assertIn("큰 재난 위험이 없어요", page.inner_text("#home-hero"))
        self.assertEqual(page.evaluate("localStorage.getItem('jaenan.gu')"), "노원구")
        self.assertEqual(self.errors, [])

    def test_mobile_map_uses_bottom_sheet(self):
        page = self.open({"width": 390, "height": 844})
        page.click('.home-card[href="#map/cold"]')
        page.wait_for_selector(".gp-title")
        box = page.locator("#gu-panel").bounding_box()
        self.assertGreater(box["y"], 844 / 2 - 10)  # 아래 절반에 붙는 시트
        self.assertAlmostEqual(box["width"], 390, delta=2)
        self.assertEqual(self.errors, [])

    def test_outside_names_are_not_run_as_html(self):
        # 브이월드 검색 결과의 이름·주소에 HTML이 섞여 와도 글자로만 보여야 한다 (static/app.js esc)
        page = self.open({"width": 1300, "height": 850})
        evil = '<img src=x onerror="window.__xss=1">'
        page.route("**/api/vworld/search*", lambda route: route.fulfill(json={"items": [{"title": evil, "address": evil, "lat": 36.6, "lon": 127.3}]}))
        page.click(".home-card.fire")
        page.fill("#search-input", "원리")
        page.press("#search-input", "Enter")
        page.wait_for_selector("#search-results .sr-item strong")
        self.assertIn(evil, page.inner_text("#search-results"))
        self.assertEqual(page.locator("#search-results img").count(), 0)
        self.assertFalse(page.evaluate("window.__xss === 1"))


def _is_tile(url: str) -> bool:
    import re

    return re.search(TILES, url) is not None


if __name__ == "__main__":
    unittest.main()
