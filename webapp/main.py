"""FastAPI app: question flow, background runs, server-rendered result cards.

    uv run uvicorn webapp.main:app --reload     # http://127.0.0.1:8000

Design: docs/webapp-design.md. Engines: airlab.answers_v1 (heating v1.0), airlab.iaq_v0 (air, draft).
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markdown_it import MarkdownIt

from . import cards
from .engine import Engine, InputError, parse, unanswered_priority
from .questions import BY_KEY, QUESTIONS, STEPS, UNKNOWN, for_step, label_of

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

app = FastAPI(title="우리 집 겨울 가이드", docs_url="/api/docs", redoc_url=None)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")
templates.env.globals.update(EVIDENCE=cards.EVIDENCE, VERDICT=cards.VERDICT)
engine = Engine()

NOT_ANSWERED = (  # docs/answer-cards-v1.md "v1에서 답하지 않는 질문"
    ("이번 달 몇 원 나와요? 샷시 본전은 몇 년?", "요금 환산(보일러 효율, 요금표, 급탕 분리)이 아직 없어요."),
    ("보일러 온수 온도나 모드는?", "보일러 제어가 모델에 없어요."),
    ("뽁뽁이, 문풍지, 밤에 커튼 효과는?", "밤 단열과 틈새를 따로 다루지 않아요."),
    ("윗집이 비어서 추운 걸까요?", "계산은 되지만 크기가 문헌보다 크게 나와 검증 뒤에 보여드릴게요."),
)


def _page(request: Request, name: str, **ctx) -> HTMLResponse:
    return templates.TemplateResponse(request, name, ctx)


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return _page(request, "index.html", not_answered=NOT_ANSWERED)


@app.get("/start", response_class=HTMLResponse)
def start(request: Request):
    values = {q.key: q.initial for q in QUESTIONS}
    src = request.query_params.get("from")  # "change answers" from a result page
    if src and (run := engine.get(src)):
        values.update(run.answers)
    return _page(request, "start.html", steps=[(k, t, d, for_step(k)) for k, t, d in STEPS], values=values,
                 error="")


@app.post("/runs")
async def create_run(request: Request):
    form = dict(await request.form())
    try:
        answers = parse(form)
    except InputError as e:
        values = {q.key: str(form.get(q.key, q.initial)) for q in QUESTIONS}
        return _page(request, "start.html", steps=[(k, t, d, for_step(k)) for k, t, d in STEPS], values=values,
                     error=str(e))
    run = engine.submit(answers)
    return RedirectResponse(f"/runs/{run.id}", status_code=303)


def _run_or_404(run_id: str):
    run = engine.get(run_id)
    if run is None:
        raise HTTPException(404, "결과를 찾을 수 없어요. 질문부터 다시 시작해 주세요.")
    return run


def _profile(a: dict) -> list[str]:
    keys = ("area", "era", "position", "extended", "window_replaced")
    return [label_of(k, a[k]) if a[k] != UNKNOWN else f"{BY_KEY[k].title.rstrip('?')}: 모름" for k in keys]


def _heat_ctx(run) -> dict:
    return dict(heat=cards.heat_cards(run.heat.result)) if run.heat.state == "done" else {}


def _air_ctx(run) -> dict:
    return dict(air=cards.air_cards(run.air.result, run.answers)) if run.air.state == "done" else {}


@app.get("/runs/{run_id}", response_class=HTMLResponse)
def result(request: Request, run_id: str):
    run = _run_or_404(run_id)
    answered = sum(1 for q in QUESTIONS if not q.required and run.answers[q.key] != UNKNOWN)
    total = sum(1 for q in QUESTIONS if not q.required)
    return _page(request, "result.html", run=run, profile=_profile(run.answers), answered=answered, total=total,
                 narrow=unanswered_priority(run.answers), not_answered=NOT_ANSWERED, **_heat_ctx(run),
                 **_air_ctx(run))


@app.get("/runs/{run_id}/part/{part}", response_class=HTMLResponse)
def result_part(request: Request, run_id: str, part: str):
    run = _run_or_404(run_id)
    if part == "heat":
        return _page(request, "partials/heat.html", run=run, **_heat_ctx(run))
    if part == "air":
        return _page(request, "partials/air.html", run=run, **_air_ctx(run))
    raise HTTPException(404)


@app.get("/api/runs/{run_id}")
def run_status(run_id: str):
    run = _run_or_404(run_id)
    st = run.status()
    st["errors"] = {k: getattr(run, k).error for k in ("heat", "air") if getattr(run, k).error}
    return JSONResponse(st)


@app.get("/evidence", response_class=HTMLResponse)
def evidence(request: Request):
    md = MarkdownIt("commonmark").enable("table")
    html = md.render((ROOT / "docs" / "logic-overview.md").read_text())
    return _page(request, "evidence.html", body=html)


@app.get("/design", response_class=HTMLResponse)
def design(request: Request):
    demo_q = dict(p5=10.0, median=20.0, p95=40.0)
    demo_air = dict(p5=1216.0, median=2173.0, p95=3011.0)
    return _page(request, "design.html", demo=cards.bar(demo_q, 0, 50, label="예시", unit="%"),
                 demo_air=cards.bar(demo_air, 400, 3500, kind="air", limit=1000, label="예시", unit="ppm"),
                 verdicts=[cards.verdict(demo_air, 1000), cards.verdict(dict(p5=800, median=1100, p95=1500), 1000),
                           cards.verdict(dict(p5=500, median=700, p95=900), 1000)],
                 spaces=range(10), sizes=("xs", "sm", "md", "lg", "xl", "2xl", "3xl"))
