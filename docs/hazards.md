# 전국 재난 탭 (폭염 · 한파·대설 · 미세먼지 · 호우 · 강풍 · 건조·산불)

화재 지도(건물 단위) 옆에 붙은 **시도 단위 전국 상황판**이다. 재난 시스템 설계(`전국 재난 위험 예측·알림 시스템 구상과 설계.md`)의
"공통 코드는 그대로 두고 재난을 추가한다"를 실제 코드 구조로 옮긴 것이다.

## 1. 한눈에 보기

| 탭 | 판단 값 (시도 대표 지점 1곳) | 주의 / 경고 기준 | 과거 데이터 근거 | 예보 출처 |
|---|---|---|---|---|
| 🌡️ 폭염 | 낮 최고기온 | 33 / 35℃ (폭염특보) | 온열질환자 8,164명 PCY 규칙, 기온 구간별 환자 배수 | Open-Meteo 예보 |
| 🥶 한파·대설 | 아침 최저기온, 하루 적설 | -12 / -15℃, 5 / 20cm (한파·대설특보) | 없음 (한랭질환은 집계만 공개) | Open-Meteo 예보 |
| 😷 미세먼지 | PM2.5·PM10 하루 평균 | 나쁨 36 / 매우나쁨 76 (PM2.5), 81 / 151 (PM10) | 없음 | Open-Meteo 대기질 (CAMS) |
| 🌧️ 호우 | 3시간·12시간 최대 누적 강수 | 60·110 / 90·180mm (호우특보) | 없음 | Open-Meteo 예보 |
| 💨 강풍 | 최대 풍속, 순간풍속 | 14·20 / 21·26 m/s (강풍특보 육상) | 없음 | Open-Meteo 예보 |
| 🌲 건조·산불 | 실효습도(최근 5일 습도), 풍속 | 35 / 25% (건조특보) | 산림청 산불 2,020건: 달별 배수, 시도별 원인, PCY 규칙 | Open-Meteo 예보 |

- 단계는 4개, 순위(rank)로 다룬다: 0 낮음 · 1 관심 · 2 주의 · 3 경고 (미세먼지는 좋음·보통·나쁨·매우나쁨).
  화면 색은 이름이 아니라 순위로 정해서 재난마다 이름이 달라도 색이 같다.
- **주의·경고는 기상청 특보 기준값**을 따른다 ([기상특보 발표기준](https://www.weather.go.kr/w/forecast/guide/standard.do)).
  특보는 "2일 이상 지속" 같은 조건이 붙는 경우가 있는데 여기서는 하루 예보만 본다 (시험판).
  **관심**은 특보 전에 미리 보려고 우리가 정한 기준이다.
- 미세먼지 등급은 환경부 예보 등급(일평균)을 따른다. CAMS 모델 예보라 공식 예보(에어코리아, 키 필요)와 다를 수 있어 알림 문구에 밝힌다.
- 2(주의) 이상이면 알림 초안을 만든다. 담당자가 승인해야 '승인됨'이 되고, 실제 발송은 아직 없다.

## 2. 파일 구조

```
scripts/korea_regions.py      시도 17곳 대표 지점, 줄임말(경북) → 정식 이름(경상북도)
scripts/forecast_hazards.py   예보 재난 5개의 설정(HazardSpec)과 판단 함수, Open-Meteo 요청(한 번에, 30분 캐시)
scripts/heat_service.py       폭염 (과거 날짜 보기, 환자 패턴이 있어서 따로)
scripts/hazard_registry.py    재난 목록과 진입점. 서버와 알림은 이 파일만 부른다
scripts/alert_service.py      알림 초안·승인 흐름 (재난 종류를 모름)
scripts/basket_rules.py       재난 데이터 공통 마이닝: 장바구니 → PCY(k=2) → 향상도 + 본페로니
scripts/mine_heat_rules.py    온열질환 1명 → 장바구니
scripts/mine_wildfire_rules.py 산불 1건 → 장바구니 (원인 묶기 CAUSE_RULES)
scripts/fetch_heat_weather.py  과거 최고기온 (폭염 규칙용)
scripts/fetch_fire_weather.py  과거 습도·풍속 (산불 규칙의 실효습도용)
static/hazards.js              탭 버튼·목록·지도 표시 (서버 목록대로 그림, 재난별 코드 없음)
tests/test_hazards.py          특보 경계값 시험 (인터넷 없이)
```

서버 API

| 주소 | 내용 |
|---|---|
| `GET /api/hazards` | 탭 목록 `[{key, name, icon, has_past}]` |
| `GET /api/hazard/overview?hazard=cold` | 시도별 단계 (폭염만 `&date=hottest` 또는 날짜) |
| `GET /api/alerts?hazard=cold` | 알림 초안 목록 |
| `POST /api/alerts/decide` | `{id, status: approved/dismissed/draft, text}` |
| `GET /api/heat/overview` | 예전 주소 (폭염), 호환용 |

## 3. 새 재난 추가하는 법 (예보로 판단하는 재난)

`scripts/forecast_hazards.py` **한 파일만** 고친다. 서버·화면·알림은 자동으로 따라온다.

1. 필요한 [Open-Meteo](https://open-meteo.com/en/docs) 변수를 정한다 (`daily` 또는 `hourly`).
2. 판단 함수 `eval_xxx(d: DayData) -> Reading` 를 쓴다. `d.value("변수")`(오늘 값), `d.recent("변수", n)`(최근 n일),
   `d.day_hours("변수")`(오늘 24시간), `d.max_window_sum("변수", 시간)`(누적 최대)을 쓸 수 있다.
   경계값은 `_rank_by(값, (관심, 주의, 경고))`.
3. 알림 문구용 `describe_xxx`(값 설명 한 줄), `actions_xxx`(행동 요령)를 쓴다.
4. `HAZARDS`에 `HazardSpec(...)`을 하나 추가한다. 기준값 출처(`basis`)와 한계(`note`)를 꼭 적는다.
5. `tests/test_hazards.py`에 경계값 시험을 하나 넣고 `python -m unittest tests/test_hazards.py`.

과거 데이터 근거를 붙이려면 `context=함수`를 넣는다 (건조·산불의 `wildfire_context` 참고): `(시도, 가장 나쁜 날) → {evidence, facts, patterns}`.

## 4. 과거 데이터로 패턴 찾기 (폭염·산불과 같은 방식)

1. 공공데이터포털 **파일데이터**(키 불필요)를 받아 `data/` 아래에 둔다. 원본은 git에 올리지 않는다 (팀 데이터 규칙 미정).
2. `scripts/mine_<재난>_rules.py`를 만들고 **'한 건 → 장바구니' 함수만** 새로 쓴다. 나머지는 `basket_rules.mine_pairs`.
3. 날씨를 붙이려면 `fetch_*_weather.py`로 시도별 과거 날씨를 받아 발생일 + 시도로 품목을 붙이고,
   `basket_rules.band_rates`로 '이 구간인 날은 평균의 몇 배'를 낸다.
4. 결과 JSON(`data/<재난>_rules.json`)은 집계값이라 git에 올린다.

### 산불 (2026-12 시험)

- 데이터: [산림청_산불통계데이터](https://www.data.go.kr/data/15121380/fileData.do) (2022-01 ~ 2025-09, 2,020건). zip 안의 `산불발생통계(날짜).csv`를 `data/`에 두고
  `python scripts/mine_wildfire_rules.py`.
- 원인은 '기타(직접입력)' 뒤 자유 글이 480가지가 넘어서 `CAUSE_RULES` 낱말로 13묶음으로 묶었다. 원인미상·기타 356건은 품목에서 뺐다.
  입산자 실화 512 · 쓰레기 소각 210 · 건축물·차량 화재 비화 193 · 담뱃불 183 · 논밭두렁·영농부산물 소각 155 · 화목보일러·불씨 153 · 작업장 117 …
- 달별: 3월 3.14배, 4월 2.58배, 2월 2.01배 (평균 달 대비). 7-9월은 0.1배 안팎.
- PCY 규칙: 본페로니(0.05/820) 기준으로 **1개만** 유의 — `3월 + 피해 1ha 이상` (131건, 향상도 1.46).
  건수가 2천 건이라 시도·원인 조합은 유의 기준을 넘지 못했다 (예: 울산 + 입산자 실화 향상도 2.17, p=1.8e-4).
  그래서 화면에는 규칙보다 **달별 배수와 시도별 원인 비율**(원인이 확인된 산불 10건 이상인 시도만)을 근거로 보인다.
- 실효습도 품목은 PC에서 `python scripts/fetch_fire_weather.py`를 한 번 돌리면 붙는다 (Open-Meteo 과거 날씨, 1분).
  그다음 `python scripts/mine_wildfire_rules.py`를 다시 돌리면 '실효습도 25-35%인 날은 산불이 평균의 몇 배'가 화면과 알림에 나온다.

## 5. 한계와 다음 단계

- 시도마다 대표 지점 1곳이다. 같은 도 안에서도 산지·해안 차이가 크다 → 시군구 대표 지점으로 늘리기.
- 특보의 '2일 지속' 조건, 산지 강풍 기준, 폭염의 체감온도 기준은 아직 반영하지 않았다.
- 한파·미세먼지·호우·강풍은 과거 피해 데이터 근거가 없다. 후보: 행정안전부 재해연보(호우·강풍 피해), 한랭질환 응급실 감시(집계).
- 공식 예보(기상청 단기예보, 에어코리아)는 키가 필요하다. 키를 받으면 `forecast_hazards._request`만 바꾸면 된다.
- 알림은 승인까지만 있다. 발송 채널(문자·메일)은 설계 문서 7장 단계.
