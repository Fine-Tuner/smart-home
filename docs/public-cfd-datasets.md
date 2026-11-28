# 공개 실내 공기질·CFD 검증 데이터 후보

확인일: 2026-11-17. 공개 논문, 저장소 설명, 실제 공개 파일의 확인 수준을 구분했다. 주택 시계열은 생활 중 환기 판단에, 실험실 벤치마크는 CFD 정확도 검증에 적합하다. 아래 자료 중 다른 집에 그대로 적용할 수 있는 범용 실내 풍향 정답 데이터는 없다.

## 추천 순서와 용도

| 자료 | 실측·형상·조건 | 가장 적합한 용도 | 주요 한계 |
| --- | --- | --- | --- |
| [UK 7 homes, v2](https://data.mendeley.com/datasets/47gjkbm29h/2) | 주택 7곳 실내외 공기질·온습도, 문·창문 이벤트, 평면도 | 집에서 창문 개방과 공기질 변화의 관계 탐색 | 3D 풍속장이나 CFD 결과는 확인되지 않음 |
| [BAVIAQ](https://datadryad.org/dataset/doi:10.5061/dryad.4mw6m90qj) | 주택 32곳, 공기질·온습도·환기팬·문창문 상태 | 기계환기 효과와 시계열 분석 | 실험 중 자연환기 목적의 창문·문 개방을 하지 않도록 지시함 |
| [MINIBAT, v3](https://data.mendeley.com/datasets/hp2cx64vw6/3) | 시험실 형상·경계조건, 세 온도 조건, 다섯 측정 평면의 온도·3성분 속도·난류량 | CFD 검증, 일부 센서만 남기는 가상 센서 배치 실험 | CO₂ 없음. 실제 주택이나 전체 체적의 동시 측정이 아님 |
| [Chamber Database](https://github.com/xiaopinggaililu/Chamber-Database) | 챔버 형상 그림, 유입 조건별 CO₂·온도·속도 실측 | CO₂·열환경을 함께 다루는 모델 검토 | 논문 전체 범위보다 공개 저장소 범위가 좁음. 현재 CFD 계산 파일은 없음 |
| [IEA Annex 20 / Aalborg](https://www.en.build.aau.dk/web/cfd-benchmarks/two-dimensional-benchmark-test) | 단순한 방·슬롯 급기구, 형상·경계조건 보고서와 실험 XLS | 작은 CFD 파이프라인의 첫 검증 | 단순화된 벤치마크이며 실제 생활 패턴·가구·창문 실험은 아님 |

## 1. UK 7 homes: 집 안 환기 시스템과 가장 가까운 자료

공식 v2는 2026-11-04 공개, CC BY 4.0이다. 설명상 5분 간격 실내외 CO₂·온도·상대습도·PM·VOC·NO₂·소음, 문·창문 이벤트, 평면도와 전처리용 Python 스크립트 등을 포함한다. 원본은 CSV와 일부 장비 고유 형식으로 안내된다. [공식 데이터 기록](https://data.mendeley.com/datasets/47gjkbm29h/2)

접근 확인: 공식 메타데이터와 Download All 표시는 확인했다. 동적 파일 목록과 원본 파일 내용은 이번 환경에서 확인하지 못했고, 직접 HTTP 요청은 403이었다. 완전한 파일 구성·시간 정렬·결측률을 검증한 상태는 아니다. CFD의 3D 정답장 대신 생활 시계열·평면도 입력으로 우선 검토할 후보이다.

## 2. BAVIAQ: 기계환기 효과를 비교하기 좋은 자료

Illinois 주택 32곳의 총 41주 측정이며, 9곳에는 whole-house mechanical ventilation을 끄고 켠 비교가 포함된다. 1분에 정렬된 CSV에서 CO₂·PM·온습도, 팬 상태, 문·창문 상태 등을 다룬다. 저장소 전체는 약 38.5MB, `IAQ_Activity_Monitoring.zip`은 약 29.52MB다. [Dryad 데이터·README](https://datadryad.org/dataset/doi:10.5061/dryad.4mw6m90qj)

접근 확인: 저장소 메타데이터·파일 목록·README는 확인했지만, 원본 압축파일 다운로드는 403으로 내용까지 확인하지 못했다. 방법론상 거주자에게 자연환기를 위한 창문·문 개방을 하지 않도록 지시했으므로, 창문 환기 시점 학습용으로 소개하면 부정확하다. `Infiltration_Airflow`는 추정 모델 자료이므로 직접 풍량 실측과 구분해야 한다. 완전한 3D 형상 제공은 확인되지 않았다.

## 3. MINIBAT: 온도와 공기 흐름을 실제로 비교할 수 있는 벤치마크

3.10 × 3.10 × 2.50m 실험실에서 등온·가열·냉각 급기 세 경우를 측정했다. 다섯 수직 평면별 XLSX에 좌표와 온도, 평균 속도 세 성분, Reynolds 응력 성분이 들어간다. 실험실·급배기 형상, 표면 온도 등 경계조건과 측정 방법은 공개 논문에 설명되어 있다. 속도 크기 0.1m/s 초과를 측정한 자료이므로 매우 느린 정체 영역 검증에는 한계가 있다. [실험 설명과 파일 구조](https://pmc.ncbi.nlm.nih.gov/articles/PMC7078289/)

현재 검토할 링크는 [Mendeley v3](https://data.mendeley.com/datasets/hp2cx64vw6/3)이며, 원논문은 v1 DOI를 가리킨다. 직접 접근 확인은 [v1, DOI 10.17632/hp2cx64vw6.1](https://data.mendeley.com/datasets/hp2cx64vw6/1)의 공개 기록·Download All·CC BY 4.0에 대해 수행했다. 파일 형식은 논문과 저장소 설명에 따른 것이며, 직접 다운로드 요청이 403으로 막혀 원본 XLSX 바이트나 전체 용량, v1과 v3의 파일 차이는 이번 조사에서 확인하지 못했다.

후속 확인: 2026-11-17의 3D 구현 작업에서 v3 공개 ZIP 경로로 다운로드에 성공했다. 30개 XLSX 모두 공식 SHA256과 일치하며, CC BY 4.0을 확인했다. 원본은 `data/minibat/raw/`에 보존했다. [다운로드·사용 조건·3D 형상 가정](3d-dataset-research.md)과 [실행 결과](minibat-validation.md)를 참고한다. 위 403은 초기 조사 당시의 접근 기록이다.

설계 판단: 일부 온도 측정점을 센서처럼 남기고 나머지 위치를 맞히는 실험, 또는 CFD 속도·온도 예측을 독립 실측에 비교하는 작업에 적합하다. CO₂ 데이터는 포함하지 않으므로 환기 알림 모델 전체를 검증하지는 못한다.

## 4. Chamber Database: CO₂와 온도를 함께 다루되 공개 범위를 확인할 것

2024년 논문은 여섯 종류 실험·96개 이상 조건·528,000개 항목 및 CFD 검증을 설명한다. 하지만 현재 저자 저장소의 실제 트리에는 `Top Inlet CO2 Experiment`, `Top Inlet Temperature Experiment` 두 폴더와 **17개 XLSX, 합계 241,087바이트**가 있다. 형상은 README의 그림으로 제공한다. 현재 트리에서 CFD 메시·계산 케이스·전 체적 예측 파일은 확인되지 않았다. [저자 저장소](https://github.com/xiaopinggaililu/Chamber-Database), [관련 논문](https://doi.org/10.1016/j.buildenv.2024.111931)

접근 확인: GitHub API로 파일 목록을 확인하고 `Line1 Relative CO2 Results.xlsx` 18,897바이트를 실제로 읽었다. 표에는 0.1–2.3m의 측정 높이, 유입 온도·속도별 조건, 외기 기준값이 들어 있다. **Relative CO₂는 실내 농도에서 외기 농도를 뺀 값**이므로 실제 센서의 절대 ppm과 바로 비교하면 안 된다. LICENSE 파일은 없고, README는 논문 인용을 조건으로 사용을 권한다.

설계 판단: CO₂·온도·속도를 함께 보는 출발점으로 유용하다. 논문의 전체 규모가 모두 공개됐다고 표현하지 말고, 공개된 실험 부분집합부터 활용해야 한다.

## 5. IEA Annex 20: 다운로드가 확인된 작은 첫 검증 자료

Aalborg University의 현재 공식 페이지에 형상·경계조건을 담은 보고서와 실험 XLS가 함께 제공된다. 오래된 연구자 개인 홈페이지보다 아래의 현재 링크를 사용한다. [공식 벤치마크 페이지](https://www.en.build.aau.dk/web/cfd-benchmarks/two-dimensional-benchmark-test)

- [실험값 XLS](https://www.aaudxp-cms.aau.dk/media/udffy5eg/592302_2d_-benchmark_test_measurements_new.xls): HTTP 200, 28,672바이트, 실제 XLS 파일 서명을 확인했다. 이번 조사에서는 내부 시트 수치까지 분석하지 않았다.
- [벤치마크 보고서 PDF](https://www.aaudxp-cms.aau.dk/media/v0xnnqtw/592301_2d_benchmark_test.pdf): 공개 16쪽 보고서 접근 확인.

공개 페이지에서 별도의 데이터 재사용 라이선스는 확인하지 못했다. 오래된 단순 형상 벤치마크를 이용해 솔버·난류 모델·격자 설정을 점검하는 용도이며, 주택 전체의 실시간 환기 추천을 검증하는 자료는 아니다.

## 보조 후보: 실측이 없는 193개 CFD 시뮬레이션

[Zenodo 22955315](https://zenodo.org/records/22955315)는 하나의 가구가 있는 방에서 천장 급배기구 배치만 바꾼 193개 정상상태 OpenFOAM 계산이다. 설명상 방은 8.80 × 6.10 × 3.20m이고, 케이스별 CSV에 내부 셀 좌표·온도·속도·압력과 경계 패치가 있다. 데이터 기록은 CC BY 4.0이며 압축분할 파일과 체크섬을 포함해 4,253,722,014바이트, 약 4.25GB다. [공식 API 메타데이터·파일 목록](https://zenodo.org/api/records/22955315)

API 응답과 실제 파일 목록만 확인했으며 대용량 원본은 다운로드하지 않았다. 업로더는 `Anonymous Authors`, 관련 코드 저장소 링크는 메타데이터에서 찾지 못했다. 실측 검증 자료가 함께 제공된 것으로 확인되지 않았으므로 앞의 실험 벤치마크보다 우선순위가 낮다. 시각화·대리모델·가상 센서 배치 실험에는 쓸 수 있지만, 현실 정확도를 입증하는 독립 정답으로 삼아서는 안 된다.

## 이 프로젝트에 적용할 순서

1. 실제 집의 환기 추천 로직은 UK 7 homes 또는 BAVIAQ로 시계열 처리부터 검토한다.
2. CFD는 Annex 20이나 MINIBAT 한 조건을 재현하고 실측 오차를 확인한다.
3. 그 뒤 자신의 평면도·개구부·환기장치·센서 위치를 입력하고, 집에서 모은 데이터로 다시 맞춘다. 공개 데이터의 좋은 성능이 다른 구조의 집에도 그대로 성립하지는 않는다.
