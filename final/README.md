# 🔥 대한민국 건물 화재 위험도 지도 — 최종 제출본 (`final/`)

> **2026-2 빅데이터개론 최종 완성본 패키지**  
> **포함 구성:** 전체 실행 소스 및 데이터 · 최종 보고서, 발표자료, 소개 영상(`docs/`) · 검증 재현 스크립트 · 단일 실행파일(`FireRiskMap.exe`)

---

## 1. 실행 방법

### 키 없이 실행 (권장)

Python 3.10 이상, 추가 패키지 없음. Windows에서는 `python3` 대신 `python`을 씁니다.

```bash
python3 server_lsh.py
```

브라우저에 저장된 조치원역 일대 지도가 열립니다. 건물 점수와 근거, 환경 시뮬레이터, 유사 화재 검색을 모두 쓸 수 있고, Solar 체크리스트는 저장된 실제 답변 1건을 보여줍니다. 배경지도와 화면 라이브러리를 받기 위한 인터넷 연결은 필요합니다.

### 키를 넣으면 추가되는 기능

`.env.example`을 `.env`로 복사하고 필요한 키만 입력합니다.

| 키 | 추가되는 기능 | 발급 |
| :--- | :--- | :--- |
| `VWORLD_API_KEY` | 전국 건물과 장소 검색 | [vworld.kr](https://www.vworld.kr) → 오픈API → 인증키 발급 |
| `UPSTAGE_API_KEY` | 고른 건물에 맞춘 Solar 체크리스트 | [console.upstage.ai](https://console.upstage.ai) |
| `BLDG_HUB_API_KEY` | 건축물대장의 실제 지붕과 사용승인일 | [data.go.kr](https://www.data.go.kr) → 건축HUB 건축물대장정보 |

저장된 지도 데이터는 `python3 scripts/save_demo_snapshot.py`로 만들었습니다(`VWORLD_API_KEY` 필요).

> 건축물대장에 용도·구조·지붕·층수가 없는 건물은 지역과 규모를 바탕으로 추정하며, 이때 고정 시드 난수를 쓰는 경우가 있습니다. 이런 값은 화면에 `(추정)`으로 표시됩니다. 다만 근린생활시설을 음식점으로 보는 것과 소규모 공장·창고를 난수로 나눈 것은 표시되지 않습니다.

`FireRiskMap.exe`는 최종 코드(`server_lsh.py`, 규칙 115개)로 12월 30일에 다시 만든 Windows 단일 실행파일(30.89 MB)입니다. Python 없이 더블클릭으로 실행하며, 키가 없으면 저장된 조치원역 일대 지도가 열립니다.

### 수치와 그래프 재현

| 명령 | 내용 | 시간 |
| :--- | :--- | :--- |
| `python3 scripts/reproduce_report.py --check` | 보고서의 주요 수치를 다시 계산해 저장된 값과 비교 (파일을 덮어쓰지 않음) | 약 2-5분 |
| `python3 scripts/reproduce_report.py` | `data/report_results.json`, `data/validation_report.json`, `docs/validation.md`, `docs/figures/` 다시 생성 | 약 2-5분 |
| `python3 scripts/validate_scores.py` | 시간 분할 검증 표(`docs/validation.md`) | 약 15초 |
| `python3 scripts/mine_pcy_bonferroni_rules.py` | 지도에 쓰는 규칙 115개 | 약 10초 |

---

## 2. 최종 폴더 구성

| 파일 / 폴더 | 설명 |
| :--- | :--- |
| **`FireRiskMap.exe`** | 최종 코드로 12월 30일에 다시 만든 Windows 단일 실행파일 (`30.89 MB`) |
| **`METHOD_COMPARISON_REPORT.md`** | **측정법 · 알고리즘별 성능 및 차이 종합 비교 보고서** (A-Priori vs PCY, 무검정 vs 본페로니, 비율 배수 vs 향상도, 전수 vs MinHash·LSH, 기준선·기상·CART 비교 및 검증 프로토콜 차이 해설) |
| **`화재_위험도_측정.mp4`** | 12월 21일 제출 당시의 실행 영상. 이후 고친 수치는 `docs/최종_소개영상.mp4`에 있음 (1920×1080 Full HD, 2분 25초, `16.89 MB`) |
| `server_lsh.py`, `server.py` | 최종 웹 서버 실행기 및 4중 보안 패치(`.env` 차단, 무 CORS, Host·Content-Type 검증)가 적용된 API 프록시 |
| `index_lsh.html`, `report_lsh.html`, `static/` | 풀스크린 화재 위험도 지도 UI(재산피해 전용 점수·인명피해 결정 트리·범례·시뮬레이터 포함) 및 새 창 상세 분석 리포트 페이지 |
| `scripts/` | 브이월드(`vworld_service.py`), 건축HUB(`bldg_hub_service.py`), MinHash·LSH(`similar_fire_lsh.py`), PCY+본페로니(`mine_pcy_bonferroni_rules.py`), CART 트리(`decision_tree.py`), 시간 분할 검증(`validate_scores.py`), 보고서 재현(`reproduce_report.py`) |
| `data/` | 본페로니 검증 규칙 115개(`jochiwon_pcy_bonferroni_rules.json`), 인명피해 CART 트리(`casualty_tree.json`), 검증 결과(`validation_report.json`, `report_results.json`), 소방청 6개년 원본(`소방청_화재현황_2020_2025.csv.gz`) |
| `docs/` | **최종 보고서, 발표자료, 소개 영상**(아래 3번), 시간 분할 검증 원본 표(`validation.md`), **초기 README 대비 최종 구현 차이점 분석 보고서**(`.md`/`.pdf`), **14주차 최종 보고서 PDF**(`Week14_팀_최종보고서.pdf`) |
| `fire_apriori.py`, `fire_pcy.py`, `fire_pipeline.py` | A-Priori · PCY 알고리즘 단독 구현 및 벤치마크 파이프라인 |
| `.env.example` | 환경변수 설정 예시 파일 |

---

## 3. 관련 최종 문서
* **최종 보고서:** [`docs/최종_보고서.md`](docs/최종_보고서.md) · [`docs/최종_보고서.pdf`](docs/최종_보고서.pdf)
* **발표자료:** [`docs/최종_발표자료.pptx`](docs/최종_발표자료.pptx) · [`docs/최종_발표자료.pdf`](docs/최종_발표자료.pdf)
* **소개 영상 (4분 44초):** [`docs/최종_소개영상.mp4`](docs/최종_소개영상.mp4) · 자막 [`docs/최종_소개영상.srt`](docs/최종_소개영상.srt)
* **14주차 최종 보고서:** [`../week14/README.md`](../week14/README.md) · [`docs/Week14_팀_최종보고서.pdf`](docs/Week14_팀_최종보고서.pdf)
* **초기 README 대비 최종 구현 차이점 보고서:** [`docs/초기_README_대비_최종구현_차이점_보고서.md`](docs/초기_README_대비_최종구현_차이점_보고서.md) · [`docs/초기_README_대비_최종구현_차이점_보고서.pdf`](docs/초기_README_대비_최종구현_차이점_보고서.pdf)
* **측정법별 비교 보고서 (12월 21일 이전본, 현재 수치는 최종 보고서 기준):** [`METHOD_COMPARISON_REPORT.md`](METHOD_COMPARISON_REPORT.md)
* **시간 분할 검증 원본 표:** [`docs/validation.md`](docs/validation.md)
