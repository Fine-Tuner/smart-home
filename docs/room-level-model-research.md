# 방 단위 모델 관련 연구 조사

확인일: 2026-11-18. 방마다 센서 하나를 두고 그 값이 방을 대표한다고 보는 방 단위 모델(다구역 질량수지·RC 열회로 grey-box)을 센서 데이터로 학습하는 연구를 조사했다. [Twin House grey-box](twinhouse-greybox-results.md) 작업의 다음 방향을 정하기 위한 자료다.

**확인 수준:** 서지 정보와 초록은 웹 검색으로 확인했다. 본문은 읽지 않았으므로 방법·수치의 세부는 원문으로 다시 확인해야 한다. 저자나 최종 게재처를 확인하지 못한 항목은 표시했다.

## 신뢰성 기준

1. 동료심사를 거친 주요 저널인가 (Energy and Buildings, Building and Environment, Applied Energy, Annual Reviews in Control 등). 학회 논문과 프리프린트는 한 단계 낮게 본다.
2. 실제 건물 데이터로 검증했는가. 시뮬레이션이나 합성 데이터만으로 검증한 연구는 구분한다.
3. 여러 연구를 정리한 리뷰인가.

## 1. 먼저 읽을 것: 최근 + 동료심사 + 실측

### 공기(CO₂)

| 연구 | 게재 | 내용 | 이 프로젝트와의 관계 |
| --- | --- | --- | --- |
| [Multizone representation of time-varying airflows in naturally ventilated dwellings: Occupant-generated CO₂ approach](https://www.sciencedirect.com/science/article/abs/pii/S0378778824001543) | Energy and Buildings, 2024 | 재실자 CO₂를 추적가스로 쓰고 Kalman 필터와 공기 흐름 패턴 탐색으로 주택의 방 사이 흐름을 시간에 따라 추정한다. 재실 인원도 추정한다. 통제된 다실 환경에서 검증한 뒤 실제 주택에 적용했다. | 가장 가깝다. 실제 집에서 사람이 추적가스 역할을 하는 구조. **저자 미확인** |
| [Bulińska & Buliński, Determination of the Interzonal Airflows in Naturally Ventilated Dwellings Based on Concentration Measurements of the Metabolic Carbon Dioxide](https://www.mdpi.com/1996-1073/16/1/95) | Energies 16(1):95, 2022 | 방마다 CO₂ 센서 1개로 방 사이 유량을 역추정해 4실·6실 아파트에 적용했다. 환기 불량과 배기 덕트 역류를 찾았다. | 방마다 센서 1개라는 전제가 같다. 방 사이 흐름을 한 방향으로 가정한다. |

### 온도(공조)

| 연구 | 게재 | 내용 | 이 프로젝트와의 관계 |
| --- | --- | --- | --- |
| [Vallianos, Athienitis, Delcroix, Automatic generation of multi-zone RC models using smart thermostat data from homes](https://www.sciencedirect.com/science/article/abs/pii/S0378778822007423) | Energy and Buildings, 2022 (DOI 10.1016/j.enbuild.2022.112571) | 스마트 온도조절기 데이터로 주택의 다실 RC 모델을 자동 생성하고 실내 온도를 24시간 앞까지 예측한다. | 가정집 공조 학습에 가장 직접적이다. |

### 학습 방법과 함정

| 연구 | 게재 | 내용 | 이 프로젝트와의 관계 |
| --- | --- | --- | --- |
| [Serasinghe, Long, Clark, Parameter identification methods for low-order gray box building energy models: A critical review](https://research-hub.nrel.gov/en/publications/parameter-identification-methods-for-low-order-gray-box-building-/) ([OSTI](https://www.osti.gov/pages/biblio/2405068-parameter-identification-methods-low-order-gray-box-building-energy-models-critical-review)) | Energy and Buildings 311, 114123, 2024 | grey-box 계수의 초기화와 최종 추정 방법을 정리한 리뷰. NREL 참여. | `fit()` 같은 계수 추정 설계를 점검하는 기준. |
| [Preventing parasitic learning in online identification of building RC](https://publikationen.bibliothek.kit.edu/1000195916/187086946) | Energy and Buildings 369, 117997, 2026, KIT AIFB, 오픈액세스 | 측정하지 않은 열원이 온라인 학습 중 RC 계수로 흡수돼 계수가 편향되는 문제와, 모델 신뢰 지표를 제안한다. | Twin House 3월 주입 구간이 계수를 왜곡한 것과 같은 문제. 주기적 재학습과 요리·재실 발생원 처리에서 대비해야 한다. 최근 논문이라 독립 재확인은 아직 없다. |

### grey-box + 신경망

| 연구 | 게재 | 내용 | 이 프로젝트와의 관계 |
| --- | --- | --- | --- |
| [Drgoňa, Tuor, Chandan, Vrabie, Physics-constrained Deep Learning of Multi-zone Building Thermal Dynamics](https://arxiv.org/abs/2011.05987) ([PNNL](https://www.pnnl.gov/publications/physics-constrained-deep-learning-multi-zone-building-thermal-dynamics)) | Energy and Buildings 243, 110992, 2021 | 물리 제약을 넣은 순환 신경망. 실제 사무실 20개 구역에서 약 10일 데이터로 학습했다. | grey-box에 NN을 붙일 때의 참고. 주택이 아닌 사무실. |

## 2. 최신이지만 아직 검증 단계

| 연구 | 게재 | 내용 | 주의 |
| --- | --- | --- | --- |
| [Wang, Stoter, Verhoosel, Cortes Garcia, Data-driven moving-window Bayesian inference for transient CO₂–temperature network models of buildings](https://arxiv.org/pdf/2605.10562) | arXiv 2605.10562, 2026-05 | CO₂·온도를 함께 다루는 다구역 네트워크에서 열 계수·공기 흐름·재실을 이동 창 Bayesian 추론으로 계속 갱신한다. | 전체 구상(CO₂+온도, 주기적 갱신)에 가장 가깝다. 동료심사 전이며 합성 데이터와 축소 실험으로만 검증했다. |
| [Relative Evaluation Approach for Cross-Room Exposure in a Detached House Using a Measurement-Informed Multizone Model](https://doi.org/10.3390/buildings16030583) | Buildings 16(3):583, 2026 | 단독주택에서 CO₂ 시계열로 방 사이 유량을 추정하고 에어로졸 손실률도 추정한다. | 요리 미세먼지 처리(침착 손실 항)에 참고. |
| [Di Natale, Svetozarevic, Heer, Jones, Physically Consistent Neural Networks for building thermal modeling: theory and analysis](https://arxiv.org/abs/2112.03212) | arXiv 2112.03212 (Applied Energy 제출) | 선형 물리 모듈과 신경망을 병렬로 둔다. 3일 예측에서 RC 모델보다 최대 40% 정확하다고 보고한다. | **최종 게재처 미확인.** 다구역 확장은 [arXiv 2212.12380](https://ar5iv.labs.arxiv.org/html/2212.12380). |

## 3. 오래됐지만 표준 문헌

| 연구 | 게재 | 쓰임 |
| --- | --- | --- |
| [Bacher & Madsen, Identifying suitable models for the heat dynamics of buildings](https://orbit.dtu.dk/en/publications/identifying-suitable-models-for-the-heat-dynamics-of-buildings/) | Energy and Buildings 43(7):1511–1522, 2011 | grey-box 모델 복잡도를 우도비 검정으로 고르는 절차. 계수를 몇 개 둘지 정하는 기준. |
| [NIST CONTAM](https://www.nist.gov/el/beed/nist-multizone-modeling/software/contam/contam-documentation) | NIST 사용자 안내서 v3.4 | 다구역 공기·오염물질 모델의 표준 도구. |
| [Drgoňa et al., All you need to know about model predictive control for buildings](https://www.doi.org/10.1016/J.ARCONTROL.2020.09.001) | Annual Reviews in Control, 2020 | 학습한 모델을 실제 제어(MPC)에 쓰는 방법 리뷰. |
| [Ebadat et al., 2013](https://people.kth.se/~kallej/papers/occ_buildsys13.pdf), [2015 다실 적응형 grey-box](https://damianov.folk.ntnu.no/Publications/Ebadat%20et%20al.%20-%202015%20-%20Multi-room%20occupancy%20estimation%20through%20adaptive%20gray-box%20models.pdf) | BuildSys 2013, CDC 2015 등 | 재실자를 모르는 입력으로 두고 CO₂로 역추정. 문 열림 이벤트를 입력으로 넣는 확장. |
| [Frahm et al., Multi-zone grey-box thermal building identification with real occupants](https://researchr.org/publication/FrahmMKMMH22) | BuildSys 2022 (학회) | 실제 재실자가 있는 건물의 다구역 grey-box 식별. |

## 확인된 빈 곳

- **실제 주택에서 방마다 센서를 두고 다실 grey-box를 검증한 2024–2025년 동료심사 연구는 검색 범위에서 찾지 못했다.** 대규모 스마트 온도조절기 연구([6만 가구 열 모델링](https://structurae.net/fr/litterature/article-de-revue/thermal-modeling-for-control-applications-of-60-000-homes-in-north-america-using-smart-thermostat-data))는 있으나 본문·게재 정보를 확인하지 못했다.
- "센서 하나가 방을 대표한다"는 가정을 주택에서 체계적으로 검증한 연구도 드물다. [Strathclyde 2025 주택 센서 배치 연구](https://strathprints.strath.ac.uk/id/eprint/93297)가 가장 가깝다.
- 조사는 영어 검색 위주다. 한국 주택(아파트 평면, 시스템 에어컨)을 다룬 연구는 별도로 찾아야 한다.

## 읽는 순서 제안

1. 2024 Energy and Buildings 재실자 CO₂ 다구역 논문 — 실제 집에서 사람을 추적가스로 쓰는 방법
2. Bulińska & Buliński 2022 — 방마다 센서 1개로 방 사이 유량 역추정
3. Vallianos et al. 2022 — 온도 쪽, 주택 다실 RC 자동 생성
4. Serasinghe et al. 2024 리뷰 — 계수 추정 방법 점검
5. KIT 2026 — 주기적 재학습에서 발생원이 계수를 오염시키는 문제
6. Wang et al. 2026 프리프린트 — CO₂·온도·재실을 함께 갱신하는 전체 구조
