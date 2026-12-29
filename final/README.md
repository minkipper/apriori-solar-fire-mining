# 🔥 대한민국 건물 화재 위험도 지도 — 최종 제출본 (`final/`)

> **2026-2 빅데이터개론 최종 완성본 패키지 (2026-12-21)**  
> **포함 구성:** 최종 단일 실행파일(`FireRiskMap.exe`) · 전체 실행 소스 및 데이터 · 측정법별 차이 종합 비교 보고서(`METHOD_COMPARISON_REPORT.md`) · 최종 실행 영상(`화재_위험도_측정.mp4`)

---

## 1. 빠른 실행 방법

### 방법 A. Windows 단일 실행파일 바로 실행 (Python 불필요)
1. `.env.example`을 복사해 같은 폴더에 `.env`를 만들고 `VWORLD_API_KEY`(필수), `UPSTAGE_API_KEY`(Solar AI 체크리스트용), `BLDG_HUB_API_KEY`(건축HUB 표제부용)를 입력합니다.
2. **`FireRiskMap.exe`**를 실행하면 로컬 서버가 켜지고 브라우저에 최종 지도 화면(`http://127.0.0.1:8000/index_lsh.html`)이 자동으로 열립니다.

### 방법 B. Python 소스코드로 실행 (Python 3.10+ 표준 라이브러리 전용)
```powershell
python server_lsh.py
```

API 키가 없어도 저장해 둔 조치원읍 지도(`data/map_home/`)로 건물 검색, 위험도, 이유, 답하기를 써 볼 수 있습니다. 다른 동네를 보려면 `VWORLD_API_KEY`가, AI 체크리스트를 쓰려면 `UPSTAGE_API_KEY`가 필요합니다.

### 저장해 둔 조치원읍 지도 새로 만들기 (선택, `VWORLD_API_KEY` 필요)
서버를 켜고 창에 `조치원읍 저장을 마쳤습니다`가 나오면 아래를 실행합니다. 건물 자료 출처: 국토교통부 브이월드(V-World).
```powershell
python scripts/share_home_map.py
```

### 알고리즘 및 시간 분할 검증 재현 (선택)
```powershell
python scripts/validate_scores.py             # 시간 분할 검증 재실행 (약 25초 -> docs/validation.md)
python scripts/answer_questions.py            # 비슷한 화재 투표, 자료 키우기, LSH 밴드 바꾸기 (약 2분 -> data/questions_report.json)
python scripts/bench_pairs.py                 # A-Priori와 PCY의 시간 비교
python scripts/mine_pcy_bonferroni_rules.py   # PCY (k=2) + 본페로니 125개 규칙 재생성
python fire_pipeline.py --csv data/소방청_화재현황_2020_2025.csv.gz --no-llm
```

### 일부러 고장 내 보기 (약 5초, 인터넷과 API 키 필요 없음)
```powershell
python tests/test_errors.py
```

---

## 2. 최종 폴더 구성

| 파일 / 폴더 | 설명 |
| :--- | :--- |
| **`FireRiskMap.exe`** | PR #4(보안 패치) · PR #5(향상도 정정·범례·한 줄 요약·`(추정)` 표기) · PR #6 반영 후 최종 재빌드한 단일 실행파일 (`30.44 MB`) |
| **`METHOD_COMPARISON_REPORT.md`** | **측정법 · 알고리즘별 성능 및 차이 종합 비교 보고서** (A-Priori vs PCY, 무검정 vs 본페로니, 비율 배수 vs 향상도, 전수 vs MinHash·LSH, 기준선·기상·CART 비교 및 검증 프로토콜 차이 해설) |
| **`화재_위험도_측정.mp4`** | 최종 완성본 실행 영상 (1920×1080 Full HD, 2분 25초, `16.89 MB`) |
| `server_lsh.py`, `server.py` | 최종 웹 서버 실행기와 API 프록시 (보안과 오류 처리는 아래 3장) |
| `index_lsh.html`, `report_lsh.html`, `static/` | 화재 위험도 지도 UI. 같은 페이지가 화면 폭에 따라 PC(왼쪽 결과 패널 + 지도)와 모바일(지도 + 아래에서 올라오는 카드, 780px 이하)로 바뀜 및 새 창 상세 분석 리포트 페이지 |
| `scripts/` | 브이월드(`vworld_service.py`), 지도 저장과 불러오기(`building_tiles.py`), 건축HUB(`bldg_hub_service.py`), MinHash·LSH(`similar_fire_lsh.py`), PCY+본페로니(`mine_pcy_bonferroni_rules.py`), CART 트리(`decision_tree.py`), 시간 분할 검증(`validate_scores.py`) |
| `data/` | 본페로니 검증 규칙 125개(`jochiwon_pcy_bonferroni_rules.json`), 인명피해 CART 트리(`casualty_tree.json`), 검증 결과(`validation_report.json`), 소방청 6개년 원본(`소방청_화재현황_2020_2025.csv.gz`), 저장해 둔 조치원읍 건물 지도(`map_home/`) |
| `docs/` | 시간 분할 검증 원본 표(`validation.md`), **초기 README 대비 최종 구현 차이점 분석 보고서**(`.md`/`.pdf`), **14주차 최종 보고서 PDF**(`Week14_팀_최종보고서.pdf`) |
| `tests/` | 고장 상황 18가지에서 서버가 어떻게 답하는지 확인하는 시험(`test_errors.py`) |
| `fire_apriori.py`, `fire_pcy.py`, `fire_pipeline.py` | A-Priori · PCY 알고리즘 단독 구현 및 벤치마크 파이프라인 |
| `.env.example` | 환경변수 설정 예시 파일 |

---

## 3. 보안과 오류 처리

| 걱정한 일 | 지금 하는 일 |
| :--- | :--- |
| API 키가 새는 것 | 키는 서버만 읽는다. 오류 문구에 요청 주소가 섞여 나올 수 있어, 화면과 서버 창에 내보내기 전에 키를 가린다. `.env`와 코드는 주소를 알아도 받을 수 없다. |
| 다른 웹사이트가 내 키의 사용량을 쓰는 것 | 브라우저가 알려 주는 요청 출처를 보고, 우리 화면이 아닌 곳에서 부르면 거절한다. |
| 받아 온 자료에 코드가 섞여 실행되는 것 | 화면은 우리 서버에서 받은 파일만 실행한다(CSP). 지도 도구 Leaflet 1.9.4도 `static/leaflet/`에 담아 다른 사이트에서 받지 않는다. |
| 브이월드가 멈추거나 키가 틀린 것 | '결과 없음'으로 보이지 않게 이유를 알려 주고, 저장해 둔 조치원읍에서 찾을 수 있으면 그것을 보여 준다. |
| 자료 일부가 깨진 것 | 좌표가 깨진 건물, 깨진 저장 파일, 빈 가게 자료는 그것만 빼고 나머지를 보여 준다. |
| 날씨가 안 오는 것 | 값을 지어내 보여 주지 않는다. 시간대와 계절은 시계로 정하고, 습도는 "보통"으로 두고 계산한다. |

---

## 4. 관련 최종 문서
* **14주차 최종 보고서:** [`../week14/README.md`](../week14/README.md) · [`docs/Week14_팀_최종보고서.pdf`](docs/Week14_팀_최종보고서.pdf)
* **초기 README 대비 최종 구현 차이점 보고서:** [`docs/초기_README_대비_최종구현_차이점_보고서.md`](docs/초기_README_대비_최종구현_차이점_보고서.md) · [`docs/초기_README_대비_최종구현_차이점_보고서.pdf`](docs/초기_README_대비_최종구현_차이점_보고서.pdf)
* **측정법별 차이 종합 비교 보고서:** [`METHOD_COMPARISON_REPORT.md`](METHOD_COMPARISON_REPORT.md)
* **시간 분할 검증 원본 표:** [`docs/validation.md`](docs/validation.md)
