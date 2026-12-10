"""예보 캐시 시험: 예보 서버가 안 될 때 지난 예보를 밝히고 쓰는지, 시각이 한국 시간인지 (인터넷 없이).

실행: python -m unittest tests/test_forecast_cache.py   (저장소 맨 위 폴더에서)
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fakes import fake_request  # noqa: E402

from scripts import forecast_hazards as fh  # noqa: E402
from scripts import kst  # noqa: E402

KEY = "weather:sido"


class StaleForecastTest(unittest.TestCase):
    def setUp(self):
        fh._cache.clear()
        self.addCleanup(fh._cache.clear)
        self.request = mock.patch.object(fh, "_request", side_effect=fake_request).start()
        self.addCleanup(mock.patch.stopall)
        self.fresh = fh.fetch_forecast("weather")

    def age(self, seconds: float) -> None:
        """캐시에 든 예보를 seconds만큼 오래된 것으로 만든다."""
        fh._cache[KEY]["at"] -= seconds

    def fail_requests(self) -> None:
        self.request.side_effect = OSError("forecast server down")

    def test_fresh_forecast_has_korea_time(self):
        info = fh.forecast_info("sido", "weather")
        self.assertFalse(info["stale"])
        self.assertEqual(info["fetched_at"], kst.text(fh._cache[KEY]["at"]))

    def test_uses_last_forecast_when_server_fails(self):
        self.age(fh.CACHE_TTL_SEC + 60)
        self.fail_requests()
        with self.assertLogs("scripts.forecast_hazards", level="WARNING"):
            self.assertIs(fh.fetch_forecast("weather"), self.fresh)
        self.assertTrue(fh.forecast_info("sido", "weather")["stale"])
        # 바로 다시 불러도 서버에 묻지 않는다 (RETRY_AFTER_SEC 동안)
        calls = self.request.call_count
        fh.fetch_forecast("weather")
        self.assertEqual(self.request.call_count, calls)

    def test_too_old_forecast_is_not_used(self):
        self.age(fh.STALE_MAX_SEC + 60)
        self.fail_requests()
        with self.assertRaises(OSError):
            fh.fetch_forecast("weather")

    def test_recovers_after_server_comes_back(self):
        self.age(fh.CACHE_TTL_SEC + 60)
        self.fail_requests()
        with self.assertLogs("scripts.forecast_hazards", level="WARNING"):
            fh.fetch_forecast("weather")
        fh._cache[KEY]["retry_at"] = 0.0  # 다시 물을 때가 됐다
        self.request.side_effect = fake_request
        fh.fetch_forecast("weather")
        self.assertFalse(fh.forecast_info("sido", "weather")["stale"])

    def test_info_uses_oldest_of_several_apis(self):
        fh.fetch_forecast("air")
        self.age(600)
        info = fh.forecast_info("sido", "weather", "air")
        self.assertEqual(info["fetched_at"], kst.text(fh._cache[KEY]["at"]))
        self.assertEqual(fh.forecast_info("seoul_gu", "weather"), {"fetched_at": None, "stale": False})


class KoreaTimeTest(unittest.TestCase):
    def test_fixed_utc_plus_nine(self):
        self.assertEqual(kst.text(0), "1970-01-01 09:00")  # 서버 컴퓨터의 시간대와 상관없다
        self.assertEqual(kst.now().utcoffset().total_seconds(), 9 * 3600)


if __name__ == "__main__":
    unittest.main()
