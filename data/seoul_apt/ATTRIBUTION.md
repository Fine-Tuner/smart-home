# 서울 아파트 단지 정보와 2021년 에너지 사용량

- `raw/seoul_openaptinfo_OA-15818.csv`: 서울 열린데이터광장 [서울시 공동주택 아파트 정보 (OA-15818)](https://data.seoul.go.kr/dataList/OA-15818/S/1/datasetView.do). K-apt(공동주택관리정보시스템) 기반. 포털 CSV 다운로드 원본 그대로(CP949). 이용조건은 데이터셋 페이지의 공공누리 표시를 따른다.
- `raw/land_seoul_energy_2021.jsonl`: 서울부동산정보광장 [공동주택 에너지사용량](https://land.seoul.go.kr/land/other/energyConsumption.do) 화면이 쓰는 조회 응답을 단지마다 한 줄로 저장했다. 응답 내용은 바꾸지 않았고 자치구·법정동 정보만 덧붙였다. 별도의 개방 라이선스 표시를 확인하지 못했으므로 재배포 전에 이용조건을 확인한다.

수집 시각과 SHA256은 `raw/provenance.json`에 있다. 재수집: `uv run python -m scripts.fetch_seoul_apt_energy`.
- `raw/openmeteo_seoul_2023.json`, `raw/openmeteo_seoul_1996_2025.json`: Open-Meteo Historical Weather API (ERA5 기반), CC BY 4.0. 가이드의 실시간 예보는 Open-Meteo Forecast·Air Quality(CAMS) API에서 받으며 저장하지 않는다.
