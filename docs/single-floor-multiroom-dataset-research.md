# 단층·여러 방의 CFD 및 센서 기반 유동 복원 자료 조사

확인일: 2026-11-17. 목표는 **단층 주택의 형상, 창문·문·환기 조건, 위치별 실측 유속**을 함께 확보해 CFD와 소수 센서 기반 흐름 복원을 검증하는 것이다. 논문 공개, 수치 데이터 공개, 파일 다운로드 성공을 구분했다.

## 판단

집 구조와 창문 환기 조건이 가장 가까운 후보는 **Sudirman et al.의 단층 4구역 주택 풍동 실험**이다. 공용공간·침실 2개·욕실을 나타내는 칸막이가 있고 실측 수평 유속도 있다. 그러나 원 수치 자료는 저자에게 요청하는 방식이며, 이번 조사에서 공개 다운로드를 찾지 못했다. [실험 논문](https://www.sciencedirect.com/science/article/pii/S0167610524002708), [저자 공개 원문](https://research.tue.nl/files/341825824/1-s2.0-S0167610524002708-main.pdf)

**실제로 내려받아 확인한 다실 3D 유속 자료는 Sheffield의 두 방 사이 여닫이문 실험**이다. 문 근처 작은 체적의 `x,y,z,u,v,w`를 제공한다. 다만 물을 사용하는 축소 실험이며, 문 움직임에 따른 과도 유동이다. 집 전체의 창문 환기를 검증하는 자료는 아니다. [공식 데이터](https://doi.org/10.15131/shef.data.5319547.v1), [실험 논문](https://doi.org/10.1016/j.buildenv.2017.12.026)

따라서 **단층·다실·여러 창문 상태·실내 전체 3성분 유속·즉시 공개 다운로드를 모두 만족하는 자료는 확인하지 못했다.** 자료가 존재하지 않는다는 결론이 아니라, 아래 1차 출처와 파일을 확인한 범위의 결과다.

## 후보 비교

| 후보 | 형상과 조건 | 실측 유속의 범위 | 공개·확보 상태 | 이 프로젝트의 용도 |
| --- | --- | --- | --- | --- |
| [Sudirman 2024/2025](https://doi.org/10.1016/j.jweia.2024.105907) | 단층 주택, 공용공간·침실 2개·욕실, 대향 창문, 칸막이·풍향 변화 | 한 수평면의 U/V; 수직 W 없음 | 논문 공개, 수치 자료 요청 제공 | 집 구조·자연환기에 가장 가까운 실측 검증 후보 |
| [Sheffield door PTV](https://doi.org/10.15131/shef.data.5319547.v1) | 같은 층의 방 2개, 여닫이문, 1:10 물 실험 | 문 근처 체적의 3성분 순간 유속 | CC BY 4.0; README와 MAT 3개 실제 확보 | 소수 관측점에서 **국소 3D 벡터장**을 복원하는 방법 검증 |
| [Wang & Chen 2007](https://doi.org/10.1080/10789669.2007.10390954) | 실물 크기 4구역 시설, 문·창문 개구와 기계 급기 | 63점 속력·온도, 45점 SF₆ | 공개 논문; 수치 파일 다운로드 미확인 | 다구역 CFD·농도 이동 검증의 보조 후보 |
| [Multi-room cross-ventilation 2020](https://doi.org/10.1016/j.scs.2019.101822) | 1:2 다실 챔버, 복도·문·창문, 환기 경로 3종 | 선택 지점 유속·농도, 평균과 RMS | 논문 결과 확인; 원 수치 자료 공개 여부 미확인 | 창문·문 경로에 따른 다실 환기의 보조 후보 |
| [HOMEChem](https://pmc.ncbi.nlm.nih.gov/articles/PMC7030931/) | 약 110m² 단층 주택, 침실 3개·욕실 2개 | 주로 기체·농도·환경 관측; 공간 유속장 미확인 | 가스 자료 저장소 존재; 별도 속도장 미확인 | 집 평면과 농도 수송의 참고 자료 |

여기서 속력은 `sqrt(u²+v²+w²)`인 스칼라, 3성분 유속은 방향을 포함한 벡터다. 속력·CO₂·환기량이 맞는 것과 각 방의 3D 유동 방향까지 맞는 것은 서로 다른 검증 목표다.

## 1. 가장 가까운 주택: Sudirman 단층 풍동 실험

- 실험: Sudirman, Gillmeier, van Hooff, Blocken (2024), *Wind tunnel measurements of cross-ventilation flow in a realistic building geometry: Influence of building partitions and wind direction*. [DOI](https://doi.org/10.1016/j.jweia.2024.105907)
- 후속 CFD: Sudirman et al. (2025), *Validation study of cross-ventilation in a realistic building geometry: RANS, SAS and LES*. [DOI](https://doi.org/10.1016/j.buildenv.2024.112354)

[실험 원문](https://research.tue.nl/files/341825824/1-s2.0-S0167610524002708-main.pdf) §2, Fig.2–3, §4에서 확인한 조건은 다음과 같다.

- 인도네시아 단층 주택을 단순화한 **1:40 모형**. 지붕·천장·문·내벽을 포함한다.
- 내부 4구역은 공용공간, 침실 R2/R3, 욕실이다. 침실 4개라는 뜻이 아니다.
- 마주 보는 외벽의 창문 위치·크기는 두 형상에서 동일하다. 모든 내부문은 열린 상태다.
- 실험은 **칸막이 없음·풍향 0° / 칸막이 있음·0° / 칸막이 있음·30°**의 세 구성이다. 창문별 개폐 전 조합은 아니다.
- 창 중간 높이 `z/H=0.225`, 실물 환산 1.35m의 수평면을 측정했다. 실내외 합계 측정점은 칸막이 없는 형상 102점, 있는 형상 165점이다.
- 1D-LDA를 90° 회전해 **U와 V를 순차 측정**했다. 수직 W와 전체 체적의 동시 순간장은 없다. 대칭을 이용해 그린 부분도 독립 실측점으로 중복 계산하지 않는다.

[출판사 데이터 공개 문구](https://www.sciencedirect.com/science/article/pii/S0167610524002708)는 “Data will be made available on request.”이다. 논문의 CC BY와 별개로, 수치 자료의 재배포 라이선스는 확인되지 않았다. 이번 작업에서 저자에게 연락하지 않았다.

**적합성 판단:** 사용자 집과 가까운 방 연결·창문 바람을 검증할 후보로는 우선순위가 높다. 자료를 확보하더라도 검증 범위는 주로 수평 평균 유동과 세 실험 구성이다. 임의 창문 상태나 높이별 3D 흐름까지 검증됐다고 할 수 없다. 후속 논문은 같은 형상에서도 난류 모델에 따라 실측 일치도가 달라짐을 보여준다. [후속 연구 공식 요약](https://researchportal.hw.ac.uk/en/publications/validation-study-of-cross-ventilation-in-a-realistic-building-geo/)

## 2. 실제 확보한 공개 다실 3D 자료: Sheffield door PTV

- Papakonstantis, Hathway, Brevis, *PTV and Video data underpinning “An experimental study of the flow induced by the motion of a hinged door separating two rooms”*. [공식 ORDA 저장소](https://orda.shef.ac.uk/articles/dataset/PTV_and_Video_data_underpinning_An_experimental_study_of_the_flow_induced_by_the_motion_of_a_hinged_door_separating_two_rooms_/5319547)
- 데이터 DOI: [10.15131/shef.data.5319547.v1](https://doi.org/10.15131/shef.data.5319547.v1).
- [공개 메타데이터 API](https://api.figshare.com/v2/articles/5319547)의 라이선스는 **CC BY 4.0**이다.
- 논문: Papakonstantis et al. (2018), *Building and Environment* 131, 220–230. [저자 원고](https://eprints.whiterose.ac.uk/id/eprint/126129/1/BAE-D-17-01880R1-3.pdf)

### 무엇을 측정했나

논문 §3은 0.90×0.70×0.20m 물 탱크를 두 방으로 나눈 **1:10 모형**을 설명한다. 각 방은 실물 환산 4.5×7×2m다. 문이 움직일 때 방 사이 유체 교환을 측정하며, Reynolds 수 상사를 사용하고 부력은 고려하지 않는다. 3D particle tracking velocimetry(PTV)의 관측 체적은 **Room 2 문 근처 140×140×100mm³**다. 따라서 두 방 전체에 촘촘한 3D 실측이 있는 것은 아니다. [논문 §3.1–3.3](https://eprints.whiterose.ac.uk/id/eprint/126129/1/BAE-D-17-01880R1-3.pdf)

[README](https://ndownloader.figshare.com/files/9587425)는 세 실험의 각 20시점, 모형 시간 약 0.14초 간격 데이터를 설명한다. 파일명별 문 각도·모형 시간·실물 환산 시간이 표에 있다. `x,y,z,u,v,w,velmag`를 포함한 비정렬 관측점 자료이며, 이상치 제거를 거친 **필터링된 실측**이다. 원 카메라 프레임에서 직접 나온 미가공 기록으로 표현하지 않는다.

세 실험은 동일 문 동작의 반복 자료이며, 임의 개폐 조건을 넓게 훑는 학습 데이터라고 볼 수 없다. 시간별 점군도 고정 센서 배열과 다르므로 고정 관측 위치를 흉내 내려면 별도의 샘플링·보간 규칙이 필요하다.

### 실제 파일 확인

검사 자료는 `.cache/single-floor-research/sheffield-door/`에 보관했다. 아래 파일 검사 결과는 이번 작업의 직접 관측이다.

- 전체 파일 목록: **64개 = MAT 60개 + AVI 3개 + README PDF 1개**, 총 710,817,469바이트. README는 영상 4개라고 하지만 실제 목록에는 3개다.
- 대용량 전체 묶음을 받지 않았다. 데이터 쪽 다운로드는 README와 MAT 3개, 합계 **5,874,381바이트**다. 논문 PDF는 별도로 받았다.
- 원본 파일의 게시자 MD5와 모두 일치했다. 파일별 SHA256·배열 구조·관측점 수는 `inspection.json`에 있다.

| 샘플 파일 | 실험·모형 시간 | `x,y,z,u,v,w`의 행 수 | 검사 결과 |
| --- | --- | --- | --- |
| `unstruct1690.mat` | 실험 1, 0초 | 20,627 | 유한한 3성분 유속 확인 |
| `unstruct1870.mat` | 실험 2, 0초 | 18,519 | 유한한 3성분 유속 확인 |
| `unstruct1938.mat` | 실험 3, 1.10초 | 10,094 | 유한한 3성분 유속 확인 |

실제 사용 전에 해결할 사항:

1. 샘플의 `velmag`는 **51×51×51 배열**, `x,y,z,u,v,w`는 **N×1 배열**이다. 행 단위로 결합하지 않는다. 점별 속력은 U/V/W로 다시 계산한다.
2. README에 좌표 단위·원점·축과 방 형상의 대응이 충분히 명시되지 않았다. 원 숫자의 크기만 보고 m/mm를 자동 결정하거나 모형 원점에 임의 정렬하지 않는다.
3. 모든 속도 샘플이 README의 0.4m/s 필터 한계 이내였지만, 이것이 좌표와 CFD의 정렬 완료를 뜻하지 않는다.
4. 미확보된 나머지 57개 MAT와 반복 실험별 시간표를 추가 점검해야 전체 복원 실험을 구성할 수 있다.

**적합성 판단:** 공개 실측으로 국소 3D 복원 방법을 시험하기에 유용하다. 실측의 일부 점을 입력으로 제한하고, 나머지 점에서 복원 오차를 평가할 수 있다. 다만 움직이는 문 CFD는 과도 해석·이동 경계를 요구하므로 현재의 정상상태 MINIBAT 계산에 데이터만 바꾸는 작업은 아니다. 창문 환기 주택의 대체 검증으로 사용하지 않는다.

## 3. 실물 크기 4구역: Wang & Chen 2007

[저자 공개 논문](https://engineering.purdue.edu/~yanchen/paper/2007-6.pdf), *Validation of a Coupled Multizone-CFD Program for Building Airflow and Contaminant Transport Simulations*, DOI [10.1080/10789669.2007.10390954](https://doi.org/10.1080/10789669.2007.10390954).

- 같은 층의 4구역 시험시설에서 문·창문 개구를 통한 흐름과 기계 급기를 다룬다.
- 9개 측정봉의 7개 높이, 총 **63점에서 속력과 온도**, 45점에서 SF₆를 측정했다.
- 유속 장비는 **전방향 hot-sphere**다. 방향 없는 속력 자료를 `u,v,w`로 간주하면 안 된다.
- 급기 조건 5개는 0.034, 0.053, 0.105, 0.140, 0.215m³/s이며, 형상·개구·실험 조건이 논문에 있다.

이번 조사에서는 원 수치 파일 저장소와 데이터 라이선스를 찾지 못했다. 공개 논문 그래프를 디지털화할 수는 있으나, 그 결과는 추출 오차가 있는 2차 자료로 표시해야 한다. 다구역·수직 분포·추적가스라는 장점은 있지만, 3D 벡터장 복원 정답으로 쓰기에는 관측량이 제한된다.

## 4. 복도·여러 방·창문 경로: 2020 cross-ventilation chamber

*Experimental study of airflow and pollutant dispersion in cross-ventilated multi-room buildings: Effects of source location and ventilation path*, *Sustainable Cities and Society* 52, 101822. [출판사 원문과 DOI](https://doi.org/10.1016/j.scs.2019.101822)

1:2 다실 챔버에 공용 복도와 양측 공간을 두고, wind wall로 외부 바람을 만든 실험이다. 창문·문을 이용한 **환기 경로 3종**, 발생원 위치 변화를 다루며 선택 지점의 유속과 추적가스 농도를 측정했다. 집의 창문에서 유입된 흐름이 다른 방까지 가는 문제와 잘 맞는다.

그러나 이번 조사에서는 기계 판독 가능한 수치 파일을 찾지 못했고, 데이터 제공 방식과 라이선스도 확정하지 못했다. 논문이 “database”라고 부른다는 이유로 공개 다운로드 자료로 분류하지 않는다. 관측이 일부 지점이므로 집 전체 순간 3D 유동 정답이 있다는 뜻도 아니다.

## 5. 집 모양은 가까우나 유속 자료가 부족한 HOMEChem

[HOMEChem 실험 소개](https://pmc.ncbi.nlm.nih.gov/articles/PMC7030931/)의 주택은 약 110m², 단층, 침실 3개·욕실 2개다. [후속 CFD 연구](https://pmc.ncbi.nlm.nih.gov/articles/PMC9814873/)도 같은 주택을 다룬다. 사용자 집의 형태를 참고하기 좋지만, 이번 확인 범위에서 방별 위치의 3성분 유속 자료는 찾지 못했다.

[OSF 가스 자료](https://osf.io/ykj27/)와 관련 내용은 기존 `multiroom-dataset-research.md`에 기록되어 있다. 농도·화학 관측을 유속장으로 재명명하지 않는다. [2021년 연구](https://pubs.rsc.org/en/content/articlehtml/2021/em/d1em00087j)의 해당 조리 실험은 창문이 닫혀 있고 공조 재순환을 사용했다. HOMEChem 전체 실험이 같은 창문 상태였다고 일반화하지 않는다.

## 확인했지만 주 후보에서 제외한 자료

- [Two-layered cross-ventilation PIV/HWA](https://pmc.ncbi.nlm.nih.gov/articles/PMC10749246/): [Mendeley 자료](https://doi.org/10.17632/bmf5kf273b.1)가 있고 시간별 PIV·HWA와 통계량을 설명하지만 **층간 개구를 가진 2층 모형**이다. 단층 요구와 맞지 않는다. 이번에는 원 파일·라이선스를 직접 검사하지 않았다.
- [Cross-ventilation of a generic building with various configurations of external and internal openings](https://doi.org/10.1016/j.buildenv.2021.108447): 여러 개구·칸막이를 바꾸는 CFD 연구다. 여러 시뮬레이션 조건을 그대로 각 조건의 독립 실측 정답으로 취급하지 않는다.
- [CEDVAL 공식 자료 안내](https://www.mi.uni-hamburg.de/en/arbeitsgruppen/windkanallabor/data-sets.html) 및 [AIJ Case A 공개 기록](https://zenodo.org/records/15050148): 실외 건물 주변 유동 검증에 유용하지만, 이번 단층 다실 실내 관측을 대신하지 않는다.
- [Lo & Novoselac 2012](https://doi.org/10.1016/j.buildenv.2012.06.009): 실제 다구역 건물의 외부 바람·외벽 압력·작은 창문 통과 유량·추적가스 실측을 다룬다. 전체 실내 3D 벡터장과 즉시 다운로드 가능한 수치 묶음은 확인하지 못했다.

## 권장 경로와 검증 범위

아래는 자료의 특성에 근거한 **프로젝트 설계 제안**이며, 아직 실행하거나 성능을 입증한 결과가 아니다.

1. **현재 MINIBAT 검증은 유지한다.** 이미 확보한 3성분 실측과 CFD의 점별 비교를 완성하는 용도다. 단일 시험실이라는 범위를 유지한다.
2. **다실 자연환기 형상의 우선 후보는 Sudirman으로 둔다.** 단층·침실·내부문·대향 창문이 있어 목표와 가깝다. 단, 수치 자료를 확보하기 전에는 자동 검증용 데이터셋으로 채택했다고 표현하지 않는다.
3. **다운로드 가능한 다실 복원 실험은 Sheffield의 문 주변으로 한정한다.** 좌표·단위·시간 정렬을 확인한 후 소수 관측 입력에서 국소 3D 유속을 복원한다. 이동 경계 CFD의 추가 비용을 포함해 별도 단계로 다룬다.
4. **사용자 집에는 별도의 단층 모델과 측정이 필요하다.** 공개 자료에서 통과한 방법을 집에 적용해도 새로운 형상·창문·가구·외부 바람에 대한 오차는 남는다. 집에서는 고정 센서와 이동 측정 지점을 분리해 실제 예측 성능을 다시 평가해야 한다.

복원 검증은 다음을 구분한다.

- **센서 입력점과 평가점을 분리:** 입력 센서에서 값이 맞는 것은 다른 위치의 복원 성능이 아니다. 공간 영역을 묶어서 숨기는 평가도 수행한다.
- **시각·반복 실험·운전 조건을 분리:** 같은 순간장의 가까운 점을 무작위로 나눈 결과와, 새로운 창문 상태·풍향에서의 결과를 별도로 보고한다.
- **실측 평가와 CFD 보간 평가를 분리:** CFD만으로 만든 전체장과 맞는 것은 CFD 대리모델의 정확도다. 물리 현실성은 보정에 쓰지 않은 실제 측정점으로 평가한다.
- **관측 범위를 넘는 주장을 피함:** Sheffield 문 주변 체적의 성공은 집 전체 검증이 아니며, Sudirman 한 수평면의 성공은 수직 흐름까지 검증한 것이 아니다.
- **CO₂와 속도는 다른 관측:** CO₂는 발생원·시간 이력과 함께 수송 검증에 쓰고, 방향 복원은 측정된 속도 성분 범위에서 판단한다.

이번 조사에서는 CFD 실행·새 학습모델 구현·저자 연락을 수행하지 않았다. 새로 확인한 다운로드 자료는 Sheffield의 일부 샘플이며, 형상 정렬·전체 자료 검사·독립 복원 성능 평가는 후속 작업이다.
