"""예보로 판단하는 재난: 한파·대설, 미세먼지, 호우, 강풍, 건조·산불 (+ 구 기준 홈의 폭염).

재난 하나 = 아래 HAZARDS에 HazardSpec 하나. 서버 API(/api/hazard/overview), 화면의 재난 탭,
알림 초안(alert_service)은 모두 이 목록을 따라가므로 재난을 추가할 때 다른 파일은 고치지 않는다.
추가 방법과 기준값 출처는 docs/hazards.md에 정리했다.

- 날씨: Open-Meteo 예보 API (키 불필요). 모든 날씨 재난의 변수를 한 번에 요청하고 30분 캐시한다.
  실효습도 계산에 지난 4일이 필요해서 past_days=4로 받고, 화면에는 마지막 2일(오늘·내일)만 쓴다.
- 미세먼지: Open-Meteo 대기질 API (CAMS 모델 예보, 키 불필요). 공식 예보는 에어코리아이고 키가 필요하다.
- 지점 묶음(PLACE_SETS): 전국 탭은 시도 17곳(scripts/korea_regions.py),
  구 기준 홈은 서울 25개 구(scripts/seoul_districts.py). 같은 판단 함수를 그대로 쓴다.
- 단계 rank: 0 낮음 · 1 관심 · 2 주의 · 3 경고. 2(주의) 이상이면 알림 초안을 만든다.
  주의·경고 기준은 기상청 특보(주의보·경보) 기준값을 따르고, 관심은 우리가 정한 '미리 보기' 기준이다.
  폭염·한파·건조 특보의 '2일 이상 지속' 조건은 전날 또는 다음 날 값으로 확인한다 (_persistent_rank).
  기준 원문: 기상청 특보 발표기준 https://www.weather.go.kr/w/forecast/guide/standard.do
"""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from scripts import kst
from scripts.korea_regions import SIDO_POINTS
from scripts.seoul_districts import GU_POINTS

ROOT_DIR = Path(__file__).resolve().parent.parent
WILDFIRE_RULES_PATH = ROOT_DIR / "data" / "wildfire_rules.json"  # mine_wildfire_rules.py 결과
LANDSLIDE_PATH = ROOT_DIR / "data" / "landslide_summary.json"  # summarize_landslides.py 결과

API_URLS = {
    "weather": "https://api.open-meteo.com/v1/forecast",
    "air": "https://air-quality-api.open-meteo.com/v1/air-quality",
}
CACHE_TTL_SEC = 1800.0
STALE_MAX_SEC = 6 * 3600.0  # 예보 서버가 안 될 때 이만큼 지난 예보까지는 '지난 예보'라고 밝히고 쓴다
RETRY_AFTER_SEC = 60.0  # 실패한 뒤 이 시간 동안은 다시 묻지 않는다 (화면마다 15초씩 기다리지 않게)
PAST_DAYS = 4  # 실효습도(오늘 포함 5일 습도)에 필요
FORECAST_DAYS = 2  # 오늘, 내일
RANK_NAMES = ("낮음", "관심", "주의", "경고")
# 예보를 받는 지점 묶음. 새 도시를 넣으려면 이름 → (위도, 경도) 사전을 하나 더 넣는다
PLACE_SETS: dict[str, dict[str, tuple[float, float]]] = {"sido": SIDO_POINTS, "seoul_gu": GU_POINTS}


# ── 재난을 정의하는 틀 ──────────────────────────────────────────────


@dataclass
class DayData:
    """한 시도·한 날짜의 예보 값. evaluate 함수가 받는다."""

    date: str
    daily: dict[str, list]  # 변수 → 날짜별 값 (오래된 날부터, 과거 4일 포함)
    i: int  # 이 날짜의 daily 위치
    hourly: dict[str, list]  # 변수 → 시간별 값 (전체 기간)
    hours: list[int]  # 이 날짜에 해당하는 hourly 위치

    def value(self, var: str) -> float | None:
        vals = self.daily.get(var) or []
        return vals[self.i] if self.i < len(vals) else None

    def value_at(self, var: str, offset: int) -> float | None:
        """이 날짜에서 offset일 떨어진 날 값 (-1 전날, 1 다음 날). 없으면 None."""
        vals = self.daily.get(var) or []
        j = self.i + offset
        return vals[j] if 0 <= j < len(vals) else None

    def recent(self, var: str, n: int, offset: int = 0) -> list[float | None]:
        """(offset일 떨어진 날)부터 거꾸로 n일 값 [그날, 하루 전, ...]. 모자라면 None."""
        return [self.value_at(var, offset - k) for k in range(n)]

    def day_hours(self, var: str) -> list[float]:
        vals = self.hourly.get(var) or []
        return [vals[h] for h in self.hours if h < len(vals) and vals[h] is not None]

    def max_window_sum(self, var: str, width: int) -> float | None:
        """이 날짜에 끝나는 width시간 누적값 중 최대 (자정을 넘는 구간 포함).

        단, 이 날짜 안에 비가 한 시간도 없는 구간은 뺀다. 전날 저녁 비가 다음 날 새벽 구간에도 잡혀서
        같은 비로 이틀 연속 알림이 나가지 않게 하려는 것이다.
        """
        vals = self.hourly.get(var) or []
        if not self.hours or not vals:
            return None
        today = set(self.hours)
        best = 0.0
        for h in self.hours:
            start = max(0, h - width + 1)
            if not any((vals[k] or 0) > 0 for k in range(start, h + 1) if k in today):
                continue
            best = max(best, sum(v for v in vals[start: h + 1] if v is not None))
        return round(best, 1)


@dataclass
class Reading:
    """evaluate 결과: 단계, 화면에 보일 값, 알림 문구에 넣을 숫자."""

    rank: int
    display: str
    values: dict[str, Any] = field(default_factory=dict)
    title: str | None = None  # 알림 제목에 쓸 이름 (없으면 재난 이름). 예: 한파·대설 중 '대설'만 해당


@dataclass(frozen=True)
class HourlyView:
    """구 기준 홈·지도의 '시간별' 그래프: 어느 시간별 변수를 어떤 기준으로 칠할지.

    thresholds는 (관심, 주의, 경고) 경계. 하루 기준(특보)을 시간 값에 맞게 옮긴 화면용 기준이라
    단계 자체는 여전히 하루 판단(evaluate)이 정한다.
    """

    var: str  # Open-Meteo hourly 변수
    label: str  # 그래프 제목 ('초미세먼지')
    unit: str
    thresholds: tuple[float, float, float]
    lower_is_worse: bool = False


@dataclass(frozen=True)
class HazardSpec:
    key: str  # 영문 키 (API, 알림 id에 쓰임)
    name: str  # 화면 이름
    icon: str
    api: str  # "weather" | "air"
    daily: tuple[str, ...]  # Open-Meteo daily 변수
    hourly: tuple[str, ...]
    level_names: tuple[str, str, str, str]  # rank 0~3 이름
    level_rules: tuple[str, str, str, str]  # 범례에 쓸 기준 설명
    evaluate: Callable[[DayData], Reading | None]
    describe: Callable[[Reading], str]  # 알림 첫 줄에 넣을 값 설명 ('아침 최저 -13.2도' 등)
    actions: Callable[[Reading], list[str]]  # 알림에 넣을 행동 요령 (주의 이상)
    basis: str  # 기준값 출처
    note: str  # 화면 아래 설명
    data_source: str  # 예보 출처
    footer: str = ""  # 알림 끝에 붙일 문장 (출처 한계 등)
    context: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None  # (시도, 가장 나쁜 날) → 근거·패턴 (과거 데이터가 있는 재난)
    context_title: str = "과거 기록으로 본 주의할 점"  # 화면에서 근거 목록 위에 붙는 제목
    hourly_view: HourlyView | None = None  # 구 기준 화면의 시간별 그래프 (없으면 그래프 없음)
    primary: str = ""  # 지역끼리 견줄 값 (Reading.values의 키). '서울 25개 구 중 몇 번째'에 쓴다
    primary_lower_is_worse: bool = False  # 값이 낮을수록 나쁜가 (기온 최저, 습도)
    months: tuple[int, ...] = ()  # 이 재난을 보는 달 (비면 일 년 내내). 철이 아니면 '괜찮아요'로 간다

    def meta(self) -> dict[str, Any]:
        return {"key": self.key, "name": self.name, "icon": self.icon, "has_past": False}


# ── 재난별 판단 함수 ────────────────────────────────────────────────


def _rank_by(value: float | None, thresholds: tuple[float, float, float], lower_is_worse: bool = False) -> int:
    """thresholds = (관심, 주의, 경고) 경계값. 값이 경계를 넘으면 그 단계."""
    if value is None:
        return 0
    rank = 0
    for k, t in enumerate(thresholds, 1):
        if (value <= t) if lower_is_worse else (value >= t):
            rank = k
    return rank


def _persistent_rank(
    value_at: Callable[[int], float | None], thresholds: tuple[float, float, float], lower_is_worse: bool = False
) -> int:
    """특보의 '2일 이상 지속' 조건을 넣은 단계.

    관심(1)은 그날 값만 본다. 주의(2)·경고(3)는 그날과 함께 전날이나 다음 날도 같은 경계를 넘어야 한다
    (예보는 오늘·내일만 있으니 내일은 오늘과, 오늘은 어제·내일과 이어 본다). 이어지지 않으면 관심에 머문다.
    value_at(0)은 그날, value_at(-1)은 전날, value_at(1)은 다음 날 값.
    """
    today = value_at(0)
    rank = min(1, _rank_by(today, thresholds, lower_is_worse))

    def hit(v: float | None, t: float) -> bool:
        return v is not None and (v <= t if lower_is_worse else v >= t)

    for k in (2, 3):
        t = thresholds[k - 1]
        if hit(today, t) and (hit(value_at(-1), t) or hit(value_at(1), t)):
            rank = k
    return rank


COLD_THRESHOLDS = (-5.0, -12.0, -15.0)  # 관심(자체) · 한파주의보 -12 · 경보 -15 (아침 최저, 2일 이상)
COLD_DROP = ((15.0, 3), (10.0, 2))  # 전날보다 15·10도 이상 떨어져 3도 이하면 경보·주의보


def eval_cold(d: DayData) -> Reading | None:
    tmin, snow = d.value("temperature_2m_min"), d.value("snowfall_sum") or 0.0
    if tmin is None:
        return None
    r_cold = _persistent_rank(lambda k: d.value_at("temperature_2m_min", k), COLD_THRESHOLDS, lower_is_worse=True)
    # 급강하: 특보 기준의 '평년값보다 3도 이상 낮을 것' 조건은 평년값 자료가 없어 빼고 본다
    prev = d.value_at("temperature_2m_min", -1)
    drop = round(prev - tmin, 1) if prev is not None else 0.0
    r_drop = next((r for size, r in COLD_DROP if drop >= size and tmin <= 3.0), 0)
    r_cold = max(r_cold, r_drop)
    r_snow = _rank_by(snow, (1.0, 5.0, 20.0))  # 대설주의보 5cm, 경보 20cm (24시간 신적설)
    rank = max(r_cold, r_snow)
    pairs = (("한파", r_cold), ("대설", r_snow))
    title = "·".join(n for n, r in pairs if r == rank and r > 0)  # 단계를 정한 쪽 (알림 제목)
    causes = [n for n, r in pairs if r >= 2] or [n for n, r in pairs if r == rank and r > 0]  # 행동 요령을 넣을 쪽
    shown = f"최저 {tmin:.1f}°" + (f" (전날보다 {drop:.0f}° ↓)" if r_drop else "") + (f" · 눈 {snow:.1f}cm" if snow >= 0.5 else "")
    values = {"tmin": round(tmin, 1), "snow": round(snow, 1), "causes": causes, "drop": drop if r_drop else None}
    return Reading(rank, shown, values, title or None)


def describe_cold(r: Reading) -> str:
    parts = [f"아침 최저 {r.values['tmin']:.1f}도"]
    if r.values.get("drop"):
        parts.append(f"전날보다 {r.values['drop']:.0f}도 낮음")
    if r.values["snow"] >= 0.5:
        parts.append(f"눈 {r.values['snow']:.1f}cm")
    return ", ".join(parts)


def actions_cold(r: Reading) -> list[str]:
    out = []
    if "한파" in r.values["causes"]:
        out += ["수도 계량기·배관 보온으로 동파 막기", "어르신·만성질환자는 새벽·아침 외출 줄이기", "홀로 사는 어르신 난방·안부 확인"]
    if "대설" in r.values["causes"]:
        out += ["가능하면 대중교통 이용, 차량은 월동 장비", "비닐하우스·가설 지붕 위 눈 미리 치우기", "빙판길 낙상 조심"]
    return out


def _pm_grade(pm25: float | None, pm10: float | None) -> int:
    """환경부 예보 등급 (일평균, ㎍/㎥): PM2.5 15/35/75, PM10 30/80/150 초과면 한 단계씩."""
    g25 = 0 if pm25 is None else (0 if pm25 <= 15 else 1 if pm25 <= 35 else 2 if pm25 <= 75 else 3)
    g10 = 0 if pm10 is None else (0 if pm10 <= 30 else 1 if pm10 <= 80 else 2 if pm10 <= 150 else 3)
    return max(g25, g10)


def eval_air(d: DayData) -> Reading | None:
    def daily_mean(var: str) -> float | None:
        vals = d.day_hours(var)
        return round(sum(vals) / len(vals)) if len(vals) >= 12 else None  # 반나절 이상 값이 있을 때만

    pm25, pm10 = daily_mean("pm2_5"), daily_mean("pm10")
    if pm25 is None and pm10 is None:
        return None
    shown = " · ".join(s for s in (f"PM2.5 {pm25}" if pm25 is not None else "", f"PM10 {pm10}" if pm10 is not None else "") if s)
    return Reading(_pm_grade(pm25, pm10), shown + "㎍/㎥", {"pm25": pm25, "pm10": pm10})


def describe_air(r: Reading) -> str:
    return f"하루 평균 초미세먼지(PM2.5) {r.values['pm25']}㎍/㎥, 미세먼지(PM10) {r.values['pm10']}㎍/㎥"


def actions_air(r: Reading) -> list[str]:
    if r.rank >= 3:
        return ["외출·야외 활동 자제, 어린이·어르신·호흡기질환자는 실내에 머물기", "외출할 때 보건용 마스크(KF80 이상)", "야외 수업·행사는 실내로 옮기거나 미루기"]
    return ["오랜 야외 운동 줄이기", "외출할 때 보건용 마스크 쓰기", "외출 뒤 손·얼굴 씻기"]


def eval_rain(d: DayData) -> Reading | None:
    h3, h12 = d.max_window_sum("precipitation", 3), d.max_window_sum("precipitation", 12)
    if h3 is None:
        return None
    rank = max(_rank_by(h3, (30.0, 60.0, 90.0)), _rank_by(h12, (60.0, 110.0, 180.0)))  # 호우주의보 3h 60·12h 110, 경보 90·180
    shown = "비 없음" if h12 == 0 else f"3시간 최대 {h3:.0f}mm · 12시간 {h12:.0f}mm"
    return Reading(rank, shown, {"h3": h3, "h12": h12})


def describe_rain(r: Reading) -> str:
    return f"3시간 최대 {r.values['h3']:.0f}mm, 12시간 최대 {r.values['h12']:.0f}mm 비"


def actions_rain(r: Reading) -> list[str]:
    return ["지하차도·하천변 산책로·계곡 가까이 가지 않기", "반지하·저지대 주민은 물막이판 확인, 대피 장소 미리 알아두기", "공사장·비탈면 주변 통행 주의"]


def eval_wind(d: DayData) -> Reading | None:
    ws, gust = d.value("wind_speed_10m_max"), d.value("wind_gusts_10m_max")
    if ws is None:
        return None
    rank = max(_rank_by(ws, (10.0, 14.0, 21.0)), _rank_by(gust, (15.0, 20.0, 26.0)))  # 강풍주의보 14·순간 20, 경보 21·26 (육상)
    shown = f"풍속 {ws:.1f}m/s" + (f" · 순간 {gust:.1f}m/s" if gust is not None else "")
    return Reading(rank, shown, {"ws": round(ws, 1), "gust": None if gust is None else round(gust, 1)})


def describe_wind(r: Reading) -> str:
    gust = f", 순간 최대 {r.values['gust']:.1f}m/s" if r.values["gust"] is not None else ""
    return f"최대 풍속 {r.values['ws']:.1f}m/s{gust} 바람"


def actions_wind(r: Reading) -> list[str]:
    return ["간판·현수막·지붕 등 날아갈 물건 고정", "공사장 크레인·가설물 근처 피하기", "산불 위험이 커지니 야외에서 불 피우지 않기"]


EFFECTIVE_HUMIDITY_R = 0.7


def effective_humidity(recent: list[float | None]) -> float | None:
    """기상청 실효습도: He = (1-r)(H0 + r·H1 + r²·H2 + r³·H3 + r⁴·H4), r=0.7, H=일평균 상대습도 [오늘, 어제, ...]."""
    if len(recent) < 5 or any(h is None for h in recent[:5]):
        return None
    r = EFFECTIVE_HUMIDITY_R
    return round((1 - r) * sum(h * r**k for k, h in enumerate(recent[:5])), 1)


DRY_THRESHOLDS = (50.0, 35.0, 25.0)  # 관심(자체) · 건조주의보 35% · 경보 25% (실효습도, 2일 이상)


def eval_dry(d: DayData) -> Reading | None:
    def he_at(k: int) -> float | None:
        return effective_humidity(d.recent("relative_humidity_2m_mean", 5, offset=k))

    he = he_at(0)
    if he is None:
        return None
    ws = d.value("wind_speed_10m_max")
    rank = _persistent_rank(he_at, DRY_THRESHOLDS, lower_is_worse=True)
    shown = f"실효습도 {he:.0f}%" + (f" · 풍속 {ws:.1f}m/s" if ws is not None else "")
    return Reading(rank, shown, {"he": he, "ws": ws, "windy": bool(ws and ws >= 7.0)}, "건조·산불")


def describe_dry(r: Reading) -> str:
    wind = f", 최대 풍속 {r.values['ws']:.1f}m/s" if r.values.get("ws") is not None else ""
    return f"실효습도 {r.values['he']:.0f}%{wind}"


def actions_dry(r: Reading) -> list[str]:
    out = ["산에 갈 때 라이터·버너 등 불씨 가져가지 않기", "논밭두렁·쓰레기 태우지 않기 (불법 소각)", "산과 가까운 곳에서 담배 피우지 않기"]
    if r.values.get("windy"):
        out.insert(0, "바람이 강해 작은 불씨도 크게 번질 수 있어요")
    return out


HEAT_THRESHOLDS = (30.0, 33.0, 35.0)  # 관심(자체) · 폭염주의보 33 · 경보 35 (일 최고 체감온도, 2일 이상)
HEAT_SEVERE = (38.0, 39.0)  # 폭염중대경보: 체감 38도 또는 기온 39도 (2026년 신설). 단계는 경고에 두고 제목으로 알린다


def eval_heat(d: DayData) -> Reading | None:
    """폭염: 일 최고 체감온도로 판단한다. 체감온도 값이 없으면(옛 과거 기록 파일) 최고기온으로 대신한다."""
    feels, tmax = d.value("apparent_temperature_max"), d.value("temperature_2m_max")
    var = "apparent_temperature_max" if feels is not None else "temperature_2m_max"
    value = feels if feels is not None else tmax
    if value is None:
        return None
    rank = _persistent_rank(lambda k: d.value_at(var, k), HEAT_THRESHOLDS)
    severe = rank == 3 and ((feels or -99.0) >= HEAT_SEVERE[0] or (tmax or -99.0) >= HEAT_SEVERE[1])
    parts = ([f"체감 {feels:.1f}°"] if feels is not None else []) + ([f"최고 {tmax:.1f}°"] if tmax is not None else [])
    values = {
        "feels": None if feels is None else round(feels, 1),
        "tmax": None if tmax is None else round(tmax, 1),
        "basis": "체감" if feels is not None else "기온",
        "severe": severe,
    }
    return Reading(rank, " · ".join(parts), values, "폭염 중대경보급" if severe else None)


def describe_heat(r: Reading) -> str:
    v = r.values
    if v.get("feels") is not None:
        return f"낮 최고 체감온도 {v['feels']:.1f}도" + (f"(기온 {v['tmax']:.1f}도)" if v.get("tmax") is not None else "")
    return f"낮 최고 {v['tmax']:.1f}도"


HEAT_ACTIONS = {
    3: ["한낮(12-17시) 논밭·야외 작업 쉬기", "홀로 사는 어르신께 안부 전화·방문", "물을 자주 마시고 시원한 곳(무더위쉼터)에서 쉬기"],
    2: ["야외 작업은 이른 아침·저녁으로 옮기기", "어르신·어린이는 한낮 외출 줄이기", "어지럽거나 두통이 있으면 바로 그늘에서 쉬고 119"],
    1: ["물을 자주 마시고 한낮 야외 활동은 짧게", "내일도 덥다면 폭염 주의보 수준이 될 수 있어요"],
}


def actions_heat(r: Reading) -> list[str]:
    return HEAT_ACTIONS.get(r.rank, [])


# ── 과거 기록 근거 (스크립트 결과 JSON이 있으면 붙는다) ─────────────────


_json_cache: dict[Path, tuple[float, dict[str, Any]]] = {}
MIN_CAUSE_FIRES = 10  # 시도 원인 비율은 원인이 확인된 산불이 이만큼 있을 때만 보인다


def _cached_json(path: Path) -> dict[str, Any]:
    """파일이 바뀌면 다시 읽는다 (스크립트를 다시 돌려도 서버를 껐다 켤 필요 없음)."""
    if not path.exists():
        return {}
    mtime = path.stat().st_mtime
    hit = _json_cache.get(path)
    if not hit or hit[0] != mtime:
        hit = (mtime, json.loads(path.read_text(encoding="utf-8")))
        _json_cache[path] = hit
    return hit[1]


def rate_text(rate: dict[str, Any]) -> str:
    """'평균의 2.71배, 95% 구간 2.3~3.1배' (basket_rules.band_rates 결과 한 줄)."""
    ci = rate.get("ci95")
    return f"평균의 {rate['vs_average']}배" + (f", 95% 구간 {ci[0]}~{ci[1]}배" if ci else "")


def _wildfire_rules() -> dict[str, Any]:
    return _cached_json(WILDFIRE_RULES_PATH)


def landslide_context(sido: str, day: dict[str, Any]) -> dict[str, Any]:
    """산사태 이력 근거: 이 시도에서 최근 5년 몇 곳이 무너졌고, 어느 비 때, 어느 시군구가 많았나."""
    data = _cached_json(LANDSLIDE_PATH)
    info = (data.get("by_sido") or {}).get(sido)
    if not info:
        return {}
    big = info["biggest_event"]
    evidence = f"{sido}에서 {data.get('period', '')} 산사태 {info['count']:,}곳 (가장 많았던 때 {big['label']} {big['count']:,}곳, 산림청)"
    facts = ["산사태가 많았던 시군구: " + ", ".join(f"{name} {k:,}곳" for name, k in info["top_sigungu"])]
    july = (data.get("month_share") or {}).get("7")
    if july:
        facts.append(f"전국 산사태의 {round(july * 100)}%가 7월 집중호우 때 났어요")
    return {"evidence": evidence, "facts": facts, "patterns": [], "top_sigungu": info["top_sigungu"]}


def wildfire_context(sido: str, day: dict[str, Any]) -> dict[str, Any]:
    """산불 통계 근거: 이 달에 산불이 얼마나 잦은지, 이 시도의 주요 원인, 함께 잘 나타난 조건 쌍."""
    data = _wildfire_rules()
    if not data:
        return {}
    m = int(day["date"][5:7])
    period = data.get("period", "")
    rate = (data.get("month_rate") or {}).get(f"월:{m}월") or {}
    evidence = None
    # 95% 구간이 1배를 포함하면(clear 아님) '많다/적다'고 말하지 않는다 (basket_rules.band_rates)
    if rate.get("clear"):
        more = "많이 나는 달" if rate["vs_average"] >= 1 else "적게 나는 달"
        evidence = f"{m}월은 산불이 평균보다 {more}이에요. 시도 하루 산불 수가 {rate_text(rate)} (산림청 산불통계 {period})"
    he_band = _humidity_band(day.get("values", {}).get("he"))
    he_rate = (data.get("humidity_rate") or {}).get(he_band or "", {})
    if he_rate.get("clear"):
        evidence = (evidence + " · " if evidence else "") + f"실효습도가 이 정도인 날은 산불이 {rate_text(he_rate)}"
    by_sido = (data.get("sido_causes") or {}).get(sido) or {}
    known = by_sido.get("known", 0)
    causes = by_sido.get("top", []) if known >= MIN_CAUSE_FIRES else []  # 건수가 너무 적으면 비율을 보이지 않는다
    facts = []
    if causes:
        facts.append(f"{sido} 산불 원인 (원인이 확인된 {known}건): " + ", ".join(f"{c['cause']} {round(c['share'] * 100)}%" for c in causes))
    rules = data.get("rules", [])
    picked = [
        {"items": r["items"], "lift": r["lift"], "count": r["count"]}
        for r in sorted(rules, key=lambda r: -r["lift"])
        if f"시도:{sido}" in r["items"] or f"월:{m}월" in r["items"]
    ][:3]
    return {"evidence": evidence, "facts": facts, "patterns": picked, "causes": causes}


def _humidity_band(he: float | None) -> str | None:
    """mine_wildfire_rules.HUMIDITY_BANDS와 같은 구간."""
    if he is None:
        return None
    if he <= 25:
        return "실효습도:25이하"
    if he <= 35:
        return "실효습도:25-35"
    if he <= 50:
        return "실효습도:35-50"
    return "실효습도:50초과"


# ── 재난 목록: 여기에 하나 추가하면 탭·API·알림이 따라온다 ─────────────────


FIXED_FOOTER = "※ 공식 재난문자가 아닌 예방 안내입니다."

HAZARDS: dict[str, HazardSpec] = {
    spec.key: spec
    for spec in (
        HazardSpec(
            key="cold",
            name="한파·대설",
            icon="🥶",
            api="weather",
            daily=("temperature_2m_min", "snowfall_sum"),
            hourly=(),
            level_names=RANK_NAMES,
            level_rules=(
                "",
                "최저 -5° 이하 · 눈 1cm",
                "최저 -12° 이하 2일 · 전날보다 10° 급강하 · 눈 5cm",
                "최저 -15° 이하 2일 · 전날보다 15° 급강하 · 눈 20cm",
            ),
            evaluate=eval_cold,
            describe=describe_cold,
            actions=actions_cold,
            basis="기상청 한파특보(아침 최저 -12·-15℃ 2일 이상, 또는 전날보다 10·15℃ 하강해 3℃ 이하)·대설특보(24시간 신적설 5·20cm)",
            note="한파 급강하 조건의 '평년보다 3℃ 낮음'은 평년값 자료가 없어 빼고 본다. 관심 단계는 미리 보기용 자체 기준.",
            data_source="Open-Meteo 예보 (아침 최저기온, 하루 적설)",
            hourly_view=HourlyView("temperature_2m", "기온", "°", COLD_THRESHOLDS, lower_is_worse=True),
            primary="tmin",
            primary_lower_is_worse=True,
            months=(10, 11, 12, 1, 2, 3, 4),  # 한파특보 운영 기간
        ),
        HazardSpec(
            key="air",
            name="미세먼지",
            icon="😷",
            api="air",
            daily=(),
            hourly=("pm10", "pm2_5"),
            level_names=("좋음", "보통", "나쁨", "매우나쁨"),
            level_rules=("PM2.5 15 이하", "16-35", "36-75", "76 이상"),
            evaluate=eval_air,
            describe=describe_air,
            actions=actions_air,
            basis="환경부 미세먼지 예보 등급 (일평균 PM2.5 15/35/75, PM10 30/80/150 ㎍/㎥)",
            note="유럽 CAMS 대기질 모델 예보의 하루 평균. 공식 예보(에어코리아)와 다를 수 있어 참고용이다.",
            data_source="Open-Meteo 대기질 예보 (CAMS)",
            footer="※ 모델 예보 기반 참고값입니다. 공식 예보는 에어코리아에서 확인하세요.",
            hourly_view=HourlyView("pm2_5", "초미세먼지", "㎍/㎥", (16.0, 36.0, 76.0)),
            primary="pm25",
        ),
        HazardSpec(
            key="rain",
            name="호우",
            icon="🌧️",
            api="weather",
            daily=(),
            hourly=("precipitation",),
            level_names=RANK_NAMES,
            level_rules=("", "3시간 30mm · 12시간 60mm", "3시간 60mm · 12시간 110mm", "3시간 90mm · 12시간 180mm"),
            evaluate=eval_rain,
            describe=describe_rain,
            actions=actions_rain,
            basis="기상청 호우특보 (3시간 60·90mm 또는 12시간 110·180mm)",
            note="시간별 강수 예보로 3시간·12시간 최대 누적을 계산했다. 관심 단계는 미리 보기용 자체 기준. 아래 산사태 기록은 산림청 발생 이력이다.",
            data_source="Open-Meteo 예보 (시간별 강수량)",
            context=landslide_context,
            context_title="산사태 기록으로 본 주의할 곳",
            hourly_view=HourlyView("precipitation", "강수량", "mm", (10.0, 20.0, 30.0)),  # 3시간 30·60·90mm를 시간당으로
            primary="h12",
        ),
        HazardSpec(
            key="wind",
            name="강풍",
            icon="💨",
            api="weather",
            daily=("wind_speed_10m_max", "wind_gusts_10m_max"),
            hourly=(),
            level_names=RANK_NAMES,
            level_rules=("", "풍속 10 · 순간 15m/s", "풍속 14 · 순간 20m/s", "풍속 21 · 순간 26m/s"),
            evaluate=eval_wind,
            describe=describe_wind,
            actions=actions_wind,
            basis="기상청 강풍특보 육상 기준 (풍속 14·21m/s 또는 순간풍속 20·26m/s)",
            note="산지 기준(17·24m/s)은 따로 보지 않는다. 관심 단계는 미리 보기용 자체 기준.",
            data_source="Open-Meteo 예보 (하루 최대 풍속·순간풍속)",
            hourly_view=HourlyView("wind_gusts_10m", "순간풍속", "m/s", (15.0, 20.0, 26.0)),
            primary="ws",
        ),
        HazardSpec(
            key="dry",
            name="건조·산불",
            icon="🌲",
            api="weather",
            daily=("relative_humidity_2m_mean", "wind_speed_10m_max"),
            hourly=(),
            level_names=RANK_NAMES,
            level_rules=("", "실효습도 50% 이하", "실효습도 35% 이하 2일", "실효습도 25% 이하 2일"),
            evaluate=eval_dry,
            describe=describe_dry,
            actions=actions_dry,
            basis="기상청 건조특보 (실효습도 35·25% 2일 이상) · 실효습도 = 최근 5일 습도 가중평균",
            note="산불은 건조할 때 사람이 낸 불씨로 대부분 시작된다. 아래 패턴은 산림청 산불통계에서 찾은 것이다.",
            data_source="Open-Meteo 예보 (일평균 습도, 최대 풍속)",
            context=wildfire_context,
            context_title="산불 통계로 본 주의할 점",
            primary="he",
            primary_lower_is_worse=True,
        ),
    )
}

# 폭염: 판단(단계)은 여기 한 곳. 전국 탭(heat_service)은 이 판단에 환자 데이터 근거와 과거 날짜 보기를 붙인다
HEAT = HazardSpec(
    key="heat",
    name="폭염",
    icon="🌡️",
    api="weather",
    daily=("apparent_temperature_max", "temperature_2m_max"),
    hourly=(),
    level_names=RANK_NAMES,
    level_rules=("체감 30° 미만", "체감 30° 이상", "체감 33° 이상 2일", "체감 35° 이상 2일"),
    evaluate=eval_heat,
    describe=describe_heat,
    actions=actions_heat,
    basis="기상청 폭염특보 (일 최고 체감온도 33·35℃ 2일 이상, 중대경보 체감 38℃·기온 39℃)",
    note="주의·경고는 전날이나 다음 날도 같은 기준을 넘을 때만 낸다. 관심 단계는 미리 보기용 자체 기준.",
    data_source="Open-Meteo 예보 (일 최고 체감온도·최고기온)",
    hourly_view=HourlyView("apparent_temperature", "체감온도", "°", HEAT_THRESHOLDS),
    primary="feels",
    months=(5, 6, 7, 8, 9),
)

# 예보 요청에 넣을 변수를 모을 때 보는 전체 목록
ALL_SPECS: tuple[HazardSpec, ...] = (*HAZARDS.values(), HEAT)


# ── 예보 받기 (재난이 몇 개든 날씨 요청은 한 번) ──────────────────────────


log = logging.getLogger(__name__)
_lock = threading.Lock()
_cache: dict[str, dict[str, Any]] = {}  # "api:place_set" → {"at": 받은 시각, "data": ..., "stale": bool, "retry_at": ...}


def _variables(api: str) -> tuple[list[str], list[str]]:
    specs = [s for s in ALL_SPECS if s.api == api]
    daily = sorted({v for s in specs for v in s.daily})
    hourly = sorted({v for s in specs for v in s.hourly} | {s.hourly_view.var for s in specs if s.hourly_view})
    return daily, hourly


def _request(api: str, points: dict[str, tuple[float, float]]) -> list[dict[str, Any]]:
    names = list(points)
    daily, hourly = _variables(api)
    params: dict[str, Any] = {
        "latitude": ",".join(str(points[n][0]) for n in names),
        "longitude": ",".join(str(points[n][1]) for n in names),
        "forecast_days": FORECAST_DAYS,
        "timezone": "Asia/Seoul",
    }
    if api == "weather":
        params.update(past_days=PAST_DAYS, wind_speed_unit="ms")
    if daily:
        params["daily"] = ",".join(daily)
    if hourly:
        params["hourly"] = ",".join(hourly)
    req = urllib.request.Request(f"{API_URLS[api]}?{urllib.parse.urlencode(params)}", headers={"User-Agent": "FireRiskMapVWorld/1.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data if isinstance(data, list) else [data]  # 지점이 하나면 리스트가 아니라 객체로 온다


def fetch_forecast(api: str, place_set: str = "sido") -> dict[str, dict[str, Any]]:
    """지점 이름(시도 또는 구) → Open-Meteo 응답 한 개. 묶음마다 요청 한 번, 30분 캐시.

    예보 서버가 안 되면 STALE_MAX_SEC 안의 마지막 예보를 돌려준다. 화면은 forecast_info로 그 사실과 시각을 밝힌다.
    """
    points = PLACE_SETS[place_set]
    key = f"{api}:{place_set}"
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and (now - hit["at"] < CACHE_TTL_SEC or now < hit.get("retry_at", 0.0)):
            return hit["data"]
    try:
        data = dict(zip(points, _request(api, points)))
    except Exception:
        with _lock:
            hit = _cache.get(key)
            if not hit or now - hit["at"] > STALE_MAX_SEC:
                raise
            hit.update(stale=True, retry_at=now + RETRY_AFTER_SEC)
        log.warning("%s 예보를 받지 못해 %s에 받은 예보를 씁니다", key, kst.text(hit["at"]), exc_info=True)
        return hit["data"]
    with _lock:
        _cache[key] = {"at": time.time(), "data": data, "stale": False}
    return data


def forecast_info(place_set: str, *apis: str) -> dict[str, Any]:
    """화면에 붙일 예보 시각 (fetch_forecast 뒤에 부른다). 여러 api면 가장 오래된 시각.

    {"fetched_at": "2026-12-10 14:05"(한국 시간), "stale": 예보 서버가 안 돼 지난 예보를 쓰는 중인지}
    """
    with _lock:
        hits = [_cache[f"{api}:{place_set}"] for api in apis if f"{api}:{place_set}" in _cache]
    if not hits:
        return {"fetched_at": None, "stale": False}
    return {"fetched_at": kst.text(min(h["at"] for h in hits)), "stale": any(h.get("stale") for h in hits)}


def _day_data(raw: dict[str, Any], date: str) -> DayData:
    daily = raw.get("daily") or {}
    hourly = raw.get("hourly") or {}
    dates = daily.get("time") or []
    htimes = hourly.get("time") or []
    return DayData(
        date=date,
        daily={k: v for k, v in daily.items() if k != "time"},
        i=dates.index(date) if date in dates else len(dates),
        hourly={k: v for k, v in hourly.items() if k != "time"},
        hours=[h for h, t in enumerate(htimes) if t.startswith(date)],
    )


def forecast_days(raw: dict[str, Any]) -> list[str]:
    times = (raw.get("daily") or {}).get("time") or sorted({t[:10] for t in (raw.get("hourly") or {}).get("time", [])})
    return list(times)[-FORECAST_DAYS:]


# ── 화면·알림이 쓰는 결과 ────────────────────────────────────────────


def evaluate_days(spec: HazardSpec, raw: dict[str, Any], days: list[str]) -> list[dict[str, Any]]:
    """한 지점의 날짜별 판단. 예보 값이 없으면 rank -1 '정보 없음'."""
    out = []
    for d in days:
        reading = spec.evaluate(_day_data(raw, d))
        if reading is None:
            out.append({"date": d, "rank": -1, "level": "정보 없음", "display": "-", "values": {}})
        else:
            out.append({
                "date": d,
                "rank": reading.rank,
                "level": spec.level_names[reading.rank],
                "display": reading.display,
                "values": reading.values,
                "title": reading.title,
            })
    return out


def hourly_series(spec: HazardSpec, raw: dict[str, Any], date: str) -> dict[str, Any] | None:
    """한 지점·한 날짜의 시간별 값과 화면용 단계 (HourlyView가 있는 재난만).

    peak: 가장 나쁜 시간 (단계가 같으면 값이 더 나쁜 쪽, 그것도 같으면 이른 시간).
    """
    view = spec.hourly_view
    if view is None:
        return None
    hourly = raw.get("hourly") or {}
    vals_all = hourly.get(view.var) or []
    times = hourly.get("time") or []
    hours = [(int(t[11:13]), vals_all[k]) for k, t in enumerate(times) if t.startswith(date) and k < len(vals_all)]
    if not any(v is not None for _, v in hours):
        return None
    values: list[float | None] = [None] * 24
    for h, v in hours:
        values[h] = None if v is None else round(float(v), 1)
    ranks = [-1 if v is None else _rank_by(v, view.thresholds, view.lower_is_worse) for v in values]
    sign = -1 if view.lower_is_worse else 1
    peak_hour = max((h for h in range(24) if values[h] is not None), key=lambda h: (ranks[h], sign * values[h], -h))
    return {
        "var": view.var,
        "label": view.label,
        "unit": view.unit,
        "lower_is_worse": view.lower_is_worse,
        "values": values,
        "ranks": ranks,
        "peak": {"hour": peak_hour, "value": values[peak_hour], "rank": ranks[peak_hour]},
    }


def get_overview(key: str, date: str | None = None) -> dict[str, Any]:
    spec = HAZARDS.get(key)
    if spec is None:
        raise KeyError(key)
    if date:
        raise ValueError(f"{spec.name}은(는) 아직 과거 기록 보기가 없어요. 오늘·내일 예보만 볼 수 있어요.")
    raw = fetch_forecast(spec.api)
    days = forecast_days(next(iter(raw.values()), {}))
    regions = []
    for sido, (lat, lon) in SIDO_POINTS.items():
        per_day = evaluate_days(spec, raw.get(sido, {}), days)
        worst = max(per_day, key=lambda x: x["rank"])
        ctx = spec.context(sido, worst) if spec.context else {}
        regions.append({
            "sido": sido,
            "lat": lat,
            "lon": lon,
            "days": per_day,
            "worst": worst,
            "evidence": ctx.get("evidence"),
            "facts": ctx.get("facts", []),
            "patterns": ctx.get("patterns", []),
            "causes": ctx.get("causes", []),
            "top_sigungu": ctx.get("top_sigungu", []),
        })
    regions.sort(key=lambda r: -r["worst"]["rank"])
    return {
        "hazard": spec.key,
        "name": spec.name,
        "mode": "forecast",
        "days": days,
        "levels": [{"rank": k, "level": spec.level_names[k], "rule": spec.level_rules[k]} for k in range(4)],
        "regions": regions,
        "patterns_title": spec.context_title if spec.context else None,
        "pattern_unit": "건",
        "source": {"weather": spec.data_source, "basis": spec.basis},
        "note": spec.note,
        "forecast": forecast_info("sido", spec.api),
    }


def alert_text(key: str, region: dict[str, Any], day: dict[str, Any], past: bool = False) -> str:
    """계산된 값만으로 만드는 알림 문구 (템플릿). past는 폭염과 모양을 맞추려고 받는다."""
    spec = HAZARDS[key]
    reading = Reading(day["rank"], day["display"], day["values"], day.get("title"))
    lines = [f"[{reading.title or spec.name} {day['level']} 예방 안내] {day['date']} {region['sido']} {spec.describe(reading)} 예상"]
    if region.get("evidence"):
        lines.append(region["evidence"] + ".")
    if region.get("top_sigungu"):
        names = ", ".join(name for name, _ in region["top_sigungu"])
        lines.append(f"특히 {names} 같은 곳은 최근 큰비 때 산사태가 많았습니다. 산비탈·계곡 가까운 집은 대피 장소를 미리 확인하세요.")
    if region.get("causes"):
        top = region["causes"][0]
        lines.append(f"{region['sido']} 산불의 가장 많은 원인은 {top['cause']}({round(top['share'] * 100)}%)였습니다.")
    lines += [f"- {a}" for a in spec.actions(reading)]
    if spec.footer:
        lines.append(spec.footer)
    lines.append(FIXED_FOOTER)
    return "\n".join(lines)
