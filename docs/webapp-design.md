# 웹앱 설계 v0

2026-11-29. [로직 한눈에 보기](logic-overview.md)의 엔진 두 개(난방 v1.0, 공기질 v0)를 사용자 화면으로 옮긴다. 코드는 `webapp/`에 있다.

```sh
uv run uvicorn webapp.main:app --reload        # http://127.0.0.1:8000
cd webapp && npm install && npm run lint        # stylelint + eslint + prettier 검사
uv run pytest tests/test_webapp.py
```

## 1. 무엇을 보여주는 앱인가

사용자는 "우리 집에서 무엇을 바꾸면 얼마나 달라지나"를 알고 싶다. 엔진은 40표본 범위와 근거 등급을 내므로, 화면의 일은 **결론, 범위, 근거를 숨기지 않고 쉽게 읽히게 하는 것**이다.

### UX 원칙

| 원칙 | 화면에서 |
| --- | --- |
| 숫자는 항상 범위와 함께 | 큰 숫자(중앙값) 옆에 "범위 a–b". 막대에 5–95% 띠와 중앙값 점 |
| 근거를 같은 자리에 | 모든 카드에 근거 칩(실측 / 모델+실측 / 모델 / 가정 D). 색만이 아니라 글자와 모양으로 구분 |
| 결론 먼저, 근거는 펼쳐서 | 카드 = 질문 → 답 한 줄 → 숫자 → "왜 이렇게 나왔나요"(접힘) |
| 확실한 것과 집마다 다른 것을 나눔 | 공기질은 기준선과 비교해 "기준 넘음 / 집마다 다름 / 기준 아래" 판정 칩. 걸치면 권고하지 않고 측정을 권함 |
| 맞교환을 함께 | 환기장치, 창 열기는 "난방 +x%"와 "공기질 변화"를 한 카드에 나란히 |
| 답하지 않아도 결과, 답하면 좁아짐 | 모든 질문에 "모름/건너뛰기". 결과 화면에 "답하면 범위가 좁아지는 질문" 목록 |
| 하지 않는 말 | 원(₩), 회수 기간, "반드시" 없음. 범위 밖 질문은 "아직 답하지 않는 질문"에 이유와 함께 |

### 화면 구성

```
/            시작: 무엇을 알려주는지, 무엇을 알려주지 않는지, [시작하기]
/start       질문 3단계 (우리 집 → 난방 습관 → 공기질 습관), 단계마다 건너뛰기 가능
/runs/{id}   결과: 요약 → 효과 큰 순서 → 난방 카드 → 맞교환 → 공기질 카드 → 범위를 좁히는 질문
/evidence    근거: logic-overview.md를 그대로 보여줌 (값의 단일 출처)
/design      디자인 시스템: 토큰, 컴포넌트 견본
```

### 결과 화면 순서와 이유

1. **우리 집 요약.** 입력한 집 정보, 겨울 난방열 추정 범위("미검증" 칩), 계산 표본 수.
2. **효과 큰 순서.** 난방 행동을 중앙값 순으로 늘어놓은 범위 막대 목록. 가장 먼저 읽히는 결론이다.
3. **난방 카드.** 답변 카드 v1의 1–7번. 해당 없는 카드는 이유와 함께 접어서 보여준다.
4. **맞교환.** 환기장치, 창 열기, 문. 난방 %와 CO₂를 같은 줄에 둔다.
5. **공기질 카드.** 잘 때 방문, 요리와 후드, 가스와 인덕션, 미세먼지 나쁜 날, 가습 상한. 모두 "초안 모델(v0)" 칩.
6. **범위를 좁히는 질문.** 답하지 않은 D 등급 질문. 누르면 그 질문으로 돌아간다.

공기질 계산은 약 1분, 난방은 약 6초 걸린다. 난방 결과가 먼저 나오고 공기질 영역은 진행 표시 뒤에 채운다.

## 2. 구조

```
webapp/
  main.py         FastAPI: 페이지 라우트, /api/runs (작업 생성·상태), 결과 조각(HTML)
  questions.py    질문 목록. 선택지, 기본 분포, 등급, 이유. 폼과 "좁히는 질문"이 같이 쓴다
  engine.py       입력 → airlab 객체 변환, 작업 큐(작업자 1개), 결과 캐시(runs/webapp/)
  cards.py        엔진 출력 → 카드 뷰모델(숫자, 범위, 판정, 근거 칩, 문구)
  templates/      Jinja2. base, 페이지, macros(컴포넌트), 결과 조각
  static/css/     tokens → base → components (@layer)
  static/js/      폼 단계 전환, 결과 폴링. 빌드 없음, ES 모듈
```

- **렌더링은 서버에서 한다.** 카드 HTML은 Jinja 매크로 한곳에서 만든다. JS는 상태를 폴링해서 완성된 조각을 끼워 넣기만 한다. 그래서 JS 없이도 결과 페이지를 새로 고치면 결과가 나온다.
- **작업자는 1개다.** `spec_v1.apply_constants()`가 모듈 전역값을 바꾸므로 엔진을 동시에 돌리면 안 된다.
- **캐시 키**는 정규화한 입력의 해시다. 난방은 (집, 생활), 공기질은 (집, 생활, 공기질 습관)으로 나눠서 공기질 답만 바꾸면 난방은 다시 계산하지 않는다.
- **엔진은 건드리지 않는다.** `webapp`은 `airlab.answers_v1.compute`, `airlab.iaq_v0.run_home`/`metrics`만 부른다. 공기질 지표 이름이 바뀌면 `cards.py`의 해당 카드만 "계산 없음"으로 빠진다.

## 3. 디자인 시스템

### 토큰 (`static/css/tokens.css`, 원시값은 이 파일에만)

| 종류 | 이름 | 값 |
| --- | --- | --- |
| 간격 | `--space-0` … `--space-9` | 0, 2, 4, 8, 12, 16, 24, 32, 48, 64 px (4px 기반) |
| 글자 크기 | `--font-size-xs` … `--font-size-3xl` | 12, 14, 16, 18, 20, 24, 32 px (rem) |
| 줄 간격 | `--line-height-tight / normal / relaxed` | 1.25, 1.5, 1.7 |
| 굵기 | `--font-weight-regular / medium / bold` | 400, 500, 700 |
| 모서리 | `--radius-sm / md / lg / pill` | 4, 8, 12, 999 px |
| 그림자 | `--shadow-sm / md` | 카드, 떠 있는 요소 |
| 색(원시) | `--gray-50` … `--gray-900`, `--blue-*`, `--green-*`, `--amber-*`, `--red-*`, `--orange-*`, `--teal-*` | |
| 색(의미) | `--color-bg`, `--color-surface`, `--color-text`, `--color-text-muted`, `--color-border`, `--color-accent`, `--color-focus` | 다크 모드에서 다시 정의 |
| 근거 색 | `--color-evidence-measured / model-measured / model / assumption` | 칩과 막대 |
| 판정 색 | `--color-verdict-over / mixed / under` | 공기질 기준선 판정 |
| 분야 색 | `--color-heat`, `--color-air` | 난방과 공기질 구분 |
| 움직임 | `--duration-fast / normal`, `--ease-standard` | `prefers-reduced-motion`이면 0 |
| 레이아웃 | `--content-max`, `--content-narrow` | 72rem, 44rem |

중단점은 CSS 변수로 쓸 수 없어서 두 개로 고정하고 주석에 적는다: 40rem(휴대폰→태블릿), 64rem(→데스크톱).

### 컴포넌트 (`components.css`, 클래스는 BEM 형태 `block__element--modifier`)

| 컴포넌트 | 쓰임 |
| --- | --- |
| `button` (`--primary`, `--ghost`) | 다음, 건너뛰기, 결과 보기 |
| `chip` (`--measured`, `--model-measured`, `--model`, `--assumption`, `--over`, `--mixed`, `--under`, `--draft`) | 근거 등급, 판정, 상태 |
| `card` (`__header`, `__answer`, `__figure`, `__details`) | 답변 카드 |
| `range` (`__track`, `__band`, `__dot`, `__threshold`, `__label`) | 5–95% 범위 막대. 위치는 인라인 사용자 변수 `--lo`, `--hi`, `--mid`, `--thr`(%)로 받는다 |
| `rank` | 효과 큰 순서 목록(행 = 이름 + range + 숫자) |
| `field`, `choice` | 질문과 선택지(라디오 카드) |
| `stepper` | 질문 3단계 표시 |
| `callout` (`--info`, `--warn`) | "하지 않는 말", 한계 |
| `stat` | 큰 숫자 + 단위 + 범위 |
| `progress` | 공기질 계산 중 |
| `table` | 맞교환 표, 근거 페이지 |

### 접근성

- 색 대비 4.5:1 이상(본문), 근거와 판정은 글자로도 적는다.
- 범위 막대는 `role="img"`와 `aria-label`로 "중앙값 20%, 범위 10–40%"를 읽어준다.
- 모든 선택지는 키보드로 고를 수 있는 진짜 라디오 버튼이다. 포커스 링은 `--color-focus`.
- `prefers-color-scheme: dark`, `prefers-reduced-motion` 대응.

## 4. 코드 규칙과 검사

| 도구 | 설정 | 무엇을 막나 |
| --- | --- | --- |
| stylelint | `stylelint-config-standard` + `stylelint-declaration-strict-value` | 색, 간격, 글자 크기, 모서리, 그림자, z-index에 원시값을 쓰면 실패. 토큰 파일만 예외 |
| | `selector-class-pattern` | BEM 형태가 아닌 클래스 |
| | `declaration-no-important`, `color-named: never`, `selector-max-id: 0` | 우선순위 싸움, 이름 색, id 선택자 |
| prettier | CSS, JS | 서식 |
| eslint | `@eslint/js` recommended, 브라우저 전역 | JS 실수 |
| ruff | pyproject.toml: 줄 길이 120, `dict(...)` 허용(C408 제외) | Python |
| pytest | `tests/test_webapp.py` | 입력 변환, 판정 규칙, 페이지·API 응답 |

## 5. 아직 안 하는 것

- 주소 검색과 건축물대장 자동 채움(공공데이터 키 필요). v0은 연식·층·면적을 직접 고른다.
- 윗집·아랫집 빈집 질문. 엔진의 `Household`에 아직 항목이 없다.
- 로그인, 저장, 공유 링크 밖의 기록. 결과는 입력 해시로만 다시 찾는다.
- 요금(₩). 엔진에 요금 환산이 없다.
