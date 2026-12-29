# 🔥 대한민국 건물 화재 위험도 지도 — 최종 제출본 (`final/`)

> **2026-2 빅데이터개론 최종 완성본 패키지 (2026-12-21)**  
> **포함 구성:** 전체 실행 소스 및 데이터 · 최종 보고서, 발표자료, 소개 영상(`docs/`) · 12월 21일 실행파일(`FireRiskMap.exe`)과 실행 영상(`화재_위험도_측정.mp4`) · 12월 21일 측정법 비교 보고서(`METHOD_COMPARISON_REPORT.md`)

---

## 1. 실행 방법

### 방법 A. Python 소스코드로 실행 (Python 3.10+ 표준 라이브러리 전용, 권장)
```powershell
python server_lsh.py
```

API 키가 없어도 저장해 둔 조치원읍 지도(`data/map_home/`)로 건물 검색, 위험도, 이유, 답하기, 화재 시뮬레이션을 써 볼 수 있습니다. 다른 동네를 보려면 `VWORLD_API_KEY`가, 고른 건물의 AI 체크리스트를 받으려면 `UPSTAGE_API_KEY`가 필요합니다(없으면 Solar가 조치원역 1동을 두고 실제로 쓴 답 1건을 예시로 보여 줍니다). 건축물대장의 실제 지붕을 쓰려면 `BLDG_HUB_API_KEY`도 넣습니다. 저장해 둔 지도는 이 키 없이 만들어서 지붕이 모두 추정값입니다.

| 키 | 추가되는 기능 | 발급 |
| :--- | :--- | :--- |
| `VWORLD_API_KEY` | 전국 건물과 장소 검색 | [vworld.kr](https://www.vworld.kr) → 오픈API → 인증키 발급 |
| `UPSTAGE_API_KEY` | 고른 건물에 맞춘 Solar 체크리스트 | [console.upstage.ai](https://console.upstage.ai) |
| `BLDG_HUB_API_KEY` | 건축물대장의 실제 지붕과 사용승인일 | [data.go.kr](https://www.data.go.kr) → 건축HUB 건축물대장정보 |

> 건축물대장에 용도·구조·지붕·층수가 없는 건물은 지역과 규모를 바탕으로 추정하며, 이때 고정 시드 난수를 쓰는 경우가 있습니다. 이런 값은 화면에 `(추정)`으로 표시됩니다. 다만 근린생활시설을 음식점으로 보는 것과 소규모 공장·창고를 난수로 나눈 것은 표시되지 않습니다.

### 방법 B. Windows 실행파일 (Python 불필요, 12월 21일 버전)
`FireRiskMap.exe`에는 그 뒤에 만든 새 화면, 저장해 둔 지도, 화재 시뮬레이션이 없습니다. 지금 버전은 방법 A로 봐 주세요.
1. `.env.example`을 복사해 같은 폴더에 `.env`를 만들고 `VWORLD_API_KEY`(필수), `UPSTAGE_API_KEY`(Solar AI 체크리스트용), `BLDG_HUB_API_KEY`(건축HUB 표제부용)를 입력합니다.
2. **`FireRiskMap.exe`**를 실행하면 로컬 서버가 켜지고 브라우저에 12월 21일의 지도 화면이 자동으로 열립니다.

### 저장해 둔 조치원읍 지도 새로 만들기 (선택, `VWORLD_API_KEY` 필요)
서버를 켜고 창에 `조치원읍 저장을 마쳤습니다`가 나오면 아래를 실행합니다. 건물 자료 출처: 국토교통부 브이월드(V-World).
```powershell
python scripts/share_home_map.py
```

### 알고리즘 및 시간 분할 검증 재현 (선택)
```powershell
python scripts/reproduce_report.py --check    # 최종 보고서의 수치를 다시 계산해 저장된 값과 비교 (2-4분)
python scripts/validate_scores.py             # 시간 분할 검증 재실행 (약 25초 -> docs/validation.md)
python scripts/answer_questions.py            # 비슷한 화재 투표, 자료 키우기, LSH 밴드 바꾸기 (약 2분 -> data/questions_report.json)
python scripts/bench_pairs.py                 # A-Priori와 PCY의 시간 비교
python scripts/train_casualty_tree.py         # 인명피해 결정 트리를 다시 만들어 저장된 파일과 같은지 비교 (약 10초)
python scripts/check_burn_time.py             # 실제 건물 화재가 꺼질 때까지 걸린 시간 (시뮬레이션에 적은 17분, 3시간의 근거)
python scripts/mine_pcy_bonferroni_rules.py   # PCY (k=2) + 본페로니 125개 규칙 재생성
python fire_pipeline.py --csv data/소방청_화재현황_2020_2025.csv.gz --no-llm
```

건물 화재 건수가 두 가지로 나옵니다. 규칙과 점수 검증은 불이 난 **장소**가 건물인 150,893건을 쓰고, 비슷한 화재 찾기와 꺼지기까지 걸린 시간은 화재 **유형**이 "건축,구조물"로 적힌 148,338건을 씁니다. 소방청 기록의 두 칸이 조금 다르게 적혀 있어서 생긴 차이입니다.

### 일부러 고장 내 보기 (약 5초, 인터넷과 API 키 필요 없음)
```powershell
python tests/test_errors.py
```

---

## 2. 최종 폴더 구성

| 파일 / 폴더 | 설명 |
| :--- | :--- |
| **`FireRiskMap.exe`** | 12월 21일 제출 때의 실행파일 (`30.44 MB`). PR #4, #5, #6까지 들어 있고 그 뒤에 바뀐 것은 없음 |
| **`METHOD_COMPARISON_REPORT.md`** | 12월 21일의 측정법 비교 보고서. 그 뒤에 다시 잰 값은 문서 맨 위에 적음 (A-Priori vs PCY, 무검정 vs 본페로니, 비율 배수 vs 향상도, 전수 vs MinHash·LSH, 기준선·기상·CART 비교 및 검증 프로토콜 차이 해설) |
| **`화재_위험도_측정.mp4`** | 12월 21일 버전의 실행 영상 (1920×1080 Full HD, 2분 25초, `16.89 MB`) |
| `server_lsh.py`, `server.py` | 최종 웹 서버 실행기와 API 프록시 (보안과 오류 처리는 아래 3장) |
| `index_lsh.html`, `report_lsh.html`, `static/` | 화재 위험도 지도 UI. 같은 페이지가 화면 폭에 따라 PC(왼쪽 결과 패널 + 지도)와 모바일(지도 + 아래에서 올라오는 카드, 780px 이하)로 바뀜 및 새 창 상세 분석 리포트 페이지 |
| `scripts/` | 브이월드(`vworld_service.py`), 지도 저장과 불러오기(`building_tiles.py`), 건축HUB(`bldg_hub_service.py`), MinHash·LSH(`similar_fire_lsh.py`), PCY+본페로니(`mine_pcy_bonferroni_rules.py`), CART 트리(`decision_tree.py`, `train_casualty_tree.py`), 시간 분할 검증(`validate_scores.py`) |
| `data/` | 본페로니 검증 규칙 125개(`jochiwon_pcy_bonferroni_rules.json`), 인명피해 CART 트리(`casualty_tree.json`), 검증 결과(`validation_report.json`), 소방청 6개년 원본(`소방청_화재현황_2020_2025.csv.gz`), 저장해 둔 조치원읍 건물 지도(`map_home/`), 옛 법정동 코드표(`old_dong_codes.json`), 최종 보고서가 센 조치원역 일대 4,982동(`demo_jochiwon.json.gz`), 저장해 둔 Solar 답 1건(`demo_checklist.json`), 보고서 수치(`report_results.json`) |
| `docs/` | **최종 보고서, 발표자료, 소개 영상**(아래 4장), 시간 분할 검증 원본 표(`validation.md`), **초기 README 대비 최종 구현 차이점 분석 보고서**(`.md`/`.pdf`), **14주차 최종 보고서 PDF**(`Week14_팀_최종보고서.pdf`) |
| `tests/` | 고장 상황과 자료 규칙 23가지를 확인하는 시험(`test_errors.py`) |
| `fire_apriori.py`, `fire_pcy.py`, `fire_pipeline.py` | A-Priori · PCY 알고리즘 단독 구현 및 벤치마크 파이프라인 |
| `.env.example` | 환경변수 설정 예시 파일 |

---

## 3. 보안과 오류 처리

| 걱정한 일 | 지금 하는 일 |
| :--- | :--- |
| API 키가 새는 것 | 키는 서버만 읽는다. 오류 문구에 요청 주소가 섞여 나올 수 있어, 화면과 서버 창에 내보내기 전에 키를 가린다. `.env`와 코드는 주소를 알아도 받을 수 없다. |
| 다른 웹사이트가 내 키의 사용량을 쓰는 것 | 브라우저가 알려 주는 요청 출처(`Sec-Fetch-Site`, `Origin`)를 보고, 우리 화면이 아닌 곳에서 부르면 거절한다. |
| 받아 온 자료에 코드가 섞여 실행되는 것 | 화면은 우리 서버에서 받은 파일만 실행한다(CSP). 지도 도구 Leaflet 1.9.4도 `static/leaflet/`에 담아 다른 사이트에서 받지 않는다. |
| 브이월드가 멈추거나 키가 틀린 것 | '결과 없음'으로 보이지 않게 이유를 알려 주고, 저장해 둔 조치원읍에서 찾을 수 있으면 그것을 보여 준다. |
| 자료 일부가 깨진 것 | 좌표가 깨진 건물, 깨진 저장 파일, 빈 가게 자료는 그것만 빼고 나머지를 보여 준다. |
| 날씨가 안 오는 것 | 값을 지어내 보여 주지 않는다. 시간대와 계절은 시계로 정하고, 습도는 "보통"으로 두고 계산한다. |

---

## 4. 관련 최종 문서
* **최종 보고서:** [`docs/최종_보고서.md`](docs/최종_보고서.md) · [`docs/최종_보고서.pdf`](docs/최종_보고서.pdf)
* **발표자료:** [`docs/최종_발표자료.pptx`](docs/최종_발표자료.pptx) · [`docs/최종_발표자료.pdf`](docs/최종_발표자료.pdf)
* **소개 영상 (4분 42초):** [`docs/최종_소개영상.mp4`](docs/최종_소개영상.mp4) · 자막 [`docs/최종_소개영상.srt`](docs/최종_소개영상.srt)

> 위 세 자료의 지도 점수(상위 10%에서 25.8%, AUC 0.732)와 화면은 12월 29일 버전입니다. 지금 지도는 그 보고서가 한계로 적은 두 가지(효과 없는 날씨 보정, 재산피해 점수에 섞인 인명피해 규칙)를 고쳐 26.4%, 0.736입니다. 두 점수 모두 [`docs/validation.md`](docs/validation.md)에 있습니다.

* **14주차 최종 보고서:** [`docs/Week14_팀_최종보고서.pdf`](docs/Week14_팀_최종보고서.pdf)
* **초기 README 대비 최종 구현 차이점 보고서:** [`docs/초기_README_대비_최종구현_차이점_보고서.md`](docs/초기_README_대비_최종구현_차이점_보고서.md) · [`docs/초기_README_대비_최종구현_차이점_보고서.pdf`](docs/초기_README_대비_최종구현_차이점_보고서.pdf)
* **측정법별 차이 종합 비교 보고서 (12월 21일):** [`METHOD_COMPARISON_REPORT.md`](METHOD_COMPARISON_REPORT.md)
* **시간 분할 검증 원본 표:** [`docs/validation.md`](docs/validation.md)
