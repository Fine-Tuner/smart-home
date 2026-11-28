# Twin House: CFD → POD → Kalman

이 구현은 Guo et al. (2026)의 오프라인 CFD·축소 상태·센서 동화 구조를 참고한다. Guo의 PredAAE 신경망과 4D-Var를 재현한 것이 아니다. 첫 단계의 보정 대상은 **CO₂ 농도장**이다. 속도와 온도는 CFD 배경장으로 유지하므로 CO₂ 오차 감소를 유속 정확도 향상으로 해석하지 않는다.

실제로 채택한 CFD 조건, 보정 전후 오차와 실패·제한 사항은 [계산 결과](twinhouse-rom-results.md)에 기록했다. 세 평균 유동 조건의 수치 검사는 통과했지만 정상해·국소 유속 수렴은 확보하지 못했다.

## 계산 경로

1. 실제 도면을 근사한 동일한 3D 격자에 기준 환기량의 0.8·1.0·1.2배 경계조건을 적용한다. 각 조건에서 CFD를 다시 계산하며 속도장을 단순 배율로 만든 결과를 학습 자료라고 사용하지 않는다. 정확한 창문 개폐, 벽면 온도 변화, 외기 풍향까지 변화시키는 조건 집합은 아니다.
2. 닫힌 주방·침실은 별도의 공기 영역이다. 한 압력 기준을 전체 비연결 격자에 적용하던 문제를 해결하기 위해 환기되는 연결 영역을 계산하고, 균일 온도의 밀폐 공간에는 정지 해를 적용한다. 원래 격자에 셀·면 중심을 정확히 대응시켜 복원한다. 실제 문틈 누설은 이 모델에 없다.
3. 각 유동 조건에서 여섯 가지 방별 초기 CO₂ 패턴을 60분 동안 보존형 유한체적으로 수송한다. 실측 CO₂는 스냅샷 학습에 전달하지 않는다. 체적 가중 POD로 최대 24개 모드를 추출한다.
4. 전체 수송식 `V dc/dt = -L c + s c_supply`를 POD 공간에 투영한다. 환기 조건 사이에서는 끝점의 **수송 연산자**를 보간한다. 무보정 전체 모델과 축소 모델이 같은 연산자를 사용한다.
5. 20초 간격의 implicit Euler로 POD 계수를 전개한다. 10분마다 거실 1.1m와 상층 Child1의 CO₂를 Kalman 필터로 동화한다. Joseph 형식으로 공분산의 수치 안정성을 유지한다.
6. 거실 0.1m·식당·주방은 초기값에도 사용하지 않는다. 4월 이후 다섯 구간의 10–60분 관측 90점에서 보정 전후를 비교한다. 동시각 다른 센서를 이용한 공간 재구성과, 관측을 받기 전 10분 예측의 오차를 구분한다. [평가 사전 규칙](twinhouse-rom-protocol.md)에 선택 기준과 고정 설정을 기록했다.

센서 오차 20ppm, 초기 방별 오차 100ppm, 관측 간격당 과정 오차 10ppm은 첫 기준 모델의 **가정 표준편차**다. 제조사 정확도나 평가 오차에 맞춰 찾은 값이 아니다. 두 센서로 관측할 수 없는 독립적인 밀폐 공간은 필터가 교정할 수 없다.

부력은 운동량의 Boussinesq 항으로 유지한다. 초기 모델에 추가했던 `buoyancyTurbSource` 난류 생성 보정은 계산 불안정과 연관되어 기준 모델에서는 제외했다. 이는 표준 k–ε 난류 닫힘을 사용한 모델 단순화이며 물리적 개선이 실측으로 입증됐다는 뜻은 아니다. 실제 벽면 온도·열유속과 난류 생성은 여전히 불확실하다.

수송은 1차 upwind, 확산·압력 Laplacian은 양의 두 점 계수를 이용한 `Gauss linear uncorrected` 근사다. 비직교 보정이 있는 시험에서는 음수 난류량 보정과 발산이 반복되었다. 이 기준 모델은 명시적인 비직교 확산 보정을 생략하므로, 기존 사면체 격자에서 공간 오차가 남는다. 수치 안정성과 실측 CO₂ 오차를 별도로 보고하며 고정밀 유동이나 격자 독립성을 입증했다고 주장하지 않는다. 이 선택은 실측 CO₂ 보정 결과를 계산하기 전에 이루어졌다.

## 공개 파라미터와 저장물

Guo 논문에는 CFD 팬 조건, POD 개수, 신경망 구조, 학습 하이퍼파라미터가 있다. 학습된 가중치와 바로 실행할 수 있는 재현 패키지 링크는 확인하지 못했고, 원시 데이터는 요청 시 제공으로 명시되어 있다. 따라서 “공개된 파라미터가 전혀 없다”와 “학습 모델을 내려받아 바로 쓸 수 없다”는 구분해야 한다. [논문 상세 검토](guo-2026-method-review.md), [출판사 DOI](https://doi.org/10.1016/j.buildenv.2025.113858).

우리 구현은 신경망 학습 가중치가 필요 없다. 계산이 수치 기준을 통과하면 다음을 저장한다.

| 파일 | 내용 |
| --- | --- |
| `artifacts/twinhouse-flow-bank/manifest.json` | CFD 조건, 수렴 검사, 질량수지, 격자·파일 해시 |
| `artifacts/twinhouse-flow-bank/flow-*.npz` | 같은 전체 격자의 속도·온도·난류점성·면 유량 |
| `artifacts/twinhouse-rom.npz` | POD 모드·체적 가중치·축소 동역학·경계 입력·관측 행렬·방별 공분산 기저·구간별 계수 |
| `artifacts/twinhouse-rom.json` | Kalman 설정, 실측/예측, 위치별·구간별 점수, 수치 증거와 한계 |
| `artifacts/twinhouse-rom-comparison.png` | 보정에 쓰지 않은 세 위치의 다섯 평가 구간 전체 비교 |

`A`, `b`, `H`, `room_map`은 NPZ에 들어 있다. `Q`와 초기 `P`는 `room_map @ room_map.T`에 각 표준편차의 제곱을 곱해 재현하며, `R`은 센서 분산을 대각에 둔다. 모델 파일과 생성 소스의 해시도 JSON에 기록한다.

## 실행과 검증

Python 환경 및 Docker 설정은 [README](../README.md)를 따른다. `init`은 격자·초기/경계조건을 만들고, `prepare`는 별도 케이스를 만든다. 기존 케이스를 덮어쓰지 않는다. 과거의 미수렴 저장점을 쓰더라도 그것은 초기 추정값일 뿐이며, 새 계산의 수렴 검사를 생략할 수 없다.

```sh
uv run python -m airlab.twinhouse_bank init runs/twinhouse-reference
uv run python -m airlab.twinhouse_bank prepare runs/twinhouse-reference 0 runs/twinhouse-q1 --subset
uv run python -m airlab.twinhouse_bank solve runs/twinhouse-q1
```

다른 조건도 `prepare --factor 0.8` / `--factor 1.2` 후 각각 계산한다. 같은 기준 케이스에서 배율을 지정해야 한다. 모든 조건의 수치 검사가 통과한 경우에만 다음을 실행한다.

```sh
uv run python -m airlab.twinhouse_bank export --source runs/twinhouse-reference --case 0.8 runs/twinhouse-q08 --case 1 runs/twinhouse-q1 --case 1.2 runs/twinhouse-q12
uv run python -m airlab.twinhouse_rom
uv run python -m unittest discover -s tests -v
uv run python -m airlab.server
```

서버의 `/twinhouse-rom.html`에서 날짜별 실측과 보정 전후를 비교한다. 기존 `/twinhouse3d.html`은 과거 단일 구간의 별도 진단 화면이다. 두 화면의 초기조건과 평가 규칙이 달라 점수를 직접 비교하면 안 된다.

정상해가 수렴하지 않을 때의 시간 평균 경로는 `airlab.twinhouse_unsteady`다. 동일한 초기장을 복사해 두 시간 간격으로 계산하고, [사전 규칙](twinhouse-rom-protocol.md)의 평균장·난류점성·시간 간격 검사를 통과해야 한다. `prepare`의 `source checkpoint`는 수렴해 또는 단순 초기 추정값일 수 있으며, 평균장 검증으로 초기 과도 상태의 영향을 확인한다.

```sh
uv run python -m airlab.twinhouse_unsteady prepare runs/twinhouse-q1 0 runs/twinhouse-q1-dt1 --dt 1 --duration 300
uv run python -m airlab.twinhouse_unsteady prepare runs/twinhouse-q1 0 runs/twinhouse-q1-dt05 --dt 0.5 --duration 300
uv run python -m airlab.twinhouse_unsteady solve runs/twinhouse-q1-dt1
uv run python -m airlab.twinhouse_unsteady solve runs/twinhouse-q1-dt05
uv run python -m airlab.twinhouse_unsteady validate runs/twinhouse-q1-dt1 runs/twinhouse-q1-dt05
```

나머지 두 풍량에서도 같은 검사를 통과한 뒤 `twinhouse_bank export --unsteady`의 각 `--case`에 세밀한 시간 간격 케이스를 전달한다. `validate`는 정상해 수렴을 선언하지 않으며, 평균 구간·실제 시간 단계·선형 풀이 한도·초기장과 설정의 동일성을 검사한다. CO₂는 평균 유동 위에서 전개하므로 순간 유속과 농도의 상관항은 생략한다.

평균 구간이 안정되지 않으면 완료된 두 케이스를 각각 `solve CASE --extend-to 600`으로 연장하고 다시 비교한다. 초기장과 시간 간격을 유지하며 로그도 이어 쓴다. 시간 간격을 줄일 때는 같은 초기장으로 새 케이스를 만든다. 계산 자원 경쟁을 줄이기 위해 이 환경에서는 CFD를 최대 두 개씩 실행한다.

수치 수렴은 물리적 정확도의 증명이 아니다. 센서/디퓨저 위치, 벽면 온도, 문틈, 주입 종료와 계측 시각에는 공개 자료만으로 정하지 못한 가정이 남는다. 격자 독립성 및 실제 전체 속도장의 검증도 별도 작업이다.
