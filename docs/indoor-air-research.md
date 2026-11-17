# 집 안 환기·공기질 시스템 조사

확인일: 2026-11-17. 공식 문서와 제조사 자료를 확인했다. 아래의 최소 구성과 운영 순서는 설계 제안이며, 구매 목록이나 검증된 집별 환기 처방은 아니다.

## 최소 구성 제안

침실과 주로 생활하는 공간 두 곳에서 CO₂·온도·상대습도를 동시에 기록하고, PM2.5 센서 한 대를 주요 오염이 발생하는 공간부터 사용한다. 창문·방문 개폐, 선풍기 위치·방향·단계, 환기장치 설정, 재실 인원은 함께 기록한다. 처음에는 일부를 수동 입력해도 된다. 방을 옮겨 측정하는 센서는 위치 변경 시각을 반드시 남긴다.

| 측정·연동 | 공식 지원 확인 | 설계상 주의점 |
| --- | --- | --- |
| 실제 CO₂ + 온습도 | ESPHome의 [SCD4x 구성요소](https://esphome.io/components/sensor/scd4x/) | 케이스와 주변 전자부품의 발열 때문에 온도 오프셋 확인 필요. 자동 보정은 제조사 운용 조건을 확인한다. |
| PM2.5 등 입자 | ESPHome의 [SPS30](https://esphome.io/components/sensor/sps30/), [SEN5x](https://esphome.io/components/sensor/sen5x/) | 해당 구성요소는 I²C 연결을 지원한다. 모델별 측정 항목을 확인한다. SEN5x를 CO₂ 센서로 간주하지 않는다. |
| 창문 개폐 | ESPHome의 [GPIO Binary Sensor](https://esphome.io/components/binary_sensor/gpio/) | 접점은 열림·닫힘만 알려준다. 열린 각도나 면적까지 자동으로 알 수 있는 것은 아니다. |
| 중앙 수집 | [Home Assistant ESPHome 통합](https://www.home-assistant.io/integrations/esphome/) | native API로 직접 연결할 수 있어 MQTT를 필수로 추가할 필요가 없다. |

SCD41은 실제 CO₂를 측정하는 photoacoustic NDIR 방식이다. 제품 설명의 `CO₂eq`/`eCO₂`를 실제 CO₂와 혼동하지 않아야 한다. 예를 들어 SGP30은 VOC 및 CO₂eq 제품으로 분류된다. [Sensirion SCD41](https://sensirion.com/products/catalog/SCD41), [Sensirion SGP30](https://sensirion.com/products/catalog/SGP30)

## 기록과 대시보드

Home Assistant의 History는 Recorder 데이터로 상태 변화를 보여 준다. 기본 상세 기록 보존은 10일이며, 대상 조건을 충족하는 센서는 시간 단위 장기 통계도 보관한다. `purge_keep_days`를 늘리면 상세 이력을 더 오래 보관할 수 있다. [Home Assistant History](https://www.home-assistant.io/integrations/history/)

따라서 초기 설계에서는 Home Assistant의 기본 저장·차트를 사용하고, 수 주간 실험을 하려면 상세 기록 보존 기간을 조정하는 편이 단순하다. 장기 통계만으로는 짧은 환기 실험의 변화가 희석될 수 있으므로 원본 시계열 보존을 우선한다. 별도 InfluxDB/Grafana는 장기간 고해상도 분석 요구가 생길 때 검토한다.

## 바깥 날씨와 공기질

Open-Meteo Weather API는 온도·상대습도·이슬점·강수·풍속·풍향 등을 제공한다. 현재 날씨 역시 모델 자료에 기반하며, 풍속·풍향의 대표 기준 높이는 지상 10m이다. [Weather API 문서](https://open-meteo.com/en/docs)

Air Quality API는 CAMS 예측을 제공한다. 유럽 대기질 예보의 격자는 약 11km, 시간 간격은 1시간이며, 전 지구 대기 조성 예보는 약 45km 격자·3시간 간격이다. 자료 사용 시 Open-Meteo와 CAMS 출처 표기도 필요하다. [Air Quality API 문서](https://open-meteo.com/en/docs/air-quality-api)

설계상 의미: 외부 PM 예보는 환기 판단의 보조 근거다. 창문 바로 앞 도로·공사·이웃 배출원은 따로 확인해야 한다. 날씨 API의 풍향을 집 안 공기 흐름으로 표시해서는 안 된다. 외부 실측 센서의 필요성은 지역과 창문 주변 환경을 본 뒤 결정한다.

상대습도는 온도에 따라 달라지므로 실내외 상대습도 숫자만 비교해서 건조 효과를 판단하면 안 된다. 이슬점은 공기 중 수분의 정도를 나타내는 데 유용하다. 설계에서는 온습도로 계산한 습공기비나 이슬점을 비교하고, 환기 후 실내 온도 변화도 고려한다. [미국 기상청: 상대습도와 이슬점](https://www.weather.gov/arx/why_dewpoint_vs_humidity)

## 측정값의 해석

CO₂는 재실 공간의 환기 상태를 파악하는 지표지만 모든 오염물질의 안전을 보증하지 않는다. 순간값 하나보다 재실 인원, 창문 상태, 시간에 따른 추세를 함께 보아야 한다. HSE는 대표 위치를 시험하고, 사람의 직접 호흡·창문·문·급기구의 국소 영향을 피하도록 설명한다. [HSE CO₂ 모니터 사용 안내](https://www.hse.gov.uk/ventilation/using-co2-monitors.htm)

EPA는 오염원 관리, 깨끗한 외기 도입, 여과를 서로 보완하는 방법으로 설명한다. 가정용 입자 필터의 제거 대상과 가스 제거 성능은 다르다. PM 감소만으로 환기가 충분하다고 판단해서는 안 된다. [EPA 실내 공기질 개선](https://www.epa.gov/indoor-air-quality-iaq/improving-indoor-air-quality), [EPA 가정용 공기청정기 안내](https://www.epa.gov/indoor-air-quality-iaq/guide-air-cleaners-home)

## 화면과 실험에 대한 설계 제안

- 먼저 평면도 위에 방별 측정값, 센서 위치, 창문 상태, 마지막 갱신 시각을 표시한다. 서로 다른 오염 항목은 별도 레이어로 보여 준다. Home Assistant의 [Picture elements 카드](https://www.home-assistant.io/dashboards/picture-elements/)로 이미지 위에 아이콘·상태값·버튼을 놓을 수 있다.
- 3D 화면에서도 센서 위치의 실측값과 공간 보간·모델 추정치를 구분한다. 몇 개의 CO₂·온습도 센서만으로 3차원 풍속 벡터를 직접 측정하는 것은 아니다.
- 선풍기 추천은 가능한 배치 몇 가지를 실제로 비교하는 방식부터 시작한다. 재실 인원·창문 개방·기상 조건을 가능한 한 맞추고, CO₂·PM 감소 속도와 온도 변화를 함께 기록한다.
- 추천에는 행동뿐 아니라 판단 근거와 결과 확인 시점을 붙인다. 예: “침실 CO₂ 상승 추세, 외부 PM 낮음 → 창문 환기 후 추세 재평가.” 이 문구는 정책 예시이며 보편적 임계값이 아니다.
- 누락·오래된 측정값은 상태 좋음으로 취급하지 않는다. 초기에는 추천과 기록에 집중하고 자동 제어는 효과를 확인한 뒤 붙인다.

NIST의 다구역 공기 흐름 모델은 건물 형상, 개구부·누기, 바람에 의한 압력, 기계환기, 온도 차이 등의 영향을 다룬다. 이를 고려하면, 방을 노드로 하고 문·창문·환기구를 연결로 표현하는 모델부터 실측과 맞춰 보는 접근이 상세 CFD보다 초기 구현에 적합하다는 것이 이 조사의 설계 판단이다. 정밀한 바람 애니메이션은 이런 입력과 검증을 거쳐 얻는 모델 결과여야 한다. [NIST Airflow and Ventilation](https://www.nist.gov/el/beed/nist-multizone-modeling/applications/airflow-and-ventilation)

집 구조, 거주 지역, 기존 기계환기 설비, 기기 연동 방식, 예산을 알면 센서 개수와 배치를 구체화할 수 있다.
