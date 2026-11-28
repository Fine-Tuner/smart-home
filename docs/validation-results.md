# 첫 구현 검증 결과

2026-11-17 실행. 실제 OpenFOAM 계산·공개 측정 비교·가상 센서 실험을 구분한다.

## CFD

- OpenCFD OpenFOAM 2412, 이미지 digest는 `airlab/cfd.py`에 고정했다.
- 기본 4,500셀: 1,931회 반복에서 수렴, 106개 실측점에 대한 유속 NRMSE/U₀ **6.254%**.
- 세밀한 18,000셀: 6,306회 반복에서 수렴, 동일 실측 비교 **6.016%**.
- 기본 격자의 입출구 유량 불일치 비율: 약 `3.75e-8`.
- 풍량 0.5배·1.5배 경우도 각각 수렴했다.
- 이 비교는 부호 있는 수평 유속만 검증한다. CO₂·실제 주택의 정확도 검증은 아니다. 두 격자 비교만으로 완전한 격자 독립성을 입증했다고 보지 않는다.

## 센서 배치 실험

센서 잡음 표준편차 25ppm, 모델 유량 가정 1배, 허용 오차 25ppm에서:

| 후보 수 | 탐색 시나리오 3개 중 가장 큰 P95 공간 RMSE |
| --- | --- |
| 0개 | 161.29ppm |
| 1개 중 최선 | 25.83ppm |
| 2개 중 최선, S1+S5 | 17.01ppm |

46개 조합을 비교했으며 이 후보·시나리오·기준 안에서는 2개가 최소다. 하지만 별도 발생원 위치를 사용한 기본 검증 시나리오에서 S1+S5의 P95 오차는 **38.25ppm**, 기준 미달이다. 화면은 이 실패를 따로 표시한다. 이를 실제 집에 센서 2개가 충분하다는 결과로 해석해서는 안 된다.

## 실행 검증

- `uv run python -m unittest discover -s tests -v`: 10개 통과. 질량 보존·발생량 단위·양의 농도·청정 상태 보존·시간 간격 세분화·POD 점수 계산·관측 정보 격리·배치와 검증 분리·입력 범위를 확인했다.
- 다시 계산할 때 이전 실행의 더 큰 시각 디렉터리를 잘못 읽지 않도록 현재 로그의 마지막 결과를 선택한다. 수렴하지 않은 실행은 추출 전에 거절한다. 두 회귀 테스트가 통과했고, 기존 CFD 4개를 다시 추출한 필드는 저장 결과와 정확히 일치했다.
- 실제 HTTP API에서 121개 시간 프레임과 4,500셀 결과를 받았다. 급기 시점·발생원 위치·발생량 변경이 가상 정답을 바꾸는 것을 확인했다.
- 잘못된 센서 번호·잡음·급기 값·발생 위치·분수 시각 등 5개 입력은 HTTP 400으로 거절했다.
- JavaScript 구문 검사 통과. 과학 그래프 `artifacts/benchmark.png`를 시각적으로 확인했다.
- 브라우저 GUI 조작·레이아웃은 미검증이다. 이 세션에는 활성 브라우저 제공자가 없었고 네이티브 Chrome 접근도 `cgWindowNotFound`로 실패했다. 로컬 서버와 API의 동작 확인을 UI 검증으로 대체해서 표현하지 않는다.

원시 실행 증거: `artifacts/annex20-*.json`, `artifacts/placement.json`, `artifacts/api-proof.json`, `runs/*/log.simpleFoam`.

## 코드 검토의 제한

`autoreview` 스킬의 격리된 검토 도구를 다음 명령으로 호출했다.

```sh
/Users/whikwon/.codex/skills/autoreview/scripts/autoreview \
  --mode local --engine codex --model gpt-6-astra --thinking high \
  --prompt-file artifacts/review-scope.txt \
  --dataset docs/validation-results.md \
  --output /tmp/smart-home-autoreview-20261117.txt \
  --json-output /tmp/smart-home-autoreview-20261117.json
```

도구는 새로 추가한 원본 PDF/XLS를 바이너리 생략으로 분류하고, 입력 누락을 허용하지 않는 검사에서 모델 호출 전에 종료했다(`codex engine refused truncated review input`). 원본을 숨기거나 검사를 우회하지 않았다. 따라서 외부 검토의 통과 결과나 채택·기각할 지적은 없다. 직접 확인한 두 추출 문제는 위의 회귀 테스트와 실제 결과 비교로 수정했다. 이는 외부 코드 검토 완료를 의미하지 않는다.
