# MINIBAT 3D 등온 유속 비교

2026-11-17. 목표는 공개 실측 좌표에서 실제 3D CFD의 유속을 비교하는 재현 가능한 절차를 만드는 것이다. 원문에 없는 장치 치수는 가정으로 기록한다. 첫 결과를 정밀한 실험 재현이나 실제 주택의 정확도 검증으로 부르지 않는다.

## 데이터와 좌표

[MINIBAT v3](https://data.mendeley.com/datasets/hp2cx64vw6/3), DOI `10.17632/hp2cx64vw6.3`, Teddy Gresse (2020), CC BY 4.0. [실험 논문](https://doi.org/10.1016/j.dib.2020.105382). 출처·사용 조건·형상 해석의 근거는 [데이터 조사](3d-dataset-research.md)에 있다.

`data/minibat/raw/minibat-v3.zip`은 30개 XLSX 원본을 포함한다. ZIP과 메타데이터의 SHA256을 보존했고, 모든 XLSX의 SHA256을 공식 메타데이터와 비교했다. 등온 유속 5개 파일의 2,464행을 `measurements.json`으로 옮겼다. 원본 행 번호, 좌표, 3성분 유속, 6개 Reynolds 응력 성분을 보존하며 평활화·보간·대칭 복제·실측에 맞춘 입력 보정은 하지 않았다.

논문 2.2절의 측정 범위는 속력 > 0.1m/s다. 좌표·유속이 유한하고 이 범위에 해당하는 1,419행을 비교한다. 제외된 1,045행은 누락 또는 측정 범위 미만 사유와 함께 보존했다. 영벡터가 공식 결측 코드라고 단정하지 않으며 정지한 공기의 정확한 측정으로 사용하지 않는다.

| 면 | 원본 행 | 비교점 | 고정 좌표 |
| --- | ---: | ---: | --- |
| M1 | 880 | 682 | x=1.55m |
| T1 | 396 | 42 | y=0.60m |
| T2 | 396 | 154 | y=0.90m |
| T3 | 396 | 240 | y=1.20m |
| T4 | 396 | 301 | y=1.50m |

좌표는 원본 x,y,z를 그대로 사용한다. z는 높이이고 급기는 +y 방향이다. 기존 Annex 20의 y 아래 방향 좌표와 혼합하지 않는다. 다섯 면은 천장 근처 제트의 측정 영역이며 전 공간 동시 측정이 아니다.

## 계산 사양

- 방 3.10 × 3.10 × 2.50m, 원형 노즐 중심 `(1.55, 0.57, 2.32)m`, 지름 0.12m.
- 등온 급기 1.67m/s, Re=13,360. 동점성계수는 `U0 D / Re = 1.5e-5 m²/s`.
- 노즐 외부 원통·원뿔·출구와 국소 차폐판을 방의 유체 영역에서 제외한다. 모든 공간 방향을 계산하고 `empty` 경계는 없다.
- 배기 박스는 폭 0.20m·깊이 0.25m·높이 0.10m. 중심 x=1.55m, y=3.10m 벽 하부 부착은 가정이다. 상류 급기 엘보·정류장치, 배기 덕트는 생략한다.
- 차폐판은 높이 1m, 가정한 폭 0.60m·두께 0.01m·y=0.18..0.19m. 원문이 폭·정확한 위치를 제시하지 않으며 서로 다른 논문의 장치 동일성도 완전히 확인되지 않았다.
- 유입 난류 강도 10%는 관련 원고의 `<10%` 상한에 기초한 가정이다. 길이척도 0.07D도 모델링 선택이다. 실측에 맞춰 선택한 값이 아니다.
- Gmsh 4.15.1, CAD 표면에 맞춘 사면체 격자와 Netgen 최적화. 노즐과 제트 부근을 세밀하게 만든다.
- OpenCFD OpenFOAM 2412, 저장소에서 고정한 Docker digest, `simpleFoam` 정상 비압축성 표준 k–ε RANS와 벽함수. CPU 2개·메모리 2GB 제한, MPI 프로세스 2개.
- 대류는 bounded Gauss upwind의 1차 기준 계산이다. 안정적이지만 수치 확산이 있으며, 고차 기법·격자 민감도를 확인하기 전 정밀도 주장을 하지 않는다. SIMPLE, p 이완 0.3, U/k/ε 이완 0.4, 잔차 기준 p<1e-5 및 U/k/ε<1e-6을 적용한다. 선형 해법은 상대 조기 종료 없이 `relTol=0`, 절대 허용오차 1e-8로 계산한다. 이번 실행은 3,000회 중간 저장점에서 선형 해법을 강화하여 이어갔고, 새 빌드는 처음부터 이 설정을 사용한다.
- 측정점 추출은 OpenFOAM `sets/cloud`, `cellPoint` 보간이다. 예측과 실측의 좌표·개수·순서를 검사한다. 예측 누락을 무시해 오차를 작게 만들지 않는다.
- 전체/평면별 성분 RMSE와 벡터 RMSE를 계산한다. 벡터 RMSE는 `sqrt(mean(dx²+dy²+dz²))`; 급기 1.67m/s로 정규화한다. 속력만 같고 방향이 반대인 경우도 벡터 오차에 반영한다.

## 실행과 결과

```sh
uv sync
uv run python scripts/prepare_minibat_data.py
uv run python -m airlab.minibat
uv run python -m unittest discover -s tests -v
uv run python -m airlab.server
```

화면: <http://127.0.0.1:8765/minibat.html>. 실측/동일 좌표의 CFD/벡터 오차를 선택하고 측정면을 고르거나 시점을 회전한다. 방 전체 유동은 계산 셀 일부를 표시하며 실측이 아니다. `artifacts/minibat-coarse.json`에는 원본 실측과 예측을 같은 행에 보관하고, 성분별 산점도는 `minibat-coarse.png`에 저장한다.

`--mesh fine`은 더 작은 셀 크기로 별도 계산하는 명시적 옵션이다. `--compare-only`는 현재 로그에 기록된 수렴 결과를 다시 샘플링한다. `checkMesh` 기본 검사와 `-allTopology -allGeometry` 추가 검사를 모두 통과해야 계산하며, 결과를 보존하여 화면과 JSON에 표시한다. 초기 격자의 차폐판 가장자리에서 품질 문제가 발견되어 해당 곡선 주변을 국소 세분했다. 최종 기준 격자는 123,188셀, 최대 비직교각 약 62.46°이며 기본·추가 검사를 모두 통과했다. 한 격자의 결과는 격자 독립성을 입증하지 않는다.

### 2026-11-17 첫 실행 결과: 미수렴

6,000회 반복 한도에서 종료했다. `SIMPLE solution converged`가 없으므로 정상 내보내기는 `3D CFD did not converge`로 실패했다. 마지막 저장점을 아래 명령으로 명시적으로 추출했으며, 현재 화면은 이 **미수렴 진단 결과**를 표시한다.

```sh
uv run python -m airlab.minibat --compare-only --checkpoint 6000
```

마지막 반복의 초기 잔차는 Ux=4.76e-6, Uy=1.01e-6, Uz=2.91e-6, p=7.31e-5(첫 압력 보정), k=9.40e-7, ε=2.09e-7이다. 일부 항이 지정 기준을 초과한다. 선형 해법의 최종 잔차가 1e-8 미만인 것과 SIMPLE 외부 반복의 수렴은 다르다. 입출구 유량의 상대 불일치 1.17e-9 역시 전체 수렴이나 물리적 정확도의 증거가 아니다.

| 잠정 비교량 | 결과 |
| --- | ---: |
| 전체 벡터 RMSE | 0.382414m/s |
| x / y / z 성분 RMSE | 0.108160 / 0.354785 / 0.093107m/s |
| 속력 RMSE | 0.363333m/s |
| 벡터 RMSE / 급기 속도 | 22.899% |
| M1 / T1 / T2 벡터 RMSE | 0.357186 / 1.005757 / 0.479692m/s |
| T3 / T4 벡터 RMSE | 0.319786 / 0.244813m/s |

이 오차를 확정 정확도로 사용하면 안 된다. 특히 노즐 근처 T1의 차이가 크다. 공개 실측에는 입력 급기 속도 1.67m/s보다 큰 국소 속력이 있으며 원본 그대로 유지했다. 차이의 원인은 아직 분리하지 않았으며, 실측값을 입력 속도로 자르거나 입력 조건을 실측에 맞춰 조절하지 않았다.

실행 검증:

- `uv run python -m unittest discover -s tests -v`: 기존 2D 10개와 신규 3D 6개, 총 16개 통과. 원본 해시·행 보존·범위 제외·3성분 오차·미수렴 거부·실제 저장 결과의 좌표와 수치를 확인한다. 이 통과는 CFD 수렴을 뜻하지 않는다.
- `node --check web/minibat.js`: 통과.
- `/`, `/minibat.html`, 진단 PNG는 HTTP 200. `/api/minibat`가 `iteration=6000`, `converged=false`, 1,419점을 반환함을 확인했다. 기록: `artifacts/minibat-api-proof.json`.
- 브라우저에서 T2 선택, 벡터 오차, 방 전체 계산 유동, 드래그 회전, 평면별 표·산점도를 확인했다. 최종 갱신 화면은 6,000회 미수렴과 0.382m/s를 표시하며 콘솔 오류는 없었다. 화면 기록: `artifacts/minibat-ui.jpg`.

남은 과제는 수렴 원인 진단과 안정된 해 확보, 격자·대류 기법 민감도 확인, 배기·차폐판·입구 조건의 불확실성 분리다. 온도·CO₂·실제 주택 형상과의 비교는 이번 실행에 포함되지 않았다.

정상 계산 경로는 미수렴 결과를 거부한다. `--compare-only --checkpoint 6000`처럼 저장점을 명시하면 현재 로그와 두 병렬 프로세스의 저장 파일을 확인한 뒤 `minibat-coarse-diagnostic.json/png`를 만든다. 이 경로는 항상 `converged=false`이며 잠정 오차를 확정 정확도로 승격하지 않는다. 화면도 미수렴임을 명시하고, 수렴 결과가 없는 경우에만 진단 결과를 표시한다.

## 독립 코드 검토의 제한

다음 `autoreview` 명령은 `data/minibat/measurements.json`이 안전한 스캔 크기 한도를 넘는다고 판단하여 모델 호출 전에 종료했다. 원본 행을 생략하거나 검사 규칙을 우회하지 않았다. 검토 통과나 수용·기각한 모델 지적은 없다. 직접 실행한 데이터·수치·화면 검증과 구분한다.

```sh
/Users/whikwon/.codex/skills/autoreview/scripts/autoreview \
  --mode local --engine codex --model gpt-6-astra --thinking high \
  --prompt-file artifacts/minibat-review-scope.txt \
  --dataset docs/minibat-validation.md \
  --output /tmp/minibat-autoreview-20261117.txt \
  --json-output /tmp/minibat-autoreview-20261117.json
```
