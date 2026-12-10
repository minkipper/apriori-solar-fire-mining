"""단계 검증(백테스트): 화면이 쓰는 판단 함수를 과거 날씨에 그대로 돌려, 단계별로 실제 피해가 얼마나 났는지 본다.

    python scripts/backtest_levels.py      (저장소 맨 위 폴더에서, 인터넷 필요 없음)

- 건조·산불: data/fire_daily_weather.json(과거 습도·바람) → forecast_hazards.eval_dry → 시도-날 단계
             × 산림청 산불통계(data/ 아래 산불 CSV)의 그날 산불 수
- 폭염:      data/heat_daily_tmax.json(과거 체감온도·최고기온, 5-9월) → forecast_hazards.eval_heat → 시도-날 단계
             × 질병관리청 온열질환 감시 데이터(data/ 아래 CSV)의 그날 환자 수
  체감온도가 없는 옛 파일이면 최고기온으로 판단한다 (결과에 basis로 남긴다).

판단 함수는 예보 화면과 같은 코드라서, 기준(경계값·2일 지속 조건)을 바꾸면 이 스크립트를 다시 돌려 효과를 본다.
결과: data/backtest_report.json, docs/backtest.md (이 파일이 만든다. 직접 고치지 말 것)

한계: 과거 '관측(재분석)' 값으로 판단하므로 예보 오차는 들어 있지 않다. 시도 대표 지점 1곳 값이다.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable

ROOT_DIR = Path(__file__).resolve().parent.parent
for p in (ROOT_DIR, ROOT_DIR / "scripts"):  # scripts 패키지와 mine_* 스크립트를 둘 다 불러오려고
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import basket_rules  # noqa: E402
import mine_heat_rules  # noqa: E402
import mine_wildfire_rules  # noqa: E402
from korea_regions import normalize_sido  # noqa: E402
from scripts import forecast_hazards as fh  # noqa: E402

OUT_JSON = ROOT_DIR / "data" / "backtest_report.json"
OUT_MD = ROOT_DIR / "docs" / "backtest.md"
ALERT_RANK = 2  # 알림 초안을 만드는 단계 (alert_service.MIN_RANK와 같음)


def daily_raw(series: dict[str, dict[str, float]]) -> dict[str, Any]:
    """{변수: {날짜: 값}} → Open-Meteo daily 모양. 빠진 날은 None으로 채워 '전날·다음 날'이 진짜 이웃이 되게 한다."""
    dates = sorted({d for days in series.values() for d in days})
    if not dates:
        return {"daily": {"time": []}}
    d0, d1 = date.fromisoformat(dates[0]), date.fromisoformat(dates[-1])
    span = [(d0 + timedelta(days=k)).isoformat() for k in range((d1 - d0).days + 1)]
    daily: dict[str, list] = {"time": span}
    for var, days in series.items():
        daily[var] = [days.get(d) for d in span]
    return {"daily": daily}


def levels_by_day(spec: fh.HazardSpec, raw: dict[str, Any], keep: Callable[[str], bool]) -> dict[str, int]:
    """날짜 → 단계 (판단할 수 없는 날은 뺀다)."""
    days = [d for d in raw["daily"]["time"] if keep(d)]
    return {d["date"]: d["rank"] for d in fh.evaluate_days(spec, raw, days) if d["rank"] >= 0}


def summarize(spec: fh.HazardSpec, unit_rank: dict[tuple[str, str], int], unit_cases: Counter, what: str) -> dict[str, Any]:
    """단계별 하루 피해 수(평균 대비 배수, 95% 구간)와 '주의 이상' 알림의 적중 정도."""
    labels = [spec.level_names[k] for k in range(4)]
    by_level = basket_rules.band_rates({u: spec.level_names[r] for u, r in unit_rank.items()}, unit_cases, labels)
    flagged = {u for u, r in unit_rank.items() if r >= ALERT_RANK}
    watch = [u for u, r in unit_rank.items() if r >= 1]
    total_cases = sum(unit_cases.get(u, 0) for u in unit_rank)
    hit_days = sum(1 for u in flagged if unit_cases.get(u, 0) > 0)
    other = [u for u in unit_rank if u not in flagged]
    other_hit = sum(1 for u in other if unit_cases.get(u, 0) > 0)
    return {
        "what": what,
        "sido_days": len(unit_rank),
        "cases": total_cases,
        "by_level": by_level,
        "alert": {
            "rule": f"단계 {ALERT_RANK}({spec.level_names[ALERT_RANK]}) 이상",
            "days_share": round(len(flagged) / len(unit_rank), 3) if unit_rank else None,
            "cases_share": round(sum(unit_cases.get(u, 0) for u in flagged) / total_cases, 3) if total_cases else None,
            "hit_rate": round(hit_days / len(flagged), 3) if flagged else None,
            "hit_rate_other_days": round(other_hit / len(other), 3) if other else None,
        },
        "watch": {  # 관심 이상까지 넓히면
            "days_share": round(len(watch) / len(unit_rank), 3) if unit_rank else None,
            "cases_share": round(sum(unit_cases.get(u, 0) for u in watch) / total_cases, 3) if total_cases else None,
        },
    }


def wildfire() -> dict[str, Any] | None:
    weather_path = mine_wildfire_rules.WEATHER_PATH
    if not weather_path.exists():
        print("  산불: data/fire_daily_weather.json 이 없어 건너뜀 (python scripts/fetch_fire_weather.py)")
        return None
    weather = json.loads(weather_path.read_text(encoding="utf-8"))["daily"]
    rows = mine_wildfire_rules.read_rows(mine_wildfire_rules.find_csv())
    fires = Counter()
    for row in rows:
        sido, day = normalize_sido(row.get("발생장소_시도", "")), mine_wildfire_rules.fire_date(row)
        if sido and day:
            fires[(sido, day)] += 1
    first = min(d for _, d in fires)  # 산불 기록이 시작하는 날부터
    last = max(d for _, d in fires)
    unit_rank: dict[tuple[str, str], int] = {}
    for sido in weather["relative_humidity_2m_mean"]:
        raw = daily_raw({var: weather[var].get(sido, {}) for var in weather})
        for d, r in levels_by_day(fh.HAZARDS["dry"], raw, lambda d: first[:7] <= d[:7] and d <= last).items():
            unit_rank[(sido, d)] = r
    return summarize(fh.HAZARDS["dry"], unit_rank, fires, "산불 (건)")


def heat() -> dict[str, Any] | None:
    path = mine_heat_rules.TMAX_PATH
    if not path.exists():
        print("  폭염: data/heat_daily_tmax.json 이 없어 건너뜀 (python scripts/fetch_heat_weather.py)")
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = mine_heat_rules.read_rows(mine_heat_rules.find_csv())
    patients = Counter((r.get("발생시도", ""), r.get("발생일자", "")[:10]) for r in rows)
    unit_rank: dict[tuple[str, str], int] = {}
    for sido in data.get("tmax", {}):
        series = {"temperature_2m_max": data["tmax"][sido]}
        if data.get("feels"):
            series["apparent_temperature_max"] = data["feels"].get(sido, {})
        raw = daily_raw(series)
        for d, r in levels_by_day(fh.HEAT, raw, lambda d: 5 <= int(d[5:7]) <= 9).items():
            unit_rank[(sido, d)] = r
    out = summarize(fh.HEAT, unit_rank, patients, "온열질환자 (명)")
    out["basis"] = "체감온도" if data.get("feels") else "최고기온 (체감온도 파일 없음)"
    return out


def markdown(report: dict[str, Any]) -> str:
    lines = [
        "# 단계 검증 (백테스트)",
        "",
        "> `python scripts/backtest_levels.py`가 만든 파일입니다. 직접 고치지 마세요.",
        "",
        "화면·알림이 쓰는 판단 함수(`scripts/forecast_hazards.py`)를 과거 날씨에 그대로 돌려 시도-날마다 단계를 매기고,",
        "그날 실제로 난 피해 수와 맞춰 봤다. 과거 값은 재분석(관측에 가까운 값)이라 **예보 오차는 들어 있지 않다**.",
        "배수의 95% 구간은 `basket_rules.band_rates` (날마다의 흩어짐으로 계산).",
        "",
    ]
    for key, title in (("wildfire", "건조·산불: 실효습도 단계 × 산불"), ("heat", "폭염: 단계 × 온열질환자")):
        r = report.get(key)
        if not r:
            continue
        lines += [f"## {title}", ""]
        if r.get("basis"):
            lines += [f"- 판단 기준 값: {r['basis']}"]
        lines += [f"- 시도-날 {r['sido_days']:,}개, {r['what']} {r['cases']:,}", "", "| 단계 | 시도-날 | 하루 평균 | 평균 대비 | 95% 구간 |", "| --- | ---: | ---: | ---: | --- |"]
        for level, v in r["by_level"].items():
            ci = f"{v['ci95'][0]}~{v['ci95'][1]}배" if v["ci95"] else "날이 적어 계산 안 함"
            rate = "-" if v["cases_per_sido_day"] is None else v["cases_per_sido_day"]
            vs = "-" if v["vs_average"] is None else f"{v['vs_average']}배"
            lines.append(f"| {level} | {v['sido_days']:,} | {rate} | {vs} | {ci} |")
        a = r["alert"]
        lines += [
            "",
            f"알림 초안 기준({a['rule']})으로 보면: 전체 시도-날의 {a['days_share']:.1%}에 알림이 나가고,",
            f"그 날들에 전체 {r['what'].split()[0]}의 {a['cases_share']:.1%}가 몰려 있다.",
            f"알림이 나간 날 중 피해가 1건 이상 있던 날은 {a['hit_rate']:.1%}, 알림이 없던 날은 {a['hit_rate_other_days']:.1%}.",
            f"'관심' 이상까지 넓히면 시도-날의 {r['watch']['days_share']:.1%}에서 {r['what'].split()[0]}의 {r['watch']['cases_share']:.1%}가 났다.",
            "",
        ]
    return "\n".join(lines)


def main() -> None:
    print("단계 검증 (과거 날씨 × 실제 피해)")
    report = {"wildfire": wildfire(), "heat": heat()}
    report = {k: v for k, v in report.items() if v}
    if not report:
        raise SystemExit("검증할 데이터가 없습니다.")
    for key, r in report.items():
        a = r["alert"]
        print(f"  {key}: 시도-날 {r['sido_days']:,}, 주의 이상 날 {a['days_share']:.1%} · 피해의 {a['cases_share']:.1%} · 적중 {a['hit_rate']:.1%} (나머지 날 {a['hit_rate_other_days']:.1%})")
        for level, v in r["by_level"].items():
            print(f"      {level}: {v['sido_days']:,}일, {v['vs_average']}배 {v['ci95']}")
    OUT_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    OUT_MD.write_text(markdown(report) + "\n", encoding="utf-8")
    print(f"저장: {OUT_JSON.relative_to(ROOT_DIR)}, {OUT_MD.relative_to(ROOT_DIR)}")


if __name__ == "__main__":
    main()
