"""구 기준 홈(재난관리구) 시험 (인터넷 없이, 가짜 예보로).

실행: python -m unittest tests/test_local.py   (저장소 맨 위 폴더에서)

- 서울 25개 구 대표 지점이 경계 파일의 자기 구 안에 있는지 (경계·지점을 바꿨을 때 확인용)
- 홈 카드 순서, 철 지난 재난, 순위, 시간별 그래프의 '가장 나쁜 때'
- 지도 응답: 25개 구, 주변 구, 모르는 이름 처리
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import forecast_hazards as fh, local_service, seoul_districts as sd  # noqa: E402

DAYS = ["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11", "2026-12-12"]
HOURS = [f"{d}T{h:02d}:00" for d in DAYS for h in range(24)]


def _inside(lon: float, lat: float, ring: list[list[float]]) -> bool:
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > lat) != (y2 > lat) and lon < x1 + (lat - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def fake_request(api: str, points: dict) -> list[dict]:
    """강남구만 춥고(-13°) 미세먼지 나쁨, 나머지는 조용한 가짜 예보. 강남구 미세먼지는 13시가 가장 높다."""
    out = []
    for name in points:
        cold = name == "강남구"
        if api == "air":
            pm = [50.0 if cold else 10.0] * 48
            if cold:
                pm[13] = 70.0  # 오늘(이틀 중 첫날) 13시
            out.append({"hourly": {"time": HOURS[-48:], "pm2_5": pm, "pm10": [20.0] * 48}})
            continue
        tmin = -13.0 if cold else -2.0
        out.append({
            "daily": {
                "time": DAYS,
                "temperature_2m_min": [tmin] * 6,
                "temperature_2m_max": [3.0] * 6,
                "snowfall_sum": [0.0] * 6,
                "relative_humidity_2m_mean": [70.0] * 6,
                "wind_speed_10m_max": [3.0] * 6,
                "wind_gusts_10m_max": [6.0] * 6,
            },
            "hourly": {
                "time": HOURS,
                "precipitation": [0.0] * 144,
                "temperature_2m": [tmin] * 144,
                "wind_gusts_10m": [6.0] * 144,
            },
        })
    return out


class DistrictTest(unittest.TestCase):
    def test_points_inside_own_boundary(self):
        data = json.loads(sd.BOUNDARY_PATH.read_text(encoding="utf-8"))
        shapes = {f["properties"]["name"]: f["geometry"]["coordinates"][0] for f in data["features"]}
        self.assertEqual(set(shapes), set(sd.GU_POINTS))
        for gu, (lat, lon) in sd.GU_POINTS.items():
            self.assertTrue(_inside(lon, lat, shapes[gu]), gu)

    def test_normalize_and_nearest(self):
        self.assertEqual(sd.normalize_gu("강남"), "강남구")
        self.assertEqual(sd.normalize_gu(None), sd.DEFAULT_GU)
        with self.assertRaises(ValueError):
            sd.normalize_gu("해운대구")
        near = sd.nearest("강남구")
        self.assertNotIn("강남구", near)
        self.assertIn("서초구", near)


class LocalServiceTest(unittest.TestCase):
    def setUp(self):
        fh._cache.clear()
        patcher = mock.patch.object(fh, "_request", side_effect=fake_request)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(fh._cache.clear)

    def test_home_orders_worst_first(self):
        home = local_service.get_home("강남구")
        keys = [e["key"] for e in home["watch"]]
        self.assertEqual(home["top"], "cold")  # 한파 주의(2) = 미세먼지 나쁨(2) → LOCAL_ORDER에서 cold가 앞
        self.assertEqual(keys, ["cold", "air"])
        cold = home["watch"][0]
        self.assertEqual(cold["place_rank"], 1)  # 25개 구 중 가장 추움
        self.assertTrue(cold["actions"])

    def test_out_of_season_goes_to_calm(self):
        home = local_service.get_home("강남구")
        heat = next(e for e in home["calm"] if e["key"] == "heat")
        self.assertFalse(heat["in_season"])  # 12월
        self.assertEqual(heat["season"], "5~9월")

    def test_hourly_peak(self):
        air = next(e for e in local_service.get_home("강남구")["watch"] if e["key"] == "air")
        self.assertEqual(air["hourly"]["peak"]["hour"], 13)
        self.assertEqual(air["hourly"]["peak"]["value"], 70.0)
        self.assertEqual(len(air["hourly"]["values"]), 24)

    def test_quiet_district_has_no_watch(self):
        home = local_service.get_home("노원구")
        self.assertIsNone(home["top"])
        self.assertEqual(home["watch"], [])

    def test_map(self):
        data = local_service.get_map("cold", "강남")
        self.assertEqual(data["gu"], "강남구")
        self.assertEqual(len(data["places"]), 25)
        self.assertEqual(len(data["detail"]["neighbors"]), 3)
        self.assertEqual(data["detail"]["today"]["level"], "주의")
        with self.assertRaises(ValueError):
            local_service.get_map("tsunami", "강남구")

    def test_every_local_hazard_has_map(self):
        for spec in local_service.local_specs():
            self.assertEqual(local_service.get_map(spec.key, "강남구")["hazard"], spec.key)


if __name__ == "__main__":
    unittest.main()
