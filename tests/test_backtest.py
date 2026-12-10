"""단계 검증 스크립트(scripts/backtest_levels.py) 시험: 가짜 날씨·피해로 집계가 맞는지.

실행: python -m unittest tests/test_backtest.py   (저장소 맨 위 폴더에서)
"""

from __future__ import annotations

import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from scripts import backtest_levels as bt, forecast_hazards as fh  # noqa: E402


class BacktestTest(unittest.TestCase):
    def test_gaps_are_filled_so_neighbours_are_real_days(self):
        # 9월 30일 다음 값이 이듬해 5월 1일이어도 둘은 이웃이 아니다 → 5월 1일 하루만 더우면 관심
        raw = bt.daily_raw({"apparent_temperature_max": {"2024-09-30": 36.0, "2025-05-01": 36.0}})
        self.assertEqual(len(raw["daily"]["time"]), 214)
        ranks = bt.levels_by_day(fh.HEAT, raw, lambda d: d in ("2024-09-30", "2025-05-01"))
        self.assertEqual(ranks, {"2024-09-30": 1, "2025-05-01": 1})

    def test_summary_counts(self):
        unit_rank = {("A", f"d{k}"): (2 if k < 10 else 0) for k in range(100)}
        cases = Counter({("A", "d0"): 5, ("A", "d50"): 1})
        out = bt.summarize(fh.HEAT, unit_rank, cases, "환자 (명)")
        a = out["alert"]
        self.assertEqual(out["cases"], 6)
        self.assertEqual(a["days_share"], 0.1)
        self.assertEqual(a["cases_share"], round(5 / 6, 3))
        self.assertEqual(a["hit_rate"], 0.1)  # 알림 10일 중 1일
        self.assertEqual(a["hit_rate_other_days"], round(1 / 90, 3))
        self.assertIn("주의", out["by_level"])


if __name__ == "__main__":
    unittest.main()
