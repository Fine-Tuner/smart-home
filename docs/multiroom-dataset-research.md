# 여러 방이 있는 주택의 공개 실측 데이터 조사

확인일: 2026-11-17. 목표는 **방·문·복도로 연결된 주택의 계산 결과를 같은 건물의 공개 실측과 비교**하는 것이다. 단일 시험실 MINIBAT를 여러 방 주택의 검증 자료로 간주하지 않는다. 공개된 모델 파일, 관측 자료, 논문에 그려진 결과를 구분했다.

## 선정 자료: Fraunhofer IBP Twin Houses, IEA EBC Annex 71

[Fraunhofer 공식 프로젝트](https://www.ibp.fraunhofer.de/en/projects-references/bes_model_validation_validation_datasets_from_the_fraunhofer_ibp_twin_houses.html)는 주거 평면을 가진 두 시험주택에서 제어된 난방·환기·재실·습기 조건으로 실험했다고 설명한다. 형상, 구성재, 설비, 기상, 합성 재실자의 열·습기 발생과 문·창문 개폐 상태, 실측 온도와 환기 관련 자료를 함께 제공한다. 따라서 여러 방을 연결하는 모델을 만들기 위한 첫 후보로 적합하다. 단, **합성 재실자는 실제 주택에서 장치로 재현한 부하이며, 실측 데이터 전체가 합성 시뮬레이션이라는 뜻이 아니다.**

- 자료: Kersken, Matthias; Strachan, Paul (2020), *Twin House Experiment IEA EBC Annex 71 Validation of Building Energy Simulation Tools — Specifications and dataset*, [DOI 10.24406/fordatis/76.2](https://doi.org/10.24406/fordatis/76.2).
- [저장소 v2](https://fordatis.fraunhofer.de/handle/fordatis/161.2): 2018/19년 겨울 실험. 핵심 실험 사양 PDF, 추가 도면·기술자료 ZIP, Main/Extended 측정 XLSX ZIP을 공개한다. Main은 45.18 MB, Extended는 52.42 MB, 추가 문서는 305.94 MB로 표시된다.
- [전체 메타데이터](https://fordatis.fraunhofer.de/handle/fordatis/161.2?locale=en&mode=full)의 `dc.rights.uri`는 **CC BY-SA 4.0**이다. [공식 라이선스](https://creativecommons.org/licenses/by-sa/4.0/)는 출처·라이선스·변경 표시를 요구하며, 재배포하는 가공 자료에 동일 조건을 적용한다. 연구용으로만 제한된 자료는 아니다.
- 같은 메타데이터의 `fordatis.rawdata=false`를 보존한다. 이 저장소의 XLSX를 **공개 측정 자료**라고 부르며 원시 계측 로그라고 단정하지 않는다.

Extended 측정 ZIP과 추가 문서 ZIP을 실제로 확보했고, O5 주택의 SF₆·CO₂ 농도 XLSX를 확인했다. 따라서 이번 후속 구현은 이 자료로 진행한다. 공식 소개가 곧 모든 방의 3성분 유속을 제공한다는 뜻은 아니며, 도면이 있는 것만으로 CFD 경계조건이 모두 확정됐다고 보지 않는다.

### 실제 파일 검사와 해석상 주의점

근거는 [핵심 실험 사양](https://fordatis.fraunhofer.de/bitstream/fordatis/161.2/2/01_Experimental%20specification%20BESmodVAL_annex71_final_v1_0.pdf) §3.1, §3.8, §3.15.4–6, §4.6, §4.9, §5.3과 다운로드한 `CONCENTRATION_10Min.xlsx`, `Measurement Channel List.xlsx`이다.

- 농도 파일은 13,387개 시간 행과 12개 농도 열이다. kitchen, living_010, living_110, Child1, dining, SupplyAir마다 두 가스를 제공한다. `living_010`과 `living_110`은 같은 방의 다른 높이이며 별도 방으로 세면 안 된다.
- 파일 시간 범위는 2019-03-18 18:10~06-19 17:10, 간격은 모두 600초다. **전 자료는 고정 CET(동절기 UTC+1)**이다. 유럽 일광절약시간 전환을 적용하면 잘못 정렬된다.
- SF₆는 3월 28일 00:00부터 수치가 있고 앞부분은 `NA`다. 채널별 추가 누락도 다르다. 공급 공기 CO₂ 누락은 248행이다. `NA`를 0으로 바꾸면 안 된다.
- 실험 사양은 CO₂의 인체 모사 발생을 사용하지 않았다고 설명한다. CO₂는 Child1, SF₆는 living에 주입하는 추적가스다. CO₂ 주입 켜짐 신호는 있지만 SF₆에는 동일한 신호가 없다. 켜짐 신호를 주입 질량유량으로 취급하지 않는다.
- 환기 풍량은 **20°C, 1013.25hPa의 표준 체적 유량**이다. 사양이 지정한 질량 변환 밀도는 1.204kg/m³다. 건물 고도는 680m이므로 실제 실내 체적 유량과 같다고 가정하면 오차가 생긴다.
- 사양 Table12의 모델링 공기 구역은 Ground 164.00m³(거실·복도·욕실·식당·현관), Kitchen 19.34m³, Sleeping 29.09m³, Attic 151.72m³(아이방2개·계단), 총 364.15m³다. 이는 **여러 실제 방을 묶은 공기 구역**이지 네 개 방이라는 뜻이 아니다.
- 문 상태는 채널마다 확인한다. 채널 목록은 주방 문에 0=닫힘, 1=열림을 명시하지만 `o5_attic_door_pos`의 대응표는 이번 확인 자료에서 찾지 못했다. §4.6은 User-3의 다락 연결문이 열렸다고 명시하고 Table17은 이 구간을 4월 25일 10:30까지로 제시한다. 따라서 3월 말~4월을 임의로 “다락 연결문이 닫힌 구간”이라 표기할 수 없다. 뒤의 신호 전환과 계획표 차이는 구현 가정·민감도 대상으로 남긴다.
- O5 `full1_10min` 입력 파일에는 첫 시각 3월 18일 18:10이 두 번 등장하고 값도 다르다. 병합 전에 중복 시각을 찾아 처리 규칙을 기록해야 한다.
- 마지막 6월 18일 07:00~19일의 침기 시험은 일반 운전과 다르다. 기계 환기를 끄고 외기 입출구를 막았으며 모든 문·연결문을 열고 혼합 팬을 추가했다. 일반 추적가스 구간과 동일한 경계조건으로 계산하지 않는다.

출발점은 조건이 명확한 주입 후 농도 감쇠 구간의 다구역 모델이다. 방 안의 3D 농도·속도 분포 정확도는 별도 검증 대상으로 남긴다. 정확한 관측 초기조건을 사용한 감쇠 예측, 실측 유량 입력 사용 여부, 보정 여부를 결과에 명시한다.

## 다른 후보와 확보 상태

| 자료 | 여러 방 주택과 실측 | 공개 범위 / 이번 판단 |
| --- | --- | --- |
| NIST Reston townhouse, NISTIR 7035 | 3층·침실 4개·욕실 4개 주택, 10개 실내 위치 SF₆ 농도, 11개 방출 실험 | 보고서의 평면·조건·실측 곡선·통계는 공개. 기계 판독 가능한 원 농도 시계열 다운로드는 이번 조사에서 확인하지 못함 |
| NIST Case 19, MH / NZERTF | 실제 주택의 추적가스 감쇠 시험과 모델의 환기율 비교 | CONTAM 입력·기상·온도 파일 묶음 확보. 농도 관측 시계열과 구분해야 함 |
| NZERTF 장기 데이터, Year 1/2 | 단독주택, 실내 온습도·설비·기상·가상 재실 일정 | 공식 공개 데이터이나 해당 2013–2016 자료가 CO₂/SF₆ 시계열을 포함한다고 확인되지 않음 |
| CASA 2022 / NZERTF | 다층 시험주택, 여러 위치 CO₂와 일일 SF₆, 제어된 실험 | 논문에서 실험을 확인. 전체 가스 관측·조건 파일을 즉시 내려받을 수 있는 완전한 묶음은 미확보 |
| HOMEChem 2018 | 방이 여러 개 있는 시험주택, 실내외 가스 관측 | OSF 공개 merge 파일 목록은 확인. 방별 독립 농도 채널과 라이선스가 불충분하여 첫 주택 검증 자료로 확정하지 않음 |
| IEA EBC Annex 23 | 다구역 흐름 검증 사례, 시험주택과 사무동 포함 | 보고서·부록 공개. 부록은 평가 데이터를 저자에게서 얻도록 안내하여 즉시 사용 가능한 자료와 구분 |

### NIST Reston townhouse

[NISTIR 7035 공식 원문](https://nvlpubs.nist.gov/nistpubs/Legacy/IR/nistir7035.pdf), Emmerich et al. (2003), *Comparison of Measured and Predicted Tracer Gas Concentrations in a Townhouse*. 약 400m³ 주택의 한 방에 SF₆ 1,500mL를 짧게 방출하고 10개 실내 위치를 측정했다. 방출 위치·공조 팬 작동 조건·실내외 환경을 달리했다. 평면, HVAC 풍량, 누설 특성, 각 실험의 조건표를 포함한다. 이는 **다구역 평균 농도와 이동** 검증이며 방 안의 상세 3D 속도장을 검증하는 자료가 아니다. 보고서 내 농도 곡선을 디지털화한다면 원 관측 시계열과 구분하고 추가 추출 오차를 기록해야 한다.

### NIST Case 19: 실제 입력 파일 확보

[공식 사례 페이지](https://www.nist.gov/el/beed/nist-multizone-modeling/case-studies/case-19)는 Ng et al. (2019), [NIST TN 2046](https://doi.org/10.6028/NIST.TN.2046), *Estimating real-time infiltration for use in residential ventilation control*의 파일을 제공한다. [공개 ZIP](https://www.nist.gov/document/casestudy19data)을 다운로드해 구조를 확인했다.

- 임시 보존: `.cache/multiroom-research/nist-case19.zip`.
- 크기 1,523,294바이트, SHA256 `3d8cec255ca7081ac319de65e81078128ca51200ebff7f565b2deb5169b22384`.
- 97개 ZIP 항목: `.prj` 40개, `.wth` 28개, `.cvf` 22개, 폴더 6개, README 1개.
- README는 Manufactured House 실험을 보고서 Table 7, NZERTF 실험을 Table 8에 연결한다. 그 외 Table 9/10용 연간 기상 비교 모델도 있다.
- 확인한 `.cvf`는 구역별 온도 입력, `.wth`는 기상 입력이다. 이 파일들을 실측 SF₆ 농도라고 재명명하면 안 된다. 이 자료는 재현 가능한 다구역 흐름망·경계조건과 보고서에 제시된 환기율을 비교할 때 유용하다.

[NIST 사용 조건](https://www.nist.gov/open/license)은 NIST 직원이 만든 비-SRD 데이터와 소프트웨어에 대해 출처·변경 표시와 배포 조건을 설명한다. 외부 저자 자료의 권리는 별도일 수 있으므로 NIST 사이트의 모든 콘텐츠를 무조건 같은 라이선스로 재배포하지 않는다.

### NZERTF 장기 자료와 CASA는 다른 기간이다

[공식 NZERTF 데이터 페이지](https://pages.nist.gov/netzero/data.html)는 분 단위의 약 400개 계측 채널과 계측 위치·단위 메타데이터를 제공한다. [Year 2 공식 카탈로그](https://catalog.data.gov/dataset/net-zero-energy-residential-test-facility-instrumented-data-year-2)는 2015-02-01부터 2016-01-31까지의 온습도·기상·설비·가상 재실 일정 등을 설명한다. 반면 [NIST 사업 설명](https://www.nist.gov/programs-projects/measuring-performance-net-zero-energy-homes)은 CO₂ 주입·샘플링 체계가 FY2019에 설치됐다고 설명한다. 따라서 오래된 에너지 데이터셋을 후대의 추적가스 자료로 혼동하면 안 된다.

[CASA 논문 NIST 원문](https://tsapps.nist.gov/publication/get_pdf.cfm?pub_id=957915), DOI [10.1039/D4EM00209A](https://doi.org/10.1039/D4EM00209A)는 2022-02-22~04-14의 1,100m³ 시험주택 실험을 기술한다. 기계 환기와 층별 가스 샘플링, 일일 SF₆ 감쇠, 합성 재실 CO₂를 포함한다. 그러나 [NIST CASA Data 페이지](https://www.nist.gov/el/beed/chemical-assessment-surfaces-and-air-casa-study/data)는 변수 이름만 나열하고, 이번에 읽은 HTML에는 해당 파일 링크가 없었다.

논문의 [OSF hymek](https://osf.io/hymek/) 자료는 [공개 API](https://api.osf.io/v2/nodes/hymek/)상 smoke-VOC 후속 연구 프로젝트다. API에서 `Data_folder.zip` 230,214,272바이트와 게시자 SHA256 `2abe7a265ecd3cf58478b69fdb26245772d1c9577a83077c54b24ab4b150ffac`를 확인했지만 다운로드 확인은 완료하지 못했다. `node_license`도 null이다. 논문의 CC BY-NC 3.0을 데이터 ZIP에 자동 적용하지 않는다.

### HOMEChem

[저자 논문](https://escholarship.org/content/qt9866k4f2/qt9866k4f2.pdf), *Spatial and temporal scales of variability for indoor air constituents*는 [OSF ykj27](https://osf.io/ykj27/)을 데이터 경로로 제시한다. [공개 API 파일 목록](https://api.osf.io/v2/nodes/ykj27/files/osfstorage/)에서 1/5/60분 실내 가스 merge, 실외 merge, README PDF를 확인했다. 최상위 [HOMEChem Data 프로젝트](https://api.osf.io/v2/nodes/nsgzt/)와 해당 하위 프로젝트 모두 `node_license=null`이다. 관측이 존재한다는 사실과 여러 방을 동시에 검증하는 데 충분하다는 판단은 별개다. 파일 본문과 위치별 계측 조건을 확인하기 전 첫 비교 기준으로 채택하지 않는다.

### Annex 23

[공식 평가 보고서](https://www.iea-ebc.org/Data/publications/EBC_Annex_23_evaluation_of_comis.pdf)는 여러 건물의 다구역 흐름 검증을 다룬다. 예를 들어 LESO는 주택이 아닌 사무동이다. [공식 부록](https://www.iea-ebc.org/Data/publications/EBC_Annex_23_evaluation_of_comis_appendices.pdf)의 자료 입수 안내는 평가 데이터를 저자에게서 얻도록 적고 있다. 보고서가 공개됐다는 이유로 원 시계열까지 다운로드 가능하다고 표기하지 않는다.

## 구현에 적용할 구분

1. **다구역 모델:** 각 방의 평균 농도·온도와 문·환기 경로의 교환을 계산한다. 주택 실측에 맞춰 비교할 첫 단계가 될 수 있다.
2. **3D CFD:** 방 안과 문 주변의 속도·온도·농도 분포를 계산한다. 구역 평균 실측과 비교할 수는 있지만 그 비교만으로 전체 3D 분포가 검증되지는 않는다.
3. **보정과 검증:** 실측으로 계수를 맞춘 기간을 동일한 계수의 독립 평가 기간과 분리한다. 유량을 실측 환기율로 지정했다면 그 환기율 자체를 모델의 독립 예측 성공으로 보고하지 않는다.
4. **자료 확보와 검증 완료:** 다운로드, 입력 구성, 계산 실행, 실측 오차 평가, 민감도·독립 조건 확인을 각각 구분해 기록한다.

이번 검색은 위 공식 저장소와 논문에 대한 확인 결과이며, 공개 자료가 세계 어디에도 더 없다는 의미는 아니다. 실제 파일 검사와 선택한 비교 실험의 조건은 후속 실행 사양에 기록한다.
