# 재난관리구: 구 기준 홈 → 재난별 지도

서울의 구 하나(처음엔 강남구)를 기준으로 오늘 상황을 보여주는 첫 화면과, 카드를 누르면 들어가는 재난별 지도.
시안 이미지는 프로젝트 파일 `disaster-ui/시안_*.png`에 있다.

## 1. 화면 흐름

| 주소 | 화면 | 내용 |
| --- | --- | --- |
| `/#home` (기본) | ① 홈 | 가장 주의할 재난(큰 카드), 재난 카드(지도 →), 괜찮아요 칩, 서울 미니 지도, 오늘 시간표, 예방 안내 |
| `/#map/air` | ② 재난 지도 | 서울 25개 구 단계 색 + 고른 구 설명(시간별 그래프, 가장 나쁜 때, 서울 순위, 주변 구, 내일, 행동 요령, 근거) |
| `/#fire` | 건물 화재 지도 | 기존 화재 지도(app.js)를 고른 구 가운데, 줌 16으로 |
| `/#nation` | 전국 지도 | 기존 화재 지도 + 전국 재난 탭(hazards.js) 그대로 |

- 구는 위쪽 목록이나 '내 위치로'(서울 안일 때 가장 가까운 구)로 바꾸고, 브라우저에 기억한다.
- 지도에서 다른 구를 누르면 그 구가 기준이 된다. 주소가 `#`로 나뉘어 있어 브라우저 뒤로 가기가 된다.
- 컴퓨터는 왼쪽 설명 + 오른쪽 지도, 휴대폰(폭 780px 이하)은 지도 위 + 아래 시트.

## 2. 파일

```
scripts/seoul_districts.py   서울 25개 구 이름·대표 지점(경계 무게중심)·기본 구(DEFAULT_GU)·주변 구 찾기
data/seoul_gu.geojson        구 경계 (통계청 2013 센서스용 행정구역경계 단순화본, github.com/southkorea/seoul-maps, Apache-2.0)
scripts/local_service.py     홈 카드 순서·철 지난 재난·순위·지도 응답. 카드 순서 기준 LOCAL_ORDER, 화재 카드 FIRE_CARD
scripts/forecast_hazards.py  판단은 여기 HazardSpec 그대로 (PLACE_SETS["seoul_gu"]로 25곳 예보를 한 번에, 30분 캐시)
server.py                    /api/local/places · /api/local/home?gu= · /api/local/map?hazard=&gu=
static/local.js · local.css  ① 홈, ② 재난 지도, 화면 전환
static/ui_common.js          단계 색(순위로 정함)·글자 처리 (hazards.js와 같이 씀)
tests/test_local.py          가짜 예보로 시험 (인터넷 없이)
```

## 3. 자주 바꿀 것

- **처음 구**: `scripts/seoul_districts.py`의 `DEFAULT_GU`.
- **재난 추가**: `docs/hazards.md` 3절대로 `forecast_hazards.HAZARDS`에 하나 넣으면 홈 카드·지도 탭이 저절로 생긴다.
  시간별 그래프가 필요하면 `hourly_view`, 서울 순위가 필요하면 `primary`를 채운다. 이 파일들(local_service, local.js)은 안 고친다.
- **같은 단계일 때 카드 순서**: `local_service.LOCAL_ORDER`.
- **다른 도시로 넓히기**: `seoul_districts.py`와 같은 모양의 파일(이름 → 지점, 경계 GeoJSON)을 만들고
  `forecast_hazards.PLACE_SETS`에 넣은 뒤 `local_service`의 `PLACE_SET`·`sd` 참조를 그 파일로 바꾼다.

## 4. 판단 기준과 한계

- 단계는 전국 탭과 같은 기준(기상청 특보 값, 환경부 미세먼지 등급)이고 구마다 대표 지점 1곳의 예보로 본다.
  구 안의 동별 차이는 아직 없다 (시안의 동 단위 색은 다음 단계).
- 시간별 그래프의 색은 하루 기준을 시간 값에 맞게 옮긴 화면용 기준이다 (예: 호우 3시간 30·60·90mm → 시간당 10·20·30mm).
  카드의 단계는 하루 판단이 정한다.
- 폭염 단계는 전국 탭과 같은 판단(`forecast_hazards.eval_heat`, 체감온도 33·35도 2일 이상)이다. 환자 데이터 근거는 전국 탭에만 있다.
- 화재는 예보가 아니라 건물 단위 점수라서 단계 없이 건물 지도로 가는 카드만 있다. 브이월드 키가 없으면(--demo) 조치원읍 건물만 보인다.
- 미세먼지는 CAMS 모델 예보라 공식 예보(에어코리아)와 다를 수 있다.

## 5. 시험

```
python -m unittest tests/test_local.py tests/test_hazards.py
python server.py --demo        # http://127.0.0.1:8000 → 강남구 홈
```
