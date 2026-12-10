"""시험용 가짜 예보와 시험 서버 (인터넷 없이).

fake_request: forecast_hazards._request 대신 쓰는 Open-Meteo 응답.
  강남구만 춥고(-13°) 미세먼지 나쁨, 나머지 지점은 조용하다. 강남구 초미세먼지는 오늘 13시가 가장 높다.
start_server: 가짜 예보로 server.py를 아무 빈 포트에 띄운다 (데모 모드).
"""

from __future__ import annotations

import sys
import threading
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import forecast_hazards as fh  # noqa: E402

DAYS = ["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11", "2026-12-12"]
HOURS = [f"{d}T{h:02d}:00" for d in DAYS for h in range(24)]


def fake_request(api: str, points: dict) -> list[dict]:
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
                "apparent_temperature_max": [1.0] * 6,
                "snowfall_sum": [0.0] * 6,
                "relative_humidity_2m_mean": [70.0] * 6,
                "wind_speed_10m_max": [3.0] * 6,
                "wind_gusts_10m_max": [6.0] * 6,
            },
            "hourly": {
                "time": HOURS,
                "precipitation": [0.0] * 144,
                "temperature_2m": [tmin] * 144,
                "apparent_temperature": [tmin - 3] * 144,
                "wind_gusts_10m": [6.0] * 144,
            },
        })
    return out


def patch_forecast(test, request=fake_request) -> None:
    """test(unittest.TestCase)가 끝날 때까지 예보 요청을 가짜로 바꾸고 캐시를 비운다."""
    fh._cache.clear()
    patcher = mock.patch.object(fh, "_request", side_effect=request)
    patcher.start()
    test.addCleanup(patcher.stop)
    test.addCleanup(fh._cache.clear)


def start_server(test) -> str:
    """가짜 예보로 server.py를 띄우고 주소('http://127.0.0.1:포트')를 돌려준다. 시험이 끝나면 닫는다."""
    import server

    patch_forecast(test)
    handler = partial(server.JochiwonRequestHandler, directory=str(ROOT))
    demo = mock.patch.object(server.JochiwonRequestHandler, "demo_mode", True)
    demo.start()
    test.addCleanup(demo.stop)
    quiet = mock.patch.object(server.JochiwonRequestHandler, "log_message", lambda *a, **k: None)
    quiet.start()
    test.addCleanup(quiet.stop)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    test.addCleanup(httpd.server_close)
    test.addCleanup(httpd.shutdown)
    return f"http://127.0.0.1:{httpd.server_address[1]}"
