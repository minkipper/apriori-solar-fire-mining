"""규칙 기반 분석 에이전트: 질문에서 지역·장소·결과·연도를 읽어 실제 분석 함수를 호출한다.

질문을 해석하지 못하면 전체 화재 분석으로 넘어가지 않고, 다시 묻는다.
답변에는 실제로 적용한 범위(연도·장소·피해 기준)를 항상 표시한다.
"""
from __future__ import annotations

import re

from . import analyses as A
from . import data, mining

SIDO_ALIAS = {"서울": "서울특별시", "부산": "부산광역시", "대구": "대구광역시", "인천": "인천광역시",
              "광주": "광주광역시", "대전": "대전광역시", "울산": "울산광역시", "세종": "세종특별자치시",
              "경기": "경기도", "강원": "강원특별자치도", "충북": "충청북도", "충남": "충청남도",
              "전북": "전북특별자치도", "전남": "전라남도", "경북": "경상북도", "경남": "경상남도",
              "제주": "제주특별자치도"}
OUTCOME_KW = [("casualty", ("사망", "부상", "인명")), ("heavy_prop", ("재산", "피해액", "금액")),
              ("large_burn", ("확대", "확산", "번", "소실")), ("long_supp", ("진화", "완진"))]
PLACE_ALIAS = {"아파트": "공동주택", "빌라": "공동주택", "집": "단독주택", "주택": "단독주택",
               "공장": "공장시설", "창고": "창고시설", "식당": "음식점", "음식점": "음식점",
               "상가": "판매시설", "학교": "학교", "병원": "의료시설", "숙박": "숙박시설"}
EXAMPLES = ["구미시 화재 위험도는?", "산불은 어느 달에 많이 나고 원인이 뭐야?", "2025년 경기도 공장 화재에서 재산피해가 컸던 패턴 알려줘",
            "시도별 인명피해 비율 비교해줘", "공동주택 화재의 확대 위험 높은 조합은?",
            "2025년 검증에서 재현된 규칙은 몇 개야?"]


def _fmt_rule(r):
    return f"{r['items'][0]} + {r['items'][1]} (연관 배수 {r['ratio']}배, 전체 {r['train_total']}건 중 {r['train_outcome']}건)"


def _region_answer(q: str, sido: str | None):
    """'구미시 화재 위험도', '서울 화재 건수'처럼 지역 하나를 묻는 질문을 시군구 통계로 답한다."""
    from . import server   # 순환 import를 피하려고 함수 안에서 불러온다
    k = server.sgg_stats("building")
    rows, yrs = k["rows"], k["meta"]["years"]
    names = {}
    for key in rows:
        sd, g = key.split("|")
        names.setdefault(g, []).append(key)
        short = re.sub(r"(시|군|구)$", "", g)
        if len(short) >= 2:
            names.setdefault(short, []).append(key)
    hit = [(g, v) for g, v in names.items() if g in q]
    hit.sort(key=lambda x: -len(x[0]))
    ask_stat = any(w in q for w in ("건수", "몇", "현황", "위험", "얼마", "많", "순위", "통계", "화재"))
    if not ask_stat:
        return None
    if hit and len(set(hit[0][1])) == 1 or (hit and sido):
        keys = hit[0][1] if len(set(hit[0][1])) == 1 else [x for x in hit[0][1] if x.startswith(sido)]
        if keys:
            key = keys[0]; r = rows[key]
            rate = r["n"] / yrs / r["pop"] * 1e5 if r["pop"] else None
            order = sorted((x for x in rows.values() if x["pop"]), key=lambda x: -x["n"] / x["pop"])
            rank = next((i + 1 for i, x in enumerate(order) if x is r), None)
            t = [f"{key.replace('|', ' ')}의 건축·구조물 화재는 {k['meta']['period']}년 {r['n']:,}건입니다."]
            if rate is not None:
                t.append(f"인구 10만 명당 연평균 {rate:.1f}건으로 전국 {len(order)}개 시군구 중 {rank}위(많은 순)입니다.")
            if r["n"] >= 30:
                t.append(f"인명피해(사망·부상) 비율은 {r['cas'] / r['n']:.1%}, 소실 100㎡ 이상 큰 화재 비율은 {r['big'] / r['n']:.1%}입니다.")
            else:
                t.append("건수가 30건 미만이라 비율은 계산하지 않았습니다.")
            t.append("이 값은 시군구 평균이며 건물 하나의 위험도가 아닙니다. 소방 공식 등급이 아닙니다.")
            return {"ok": True, "answer": "\n".join(t), "applied": {"years": k["meta"]["period"], "place": "건축·구조물", "sido": key.split("|")[0]}, "action": "region"}
    if sido:
        ks = [r for key, r in rows.items() if key.startswith(sido + "|")]
        if ks:
            n = sum(x["n"] for x in ks); pop = sum(x["pop"] for x in ks); cas = sum(x["cas"] for x in ks)
            t = [f"{sido}의 건축·구조물 화재는 {k['meta']['period']}년 {n:,}건입니다."]
            if pop:
                t.append(f"인구 10만 명당 연평균 {n / yrs / pop * 1e5:.1f}건이고, 인명피해 비율은 {cas / n:.1%}입니다.")
            top = sorted(((key, r["n"]) for key, r in rows.items() if key.startswith(sido + "|")), key=lambda x: -x[1])[:3]
            t.append("시군구 중 건수가 많은 곳: " + ", ".join(f"{a.split('|')[1]} {b:,}건" for a, b in top) + ".")
            return {"ok": True, "answer": "\n".join(t), "applied": {"years": k["meta"]["period"], "place": "건축·구조물", "sido": sido}, "action": "region"}
    return None


def ask(q: str) -> dict:
    q = (q or "").strip()
    if not q:
        return {"ok": False, "answer": "질문을 입력해 주세요.", "examples": EXAMPLES}
    if any(k in q for k in ("산불", "임야", "들불", "자연발생", "자연 발생")):
        from . import special
        w = special.wildfire()
        top = ", ".join(f"{c['name']} {c['share']:.0%}" for c in w["causes"][:3])
        peak = w["by_month"].index(max(w["by_month"])) + 1
        t = w["split"]["test"]
        txt = [f"산불(임야 화재) {w['years'][0]}~{w['years'][1]}년 {w['n']:,}건, 인명피해 {w['casualty']['rate']:.1%}, 진화 60분 이상 {w['long']['rate']:.1%}.",
               f"가장 많은 달은 {peak}월, 주요 원인은 {top}입니다.",
               f"건조(습도 35% 미만)+바람 5m/s 이상일 때 장기 진화 상대위험도는 검증 기간({t['years'][0]}~{t['years'][1]}) {t['rr']:.2f}배(95% {t['lo']:.2f}~{t['hi']:.2f}){'였고 훈련 기간에도 재현됐습니다.' if w['split']['train']['lo'] and w['split']['train']['lo'] > 1 else '지만 훈련 기간에는 뚜렷하지 않았습니다.'}",
               "자연적 요인(낙뢰 등)은 임야 화재 중 매우 적습니다. 자세한 내용은 '산불·자연화재' 페이지를 보세요."]
        return {"ok": True, "answer": "\n".join(txt), "applied": {"years": "2020~2025", "place": "임야", "sido": "전국"}, "action": "wildfire"}
    places = data.get()["places"]
    requested_years = [int(y) for y in re.findall(r"\b20\d\d(?=년|\b)", q)]
    year = next((y for y in requested_years if 2021 <= y <= 2025), None)
    sido = next((full for k, full in SIDO_ALIAS.items() if k in q), None)
    place = next((p for p in places if p in q), None) or next((v for k, v in PLACE_ALIAS.items() if k in q), None)
    outcome = next((o for o, kws in OUTCOME_KW if any(k in q for k in kws)), None)
    wants_validate = any(k in q for k in ("검증", "재현", "반복"))
    wants_region = any(k in q for k in ("시도별", "지역", "지역별")) and not sido
    wants_pattern = any(k in q for k in ("패턴", "조합", "규칙", "조건"))
    wants_link = any(k in q for k in ("연관", "관계", "동시", "요인별", "원인"))
    wants_rare = any(k in q for k in ("희귀", "고피해", "가장 큰", "최대"))
    if not (wants_pattern or wants_validate or wants_link or wants_rare or wants_region or place or outcome):
        ra = _region_answer(q, sido)
        if ra:
            return ra

    applied = {"years": f"{year}년" if year else "2021~2025년", "place": place or "전체 장소",
               "sido": sido or "전국", "outcome": data.OUTCOMES[outcome] if outcome else None}
    yrs = [year] if year else list(range(2021, 2026))

    if wants_validate:
        if requested_years and year is None:
            return {"ok": False, "answer": "검증 연도는 2022~2025년 중에서 골라 주세요."}
        ty = year or 2025
        applied["years"] = f"{ty}년 검증"
        params = {"test_year": ty, "place": place or "전체", "sido": sido, "outcomes": outcome}
        v = mining.validate(ty, params["place"], [outcome] if outcome else None, sido=sido)
        if "error" in v:
            return {"ok": False, "answer": v["error"], "applied": applied}
        sm = v["summary"].get("by_outcome", {})
        scope = f"{applied['sido']} · {applied['place']} · {applied['outcome'] or '전체 피해 유형'}"
        lines = [f"{scope}", f"{ty}년 검증: {v['train_years'][0]}~{v['train_years'][1]}년 화재 {v['n_train']:,}건에서 후보 규칙 {v['n_candidate_rules']}개를 찾고, {ty}년 화재 {v['n_test']:,}건에서 확인했습니다."]
        for k, c in sm.items():
            lines.append(f"- {data.OUTCOMES[k]}: " + ", ".join(f"{a} {n}개" for a, n in c.items()))
        if not sm:
            lines.append("선택한 범위에서 검증할 후보 규칙이 없었습니다.")
        return {"ok": True, "answer": "\n".join(lines), "applied": applied, "action": "validate",
                "params": params}

    if wants_rare:
        r = A.a_rare(yrs, place or "전체", sido=sido)
        top = r["cases"][:3]
        txt = [f"재산피해 상위 1%(기준 {r['p99_krw_thousand']:,.0f}천원 이상)는 {r['n_top']}건이며, 그중 {r['discarded_share']*100:.0f}%는 장소·구조 조합의 지지도가 {r['min_support']*100:.1f}% 미만이라 빈발 패턴 탐색에서 버려집니다."]
        txt += [f"- {c['year']}년 {c['sido']} {c['sgg']} {c['place']}({c['struct']}) {c['prop']:,.0f}천원" for c in top]
        return {"ok": True, "answer": "\n".join(txt), "applied": applied, "action": "rare"}

    if sido and any(k in q for k in ("시도별", "지역별")):
        applied["sido"] = f"{sido} (시도 비교 질문이라 전국 시도를 모두 비교합니다)"
    if wants_region and outcome:
        r = A.a_regional(yrs, place or "전체", outcome)
        top = r["rows"][:3]
        txt = [f"{data.OUTCOMES[outcome]} 발생률 상위(전국 평균 {r['national_rate']*100:.1f}%):"]
        txt += [f"- {x['sido']}: {x['rate']*100:.1f}% ({x['k']}/{x['n']}건)" for x in top]
        return {"ok": True, "answer": "\n".join(txt), "applied": applied, "action": "regional",
                "params": {"outcome": outcome}}

    if wants_link and not outcome:
        r = A.a_linkage(yrs, place or "전체", sido=sido)
        t = r["table2x2"]
        txt = [f"인명피해와 대형 재산피해가 함께 난 화재는 {t['both']}건입니다. 인명피해 {t['both']+t['casualty_only']}건 중 {t['both']/(t['both']+t['casualty_only'])*100:.1f}%가 대형 재산피해였고, 상관(φ)은 {r['phi']:.2f}로 약합니다."]
        return {"ok": True, "answer": "\n".join(txt), "applied": applied, "action": "linkage"}

    if (wants_pattern or outcome) and outcome:
        yrs2 = yrs
        rows = A.a_patterns(yrs2, place or "전체", outcome, 0.01, "full", sido=sido)
        if "error" in rows:
            return {"ok": False, "answer": rows["error"], "applied": applied}
        txt = [f"'{data.OUTCOMES[outcome]}' 기준으로 후보 규칙 {rows['n_rules']}개를 찾았고 상위 5개는 다음과 같습니다."]
        txt += [f"{i+1}. {_fmt_rule(r)}" for i, r in enumerate(rows["rules"][:5])]
        txt.append("후보 규칙은 아직 검증 전입니다. '2025년 검증'이라고 물어보면 이후 연도 기준 결과를 보여 드립니다.")
        return {"ok": True, "answer": "\n".join(txt), "applied": applied, "action": "patterns",
                "params": {"outcome": outcome, "place": place or "전체"}}

    # 질문을 해석하지 못함 → 전체 분석으로 넘어가지 않고 다시 묻는다.
    return {"ok": False, "applied": applied,
            "answer": "질문에서 분석할 결과(인명피해·재산피해·확대·진화)나 분석 종류(패턴·지역 비교·검증 등)를 찾지 못했습니다. 어떤 피해를 어떤 범위에서 볼지 알려 주세요.",
            "examples": EXAMPLES}


SOLAR_URL = "https://api.upstage.ai/v1/solar/chat/completions"


def solar_explain(question: str, result: dict, env: dict) -> dict:
    """선택 기능: UPSTAGE_API_KEY가 있으면 계산된 결과를 Solar가 쉬운 말로 풀어쓴다.

    수치 계산은 항상 위의 분석 함수가 하고, 모델에는 계산 결과 문장만 주어 새 숫자를 만들지 못하게 한다.
    키가 없거나 호출이 실패하면 규칙 기반 답변만 돌려준다(이 경로는 실제 키로 시험하지 못했다).
    """
    key = env.get("UPSTAGE_API_KEY")
    if not key or not result.get("ok"):
        return {}
    import json
    import urllib.request
    body = {"model": env.get("UPSTAGE_MODEL", "solar-pro2"), "temperature": 0, "messages": [
        {"role": "system", "content": "당신은 화재 통계 해설자입니다. 주어진 '계산 결과'에 있는 숫자와 범위만 사용해 "
         "한국어로 3문장 이내로 쉽게 설명하세요. 새 숫자를 만들거나 개별 건물의 화재 확률을 단정하지 마세요."},
        {"role": "user", "content": f"질문: {question}\n계산 결과:\n{result['answer']}"}]}
    req = urllib.request.Request(SOLAR_URL, json.dumps(body).encode(), {
        "Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            j = json.loads(r.read().decode())
        return {"solar": j["choices"][0]["message"]["content"].strip(), "solar_model": body["model"]}
    except Exception as e:  # 네트워크·키 오류 시 규칙 기반 답만 사용
        return {"solar_error": str(e)[:120]}
