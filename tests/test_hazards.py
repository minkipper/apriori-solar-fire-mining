"""전국 재난 탭 판단 로직 시험 (인터넷 없이, 가짜 예보로).

실행: python -m unittest tests/test_hazards.py   (저장소 맨 위 폴더에서)

예보 서버 대신 make_raw()로 만든 가짜 응답을 넣고, 기상청 특보 기준값 경계에서 단계가 맞게 나오는지 본다.
새 재난을 추가하면 여기에 경계값 시험을 하나 더 넣는다.
"""

from __future__ import annotations

import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import alert_service, forecast_hazards as fh, hazard_registry, heat_service, summarize_landslides  # noqa: E402
from scripts.korea_regions import SIDO_POINTS, normalize_sido  # noqa: E402

DAYS = ["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11", "2026-12-12"]


def make_raw(daily: dict | None = None, hourly: dict | None = None, days: list[str] = DAYS) -> dict:
    """Open-Meteo 응답 모양. daily 값은 날짜 수만큼, hourly 값은 날짜 수 × 24만큼."""
    raw: dict = {}
    if daily:
        raw["daily"] = {"time": days, **daily}
    if hourly:
        raw["hourly"] = {"time": [f"{d}T{h:02d}:00" for d in days for h in range(24)], **hourly}
    return raw


def day(raw: dict, date: str) -> fh.DayData:
    return fh._day_data(raw, date)


class ThresholdTest(unittest.TestCase):
    def test_cold_levels(self):
        cases = [(-4.9, 0, 0), (-5.0, 0, 1), (-12.0, 0, 2), (-15.0, 0, 3), (2.0, 5.0, 2), (2.0, 20.0, 3)]
        for tmin, snow, want in cases:
            raw = make_raw({"temperature_2m_min": [tmin] * 6, "snowfall_sum": [snow] * 6})
            self.assertEqual(fh.eval_cold(day(raw, DAYS[-1])).rank, want, (tmin, snow))

    def test_cold_needs_two_days(self):
        # -13도가 하루뿐이면(전날 -10, 다음 날 -3) 한파주의보(2일 이상) 대신 관심
        raw = make_raw({"temperature_2m_min": [-10, -10, -10, -10, -13, -3], "snowfall_sum": [0] * 6})
        self.assertEqual(fh.eval_cold(day(raw, DAYS[-2])).rank, 1)
        # 전날도 -12 이하면 주의, 이틀 다 -15 이하면 경고
        raw = make_raw({"temperature_2m_min": [-3, -3, -3, -16, -16, -3], "snowfall_sum": [0] * 6})
        self.assertEqual(fh.eval_cold(day(raw, DAYS[-2])).rank, 3)
        self.assertEqual(fh.eval_cold(day(raw, DAYS[-1])).rank, 0)  # -3도: 전날보다 13도 올랐을 뿐

    def test_cold_sudden_drop(self):
        # 전날보다 10도 이상 떨어져 3도 이하면 주의, 15도 이상이면 경고 (하루만이어도)
        for prev, today, want in [(8.0, -3.0, 2), (13.0, -2.0, 3), (15.0, 4.0, 0), (5.0, -4.0, 0)]:
            raw = make_raw({"temperature_2m_min": [prev] * 5 + [today], "snowfall_sum": [0] * 6})
            self.assertEqual(fh.eval_cold(day(raw, DAYS[-1])).rank, want, (prev, today))

    def test_heat_uses_feels_like_and_two_days(self):
        def heat(feels, tmax=None):
            daily = {"apparent_temperature_max": feels}
            if tmax:
                daily["temperature_2m_max"] = tmax
            return fh.eval_heat(day(make_raw(daily), DAYS[-2]))

        self.assertEqual(heat([30] * 4 + [34, 34]).rank, 2)  # 체감 33 이상 이틀 → 주의
        self.assertEqual(heat([30] * 4 + [34, 31]).rank, 1)  # 하루뿐 → 관심
        self.assertEqual(heat([30] * 4 + [36, 35.5]).rank, 3)  # 35 이상 이틀 → 경고
        self.assertEqual(heat([30] * 4 + [36, 34]).rank, 2)  # 35는 하루, 33은 이틀 → 주의
        r = heat([30] * 4 + [38.5, 36], [33] * 6)
        self.assertEqual((r.rank, r.title), (3, "폭염 중대경보급"))  # 체감 38 이상
        r = fh.eval_heat(day(make_raw({"temperature_2m_max": [34] * 6}), DAYS[-2]))
        self.assertEqual((r.rank, r.values["basis"]), (2, "기온"))  # 체감온도가 없으면 최고기온으로

    def test_heat_band_names_match_miner(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
        import mine_heat_rules  # noqa: E402

        for v in (12.0, 30.0, 32.9, 33.0, 34.9, 35.0, 40.0):
            self.assertEqual(heat_service.band_for(v, "체감"), mine_heat_rules.temp_item(v, "체감"), v)

    def test_dry_needs_two_days(self):
        # 마지막 날만 크게 마르면(실효습도 35 이하가 하루) 주의가 아니라 관심
        raw = make_raw({"relative_humidity_2m_mean": [60, 60, 60, 60, 60, 0], "wind_speed_10m_max": [3] * 6})
        r = fh.eval_dry(day(raw, DAYS[-1]))
        self.assertLessEqual(r.values["he"], 35)
        self.assertEqual(r.rank, 1)

    def test_cold_title_names_the_cause(self):
        raw = make_raw({"temperature_2m_min": [1.0] * 6, "snowfall_sum": [8.0] * 6})
        self.assertEqual(fh.eval_cold(day(raw, DAYS[-1])).title, "대설")

    def test_air_grades(self):
        for pm25, pm10, want in [(15, 30, 0), (16, 30, 1), (36, 30, 2), (76, 30, 3), (10, 151, 3)]:
            raw = make_raw(hourly={"pm2_5": [pm25] * 144, "pm10": [pm10] * 144})
            r = fh.eval_air(day(raw, DAYS[-1]))
            self.assertEqual(r.rank, want, (pm25, pm10))

    def test_rain_windows_cross_midnight(self):
        hourly = [0.0] * 144
        idx = DAYS.index("2026-12-12") * 24
        hourly[idx - 1] = 30.0  # 전날 23시
        hourly[idx] = 30.0  # 당일 0시
        hourly[idx + 1] = 1.0
        r = fh.eval_rain(day(make_raw(hourly={"precipitation": hourly}), "2026-12-12"))
        self.assertEqual(r.values["h3"], 61.0)
        self.assertEqual(r.rank, 2)

    def test_rain_from_yesterday_evening_is_not_counted_again(self):
        hourly = [0.0] * 144
        evening = DAYS.index("2026-12-11") * 24 + 20
        for h in range(evening, evening + 3):
            hourly[h] = 30.0  # 12-11 20-22시에만 비
        raw = make_raw(hourly={"precipitation": hourly})
        self.assertEqual(fh.eval_rain(day(raw, "2026-12-11")).rank, 3)  # 3시간 90mm
        self.assertEqual(fh.eval_rain(day(raw, "2026-12-12")).rank, 0)  # 다음 날엔 비가 없다

    def test_wind_levels(self):
        for ws, gust, want in [(9.9, 14.9, 0), (10, 0, 1), (14, 0, 2), (5, 20, 2), (21, 0, 3), (5, 26, 3)]:
            raw = make_raw({"wind_speed_10m_max": [ws] * 6, "wind_gusts_10m_max": [gust] * 6})
            self.assertEqual(fh.eval_wind(day(raw, DAYS[-1])).rank, want, (ws, gust))

    def test_effective_humidity_formula(self):
        # 습도가 5일 내내 같으면 He = H × (1 - 0.7^5)
        self.assertAlmostEqual(fh.effective_humidity([40.0] * 5), round(40 * (1 - 0.7**5), 1))
        self.assertIsNone(fh.effective_humidity([40.0, None, 40.0, 40.0, 40.0]))

    def test_dry_levels_use_recent_days(self):
        raw = make_raw({"relative_humidity_2m_mean": [30.0] * 6, "wind_speed_10m_max": [8.0] * 6})
        r = fh.eval_dry(day(raw, DAYS[-1]))  # He = 30 × 0.832 = 25.0 → 경고
        self.assertEqual(r.rank, 3)
        self.assertTrue(r.values["windy"])
        r0 = fh.eval_dry(day(raw, DAYS[1]))  # 앞선 4일이 없으면 계산하지 않는다
        self.assertIsNone(r0)


class OverviewTest(unittest.TestCase):
    def setUp(self):
        weather = make_raw(
            {
                "temperature_2m_min": [-3, -3, -3, -3, -16, -16],
                "snowfall_sum": [0, 0, 0, 0, 0, 6],
                "wind_speed_10m_max": [3] * 6,
                "wind_gusts_10m_max": [8] * 6,
                "relative_humidity_2m_mean": [60] * 6,
            },
            {"precipitation": [0.0] * 144},
        )
        air = make_raw(hourly={"pm2_5": [40] * 48, "pm10": [50] * 48}, days=DAYS[-2:])
        self._orig = fh._request
        fh._cache.clear()
        fh._request = lambda api, points: [weather if api == "weather" else air for _ in points]

    def tearDown(self):
        fh._request = self._orig
        fh._cache.clear()

    def test_every_hazard_gives_17_regions_and_two_days(self):
        for meta in hazard_registry.list_hazards():
            if meta["key"] == "heat":
                continue
            ov = hazard_registry.get_overview(meta["key"])
            self.assertEqual(len(ov["regions"]), len(SIDO_POINTS), meta["key"])
            self.assertEqual(ov["days"], DAYS[-2:], meta["key"])
            self.assertEqual(len(ov["levels"]), 4)

    def test_cold_drafts_and_text(self):
        drafts = alert_service.build_drafts(hazard_registry.get_overview("cold"))
        self.assertEqual(len(drafts), 2 * len(SIDO_POINTS))  # 이틀 모두 주의 이상
        top = next(d for d in drafts if d["date"] == DAYS[-1])  # 눈이 오는 마지막 날
        self.assertTrue(top["id"].startswith("cold:"))
        self.assertIn("[한파 경고", top["text"])  # -16도 이틀(경고) + 눈 6cm(주의): 제목은 단계를 정한 한파
        self.assertIn("월동 장비", top["text"])  # 행동 요령에는 주의 이상인 대설도 들어간다
        self.assertIn("공식 재난문자가 아닌", top["text"])

    def test_air_nappeum_drafts(self):
        drafts = alert_service.build_drafts(hazard_registry.get_overview("air"))
        self.assertTrue(drafts and all(d["level"] == "나쁨" for d in drafts))
        self.assertIn("에어코리아", drafts[0]["text"])

    def test_past_date_is_heat_only(self):
        with self.assertRaises(ValueError):
            hazard_registry.get_overview("rain", "2025-07-01")


class WildfireContextTest(unittest.TestCase):
    """data/wildfire_rules.json(mine_wildfire_rules.py 결과)을 건조·산불 탭 근거로 쓰는지."""

    def test_spring_month_and_sido_causes(self):
        ctx = fh.wildfire_context("경상북도", {"date": "2026-03-10", "values": {"he": 30.0}})
        self.assertIn("3월은 산불이 평균보다 많이 나는 달", ctx["evidence"])
        self.assertTrue(ctx["facts"] and ctx["facts"][0].startswith("경상북도 산불 원인"))

    def test_month_not_different_from_average_is_not_claimed(self):
        # 1월은 하루 산불 수 95% 구간이 1배를 포함한다 → '많다/적다'고 말하지 않는다
        ctx = fh.wildfire_context("경상북도", {"date": "2026-01-10", "values": {}})
        self.assertIsNone(ctx["evidence"])
        ctx = fh.wildfire_context("경상북도", {"date": "2026-03-10", "values": {"he": 30.0}})
        self.assertIn("95% 구간", ctx["evidence"])

    def test_few_fires_hide_cause_shares(self):
        ctx = fh.wildfire_context("제주특별자치도", {"date": "2026-03-10", "values": {}})
        self.assertEqual(ctx["facts"], [])  # 원인이 확인된 산불이 10건 미만이면 비율을 보이지 않는다


class BandRateTest(unittest.TestCase):
    """basket_rules.band_rates: 구간별 하루 건수 배수와 95% 구간."""

    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
        import basket_rules  # noqa: E402

        self.br = basket_rules

    def test_clear_only_when_interval_excludes_one(self):
        units = {("A", d): "hot" for d in range(100)} | {("A", 100 + d): "mild" for d in range(100)}
        cases = Counter({("A", d): 3 for d in range(100)} | {("A", 100 + d): 1 for d in range(100)})
        out = self.br.band_rates(units, cases, ["hot", "mild"])
        self.assertEqual(out["hot"]["vs_average"], 1.5)
        self.assertTrue(out["hot"]["clear"] and out["mild"]["clear"])
        same = Counter({u: 2 for u in units})
        self.assertFalse(self.br.band_rates(units, same, ["hot", "mild"])["hot"]["clear"])

    def test_clustered_days_widen_interval(self):
        # 같은 평균(하루 1건)이라도 한 날에 몰리면 구간이 넓어진다
        units = {("A", d): "x" for d in range(200)} | {("B", d): "y" for d in range(200)}
        even = Counter({("A", d): 1 for d in range(200)} | {("B", d): 1 for d in range(200)})
        lumpy = Counter({("A", d): 20 for d in range(0, 200, 20)} | {("B", d): 1 for d in range(200)})
        w_even = self.br.band_rates(units, even, ["x", "y"])["x"]["ci95"]
        w_lumpy = self.br.band_rates(units, lumpy, ["x", "y"])["x"]["ci95"]
        self.assertLess(w_even[1] - w_even[0], w_lumpy[1] - w_lumpy[0])

    def test_small_band_has_no_interval(self):
        units = {("A", d): "rare" for d in range(5)} | {("A", 5 + d): "common" for d in range(100)}
        out = self.br.band_rates(units, Counter({("A", 0): 1}), ["rare", "common"])
        self.assertIsNone(out["rare"]["ci95"])
        self.assertFalse(out["rare"]["clear"])


class LandslideTest(unittest.TestCase):
    def test_summarize_groups_by_sido_and_event(self):
        rows = [
            {"연도": "2023", "재난구분": "2023-07-09~07-19 호우", "상세주소_시도": "경북", "상세주소_시군구": "예천군", "피해물량(ha)": "1.5"},
            {"연도": "2023", "재난구분": "2023-07-09~07-19 호우", "상세주소_시도": "경상북도", "상세주소_시군구": "예천군", "피해물량(ha)": "0.5"},
            {"연도": "2022", "재난구분": "제11호 태풍 '힌남노'", "상세주소_시도": "경상북도", "상세주소_시군구": "포항시", "피해물량(ha)": "1"},
        ]
        out = summarize_landslides.summarize(rows)
        self.assertEqual(out["n_landslides"], 3)
        gb = out["by_sido"]["경상북도"]
        self.assertEqual(gb["top_sigungu"][0], ("예천군", 2))
        self.assertEqual(gb["biggest_event"]["count"], 2)
        self.assertEqual(out["events"][1]["kind"], "태풍")
        self.assertAlmostEqual(out["month_share"]["7"], 0.667, places=3)

    def test_rain_context_uses_landslide_summary(self):
        ctx = fh.landslide_context("경상남도", {"date": "2026-07-16", "values": {}})
        self.assertIn("산사태", ctx["evidence"])
        self.assertTrue(ctx["top_sigungu"])


class RegionTest(unittest.TestCase):
    def test_normalize_sido(self):
        self.assertEqual(normalize_sido("경북"), "경상북도")
        self.assertEqual(normalize_sido("강원도"), "강원특별자치도")
        self.assertEqual(normalize_sido("서울특별시"), "서울특별시")
        self.assertIsNone(normalize_sido("과학원"))


if __name__ == "__main__":
    unittest.main()
