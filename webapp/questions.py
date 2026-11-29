"""Question catalogue: one source for the form, the defaults shown to the user and the "narrow the range" list.

Choices, defaults and grades follow docs/model-spec-v1.md §3 (heating) and docs/iaq-spec-v0.md §3 (air).
The value "" always means "not answered": the engine then draws from the population default.
"""

from __future__ import annotations

from dataclasses import dataclass, field

UNKNOWN = ""


@dataclass(frozen=True)
class Option:
    value: str
    label: str
    note: str = ""


@dataclass(frozen=True)
class Question:
    key: str
    step: str  # "home" | "heat" | "air"
    title: str
    options: tuple[Option, ...]
    hint: str = ""
    default_text: str = ""  # what the engine assumes when unanswered
    grade: str = ""  # evidence grade of that default (A-D)
    why: str = ""  # what the answer changes
    priority: bool = False  # default is grade D: answering narrows the range the most
    required: bool = False
    initial: str = UNKNOWN
    unknown_label: str = "모름 · 건너뛰기"
    widget: str = "choices"  # "choices" | "select"
    applies: dict = field(default_factory=dict)  # shown only when another answer matches, e.g. {"position": (...)}

    @property
    def values(self) -> set[str]:
        vals = {o.value for o in self.options}
        return vals if self.required else vals | {UNKNOWN}


STEPS = (
    ("home", "우리 집", "연식, 층, 면적은 결과를 가장 크게 가릅니다."),
    ("heat", "난방 습관", "답하지 않은 항목은 서울 아파트 가구의 평균적인 분포로 계산합니다."),
    ("air", "공기질 습관", "잠, 요리, 환기 습관에 따라 실내 공기가 달라집니다."),
)

ERA_OPTIONS = (
    Option("1990", "1987–2000년 승인", "대략 1990–2003년 준공. 외벽 0.58, 금속 이중창"),
    Option("2003", "2001–2008년 7월 승인", "대략 2003–2011년 준공. 외벽 0.47"),
    Option("2009", "2008년 8월–2011년 1월 승인", "대략 2011–2014년 준공. 환기장치 의무"),
    Option("2012", "2011년 2월–2013년 8월 승인", "대략 2013–2016년 준공. 외벽 0.36"),
    Option("2015", "2013년 9월–2016년 6월 승인", "대략 2016–2019년 준공. 외벽 0.27"),
    Option("2017", "2016년 7월–2018년 8월 승인", "대략 2018–2021년 준공. 외벽 0.21"),
    Option("2020", "2018년 9월 이후 승인", "대략 2021년 이후 준공. 외벽 0.17"),
)

QUESTIONS: tuple[Question, ...] = (
    # ---------------------------------------------------------------- home
    Question(
        "era", "home", "언제 지어진 아파트인가요?", ERA_OPTIONS, required=True, initial="2009", widget="select",
        hint="사업계획승인 시기가 단열 기준을 정합니다. 모르면 준공 연도에서 2–3년을 빼서 고르세요.",
        why="연식이 겨울 난방 총량을 약 3배까지 가릅니다.", grade="A",
    ),
    Question(
        "area", "home", "전용면적은요?",
        (Option("59", "59㎡", "옛 24–25평형"), Option("84", "84㎡", "옛 32–34평형")),
        required=True, initial="84", hint="v1은 LH 표준평면 두 가지만 계산합니다.", grade="A",
    ),
    Question(
        "position", "home", "몇 층인가요?",
        (Option("mid", "중간층"), Option("top", "최상층", "지붕과 맞닿음"),
         Option("low_ground", "1층", "아래가 주차장·창고"), Option("low_pilotis", "1층", "아래가 필로티(빈 공간)")),
        required=True, initial="mid", why="최상층은 같은 생활에서 중간층의 1.4–1.8배를 씁니다.", grade="A",
    ),
    Question(
        "end_unit", "home", "옆 세대 없이 측면이 바깥에 닿는 끝 세대인가요?",
        (Option("no", "아니요", "가운데 라인"), Option("yes", "예", "측세대")),
        required=True, initial="no", grade="A",
    ),
    Question(
        "extended", "home", "발코니를 확장했나요?",
        (Option("yes", "확장"), Option("no", "확장 안 함", "발코니 창 + 안쪽 창")),
        default_text="2009년 이후 승인은 확장, 그 전은 비확장", grade="D",
        why="남쪽 창이 바깥에 바로 닿는지가 바뀝니다.",
    ),
    Question(
        "window_replaced", "home", "창(샷시)을 바꿨나요?",
        (Option("yes", "바꿨음", "PVC 복층 등"), Option("no", "원래 창")),
        default_text="원래 창(연식 범위)", grade="A",
        hint="2003년 이전 승인 단지에서만 결과가 달라집니다. 20년 넘은 단지는 90%가 창을 바꿨습니다.",
    ),
    # ---------------------------------------------------------------- heating
    Question(
        "comfort", "heat", "집을 어느 정도 따뜻하게 하나요?",
        (Option("cool", "선선하게", "20–22℃"), Option("normal", "보통", "22–23.5℃"),
         Option("warm", "따뜻하게", "23.5–25℃")),
        default_text="평균 22.5℃, 표준편차 1.8℃", grade="A",
        why="모든 카드의 기준점입니다. 이웃보다 따뜻하게 하면 이웃 열이 덜 들어옵니다.",
    ),
    Question(
        "vent", "heat", "환기장치(전열교환기)를 켜나요?",
        (Option("never", "안 켠다"), Option("short", "하루 1–3시간"), Option("long", "하루 8시간 이상")),
        default_text="안 켬 50%, 1–3시간 30%, 8시간+ 20%", grade="D",
        hint="2006년 이후 승인 단지에만 있습니다.",
        why="환기장치가 있는 집에서 결과를 가장 크게 바꾸는 항목입니다.",
    ),
    Question(
        "closed_rooms", "heat", "난방을 안 트는 방이 있나요?",
        (Option("0", "없음"), Option("1", "1개"), Option("2", "2개")),
        default_text="없음 70%, 1개 20%, 2개 10%", grade="D", priority=True,
        why="기본값의 근거가 없어서, 답하면 범위가 많이 좁아집니다.",
    ),
    Question(
        "mode", "heat", "평일 낮에 집이 비면 난방을 어떻게 하나요?",
        (Option("continuous", "그대로 둔다"), Option("weekday_day_off", "끈다"),
         Option("weekday_day_setback", "2–3℃ 낮춘다")),
        default_text="그대로 60%, 끈다 25%, 낮춘다 15%", grade="D", priority=True,
        why="기본값의 근거가 없어서, 답하면 범위가 좁아집니다.",
    ),
    Question(
        "people", "heat", "식구는 몇 명인가요?",
        tuple(Option(str(i), f"{i}명" if i < 5 else "5명 이상") for i in range(1, 6)),
        default_text="2022 인구주택총조사 분포(평균 2.57명)", grade="A",
    ),
    Question(
        "curtain", "heat", "낮에 남쪽 창의 커튼이나 블라인드를 치나요?",
        (Option("yes", "친다"), Option("no", "안 친다")),
        default_text="일사 투과 0.75–1.0 사이", grade="D", priority=True,
        why="낮 햇볕이 얼마나 들어오는지가 바뀝니다.",
    ),
    # ---------------------------------------------------------------- air
    Question(
        "master_sleepers", "air", "안방에서 몇 명이 자나요?",
        (Option("1", "1명"), Option("2", "2명"), Option("3", "3명 이상", "아이 포함")),
        default_text="2인 이상 가구는 어른 2명, 0–3세 아이가 있으면 +1명", grade="D",
        why="아침 안방 CO₂를 가장 크게 바꾸는 항목입니다(1명 1,450 → 3명 3,021ppm, 손계산).",
    ),
    Question(
        "door", "air", "잘 때 방문을 닫나요?",
        (Option("closed", "닫는다"), Option("open", "연다", "조금 여는 것 포함")),
        default_text="닫는다(비율 근거 없음)", grade="D", priority=True,
        why="방문이 닫혔는지에 따라 아침 CO₂가 1,000ppm을 넘는지가 갈립니다.",
    ),
    Question(
        "airing", "air", "창을 하루에 몇 번, 얼마나 여나요?",
        (Option("0x0", "안 연다"), Option("1x10", "1번, 10분"), Option("2x10", "2번, 10분씩"),
         Option("1x30", "1번, 30분"), Option("2x30", "2번 이상, 30분씩")),
        default_text="1번 50%, 2번 31% … 20분 미만 43% (봄 설문)", grade="A",
        hint="설문은 겨울이 아니라서, 겨울에는 이보다 덜 열 가능성이 있습니다.",
    ),
    Question(
        "stove", "air", "가스레인지인가요, 인덕션인가요?",
        (Option("gas", "가스레인지"), Option("induction", "인덕션·전기")),
        default_text="가스 64% (2016)", grade="A",
        why="가스불은 요리만으로 거실 CO₂를 1,000ppm 넘게 올립니다.",
    ),
    Question(
        "hood", "air", "요리할 때 후드를 켜나요?",
        (Option("always", "항상"), Option("sometimes", "가끔"), Option("never", "안 켠다")),
        default_text="항상 67%, 가끔 29%, 안 켬 4%", grade="A",
    ),
    Question(
        "grill", "air", "집에서 생선이나 고기를 굽는 날은 일주일에 며칠인가요?",
        (Option("0", "거의 안 함"), Option("1", "주 1–2일"), Option("3", "주 3일 이상")),
        default_text="주 0–3일 사이(근거 없음)", grade="D", priority=True,
        why="구이는 다른 요리보다 미세먼지를 수 배 더 냅니다.",
    ),
    Question(
        "laundry", "air", "빨래를 집 안에서 말리나요?",
        (Option("yes", "예"), Option("no", "아니요", "건조기 사용 등")),
        default_text="예 58% (건조기 없는 비율)", grade="C",
    ),
    Question(
        "humidifier", "air", "가습기를 쓰나요?",
        (Option("yes", "예"), Option("no", "아니요")),
        default_text="예 33% (2011)", grade="A",
    ),
)

BY_KEY = {q.key: q for q in QUESTIONS}


def for_step(step: str) -> list[Question]:
    return [q for q in QUESTIONS if q.step == step]


def label_of(key: str, value: str) -> str:
    q = BY_KEY[key]
    for o in q.options:
        if o.value == value:
            return o.label + (f" ({o.note})" if o.note and key == "position" else "")
    return "모름"
