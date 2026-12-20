# 대한민국 건물 화재 위험도 평가 지도 시스템 (1217 최종 통합본)

> **프로젝트:** 2026-2 빅데이터개론 — A-Priori · PCY · 본페로니 · MinHash/LSH · CART 결정 트리 + Upstage Solar 에이전트 기반 건물 화재 위험도 평가 지도 시스템  
> **구성:** 별도 외부 패키지 설치 없이 **Python 3 표준 라이브러리**만으로 즉시 실행 가능

---

## 1. 빠른 실행 방법

### 1) 환경 변수 파일 생성
이 폴더(`1217/`)에서 `.env.example`을 복사해 `.env` 파일을 만들고 발급받은 API 키를 입력합니다.

```powershell
cd 1217
copy .env.example .env
```

- `VWORLD_API_KEY` (필수): 브이월드 오픈API 키 (전국 건물 폴리곤·도로명주소·배경지도·화기 취급 업소 POI 조회)
- `BLDG_HUB_API_KEY` (권장): 공공데이터포털 국토교통부 건축HUB 표제부 API 키 (실측 지붕 재질·사용승인일 보강)
- `UPSTAGE_API_KEY` (선택): Upstage Solar API 키 (건물 클릭 시 실시간 맞춤형 예방 체크리스트 생성)

### 2) 웹 서버 실행
```powershell
python server_lsh.py
```

실행하면 6개년 화재 데이터(150,893건) MinHash·LSH 인덱스를 백그라운드에서 워밍업하고, 기본 브라우저에서 **`http://localhost:8000/index_lsh.html`** 이 자동으로 열립니다.

---

## 2. 주요 구현 기능

1. **PCY (`k=2`) + 본페로니(Bonferroni) 다중검정 보정 (`data/jochiwon_pcy_bonferroni_rules.json`)**
   - 소방청 2020-2025년 6개년 화재 데이터 **230,071건(건축물 화재 150,893건)** 대상 PCY (`k=2`) 마이닝 후 단측 피셔 정확검정 및 본페로니 보정 적용 (검증 통과 규칙 125개)
2. **재산피해 · 인명피해 위험도 모델 분리**
   - **재산피해 모드**: PCY+본페로니 통계 점수(60점, `log2(향상도) × 23` + 규칙 2개 +3점·3개 이상 +6점) + 물리·공간 보완 점수(40점: 노후도·구조 가연성·20m 인접 밀집도·입점 화기 업소) + 실시간 기상 보정
   - 향상도(Lift) = 이 조건 쌍일 때 대형 피해 비율 ÷ 전체 평균. 1위 규칙 `철골조 + 심야`는 3,223건 중 1,061건(32.9%) → 평균 6.55%의 **5.03배**. (예전 화면의 7.00배는 향상도가 아닌 비율 배수였음)
   - 건축물대장·브이월드에 값이 없으면 용도·구조·지붕·층수는 규칙과 결정적 난수로 **추정**하고, 카드에 `(추정)`으로 표시합니다. 스프링클러는 법령 연혁 기준 추정입니다
   - **인명피해 모드 (`data/casualty_tree.json`)**: 인명피해 전용 CART 결정 트리 모델 (시계열 검증 AUC `0.5429 -> 0.6257`)
3. **MinHash · LSH 기반 지역 화재 이력 및 유사 과거 화재 탐색 (`scripts/similar_fire_lsh.py`)**
   - 150,893건의 건축물 화재를 40-해시 MinHash 서명 및 10밴드 × 4행 LSH 버킷으로 인덱싱하여, 건물 클릭 시 지역 유사 이력과 전국 유사 대형 화재 Top 3를 고속 조회
4. **전국 실시간 공공·기상 API 연동 및 Solar AI 체크리스트**
   - 브이월드 GIS/WMTS, 건축HUB 표제부(법정동 단위 로컬 캐싱), Open-Meteo 실시간 기상 API, Upstage Solar 맞춤형 예방 체크리스트 통합

---

## 3. 점수 검증 (시간 분할, `docs/validation.md`)

2020-2023년 화재로 규칙을 다시 만들고, 학습에 안 쓴 2024-2025년 건축물 화재 49,673건에서 실제 대형 피해를 맞히는지 쟀습니다. AUC 0.5는 무작위, 1.0은 완벽입니다.

| 점수 | 대형 재산피해 AUC | 상위 10% 적중률 (평균 7.6%) | 인명피해 AUC |
| --- | --- | --- | --- |
| 지도 PCY 점수 | **0.732** | **25.8%** | 0.542 |
| 단순 기준: 구조 가연성만 | 0.673 | 14.5% | 0.504 |
| 단순 기준: 심야 화재냐 | 0.545 | 11.8% | 0.523 |
| 단순 기준: 단일 품목 최고 향상도 (쌍 없이) | 0.734 | 22.8% | 0.589 |
| PCY + 기상 보정 | 0.726 | 23.9% | 0.542 |
| 인명피해 결정 트리 (깊이 6 + 연면적) | - | - | **0.626** |

읽는 법
- 재산피해: PCY 점수는 단순 기준(구조·심야)보다 확실히 낫고, 점수 상위 10% 건물에 대형 피해가 평균의 3.4배 몰립니다.
- 조건 쌍(PCY)은 단일 품목보다 AUC는 비슷하지만 상위 10% 적중률이 높습니다(25.8% vs 22.8%). 쌍의 효과는 '가장 위험한 곳 골라내기'에서 나타납니다.
- 기상 보정 공식은 과거 화재에서 대형 피해를 더 잘 맞히게 하지 못했습니다(0.732 → 0.726). 근거 있는 보정으로 바꾸거나 '참고용'으로 표시하는 것을 팀에서 정해야 합니다.
- PCY : 구조 섞는 비율은 2023년 화재로 고르면 PCY 0.9가 가장 좋았습니다(60:40은 0.733로 차이가 작음). 노후도·인접 밀집도·화기 업소(30점)는 화재 기록에 값이 없어 검증하지 못했습니다.
- 인명피해는 PCY 점수로 거의 못 맞혀서(0.542) 결정 트리로 따로 보여 주는 것이 맞습니다.

```powershell
python scripts/validate_scores.py   # 약 30초, data/validation_report.json과 docs/validation.md를 다시 만듦
```

## 4. 재현용 알고리즘 스크립트 실행 (선택)

사전 산출된 JSON 모델이 이미 포함되어 있으므로 웹 앱 실행 시 별도 재학습은 필요하지 않습니다. 파이프라인을 직접 재현하려면 아래 명령을 실행하세요.

```powershell
# 1) PCY (k=2) + 본페로니 검증 규칙 재생성
python scripts/mine_pcy_bonferroni_rules.py

# 2) A-Priori vs PCY 벤치마크 파이프라인 실행 (소방청 2020-2025 데이터)
python fire_pipeline.py --csv data/소방청_화재현황_2020_2025.csv.gz
```

---

## 5. 폴더 구조

```text
1217/
├── README.md                                 # 최종 통합본 실행 및 재현 가이드
├── METHOD_EVALUATION_REPORT.md               # 효율성 · 시계열 정확도 종합 평가 리포트
├── FireRiskMap.exe                           # Windows 단일 실행 파일 (Python 미설치 환경용)
├── .env.example                              # API 키 설정 템플릿 (.env로 복사해 사용)
├── server_lsh.py                             # 최종 웹 앱 실행기 (LSH 워밍업 + /index_lsh.html)
├── server.py                                 # HTTP 서버, 브이월드·기상·LSH 프록시, Solar AI 연동
├── index_lsh.html                            # 풀스크린 지도 웹 UI
├── docs/validation.md                        # 점수 검증 결과 표 (validate_scores.py가 만듦)
├── report_lsh.html                           # 새 창 상세 결합 분석 리포트 페이지
├── static/
│   ├── app_lsh.js                            # 지도 렌더링, 재산/인명 모델 계산, 시뮬레이터
│   └── style.css                             # UI 스타일시트
├── scripts/
│   ├── vworld_service.py                     # 브이월드 건물·주소·배경지도·화기업소 POI 연동
│   ├── bldg_hub_service.py                   # 건축HUB 표제부 API 조회 및 캐싱
│   ├── similar_fire_lsh.py                   # MinHash · LSH 유사 과거 화재 탐색 엔진
│   ├── mine_pcy_bonferroni_rules.py          # PCY (k=2) + 본페로니 규칙 추출 스크립트
│   ├── validate_scores.py                    # 시간 분할 점수 검증 (단순 기준·결정 트리 비교)
│   ├── decision_tree.py                      # CART 결정 트리 (검증용)
│   └── mine_pcy_rules.py                     # PCY 기본 유틸리티 및 규칙 추출 모듈
├── data/
│   ├── jochiwon_pcy_bonferroni_rules.json    # 본페로니 검증 통과 복합 위험 규칙 125개
│   ├── casualty_tree.json                    # 인명피해 위험도 전용 CART 결정 트리
│   ├── validation_report.json                # 점수 검증 결과 (validate_scores.py)
│   └── 소방청_화재현황_2020_2025.csv.gz         # 소방청 6개년(2020-2025) 화재 현황 원천 데이터
├── fire_apriori.py                           # A-Priori 단독 구현 모듈
├── fire_pcy.py                               # PCY 해시·비트맵 단독 구현 모듈
└── fire_pipeline.py                          # A-Priori vs PCY 비교 벤치마크 파이프라인
```
