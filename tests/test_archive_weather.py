"""과거 날씨 받기 시험 (scripts/archive_weather.py, fetch_heat_weather.py, fetch_fire_weather.py). 인터넷 없이 가짜 응답으로.

실행: python -m unittest tests/test_archive_weather.py   (저장소 맨 위 폴더에서)
"""

from __future__ import annotations

import io
import json
import sys
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import archive_weather, fetch_fire_weather, fetch_heat_weather  # noqa: E402
from scripts.korea_regions import SIDO_POINTS  # noqa: E402

DAYS = ["2024-04-30", "2024-05-01", "2024-09-30", "2024-10-01"]


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def fake_urlopen(req, timeout=30):
    query = urllib.parse.parse_qs(urllib.parse.urlparse(req.full_url).query)
    daily = {"time": DAYS}
    for var in query["daily"][0].split(","):
        daily[var] = [30.04, None, 31.26, 12.0]  # 두 번째 날은 값이 없다
    return FakeResponse(json.dumps({"daily": daily}).encode("utf-8"))


class ArchiveWeatherTest(unittest.TestCase):
    def setUp(self):
        self.urlopen = mock.patch("urllib.request.urlopen", side_effect=fake_urlopen).start()
        mock.patch("time.sleep").start()
        mock.patch("builtins.print").start()  # 진행 표시 숨김
        self.addCleanup(mock.patch.stopall)

    def last_url(self) -> str:
        return self.urlopen.call_args[0][0].full_url

    def test_one_request_per_sido_and_missing_values_dropped(self):
        got = archive_weather.fetch_sido_daily("2024-04-30", "2024-10-01", ["temperature_2m_max"])
        self.assertEqual(list(got), list(SIDO_POINTS))
        self.assertEqual(self.urlopen.call_count, len(SIDO_POINTS))
        self.assertEqual(got["서울특별시"]["temperature_2m_max"], {"2024-04-30": 30.0, "2024-09-30": 31.3, "2024-10-01": 12.0})

    def test_heat_keeps_may_to_september(self):
        by_sido = archive_weather.fetch_sido_daily("2024-04-30", "2024-10-01", list(fetch_heat_weather.VARIABLES.values()))
        data = fetch_heat_weather.build(by_sido, "2024-04-30", "2024-10-01")
        self.assertEqual(data["feels"]["부산광역시"], {"2024-09-30": 31.3})
        self.assertEqual(set(data), {"source", "period", "months", "points", "note", "tmax", "feels"})

    def test_fire_asks_wind_in_metres_per_second(self):
        by_sido = archive_weather.fetch_sido_daily("2024-04-30", "2024-10-01", fetch_fire_weather.VARIABLES, wind_speed_unit="ms")
        data = fetch_fire_weather.build(by_sido, "2024-04-30", "2024-10-01")
        self.assertEqual(len(data["daily"]["wind_speed_10m_max"]), len(SIDO_POINTS))
        self.assertIn("wind_speed_unit=ms", self.last_url())

    def test_retries_then_stops_with_a_message(self):
        self.urlopen.side_effect = OSError("down")
        with self.assertRaises(SystemExit) as stop:
            archive_weather.fetch_sido_daily("2024-05-01", "2024-05-02", ["temperature_2m_max"])
        self.assertIn("받지 못했습니다", str(stop.exception))
        self.assertEqual(self.urlopen.call_count, archive_weather.RETRIES)


if __name__ == "__main__":
    unittest.main()
