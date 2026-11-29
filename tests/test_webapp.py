import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from webapp import cards, main
from webapp.engine import AIR_KEYS, HEAT_KEYS, Engine, InputError, key_of, parse, to_engine
from webapp.questions import QUESTIONS

ART = Path(__file__).resolve().parents[1] / "artifacts"


def test_parse_defaults_and_rejects_unknown_values():
    a = parse({})
    assert a["era"] == "2009" and a["area"] == "84" and a["comfort"] == ""
    with pytest.raises(InputError):
        parse({"comfort": "hot"})
    with pytest.raises(InputError):
        parse({"era": ""})  # required


def test_to_engine_maps_answers():
    a = parse({"era": "1990", "extended": "", "vent": "long", "airing": "2x10", "closed_rooms": "1", "door": "open"})
    home, hh, habits = to_engine(a)
    assert home.year == 1990 and home.extended is False  # pre-2009 default: not extended
    assert hh.vent_use == pytest.approx(8 / 24) and hh.closed_rooms == 1 and hh.comfort is None
    assert habits.airing == (2, 10) and habits.door == "open" and habits.stove is None


def test_heat_key_ignores_air_answers():
    a, b = parse({}), parse({"door": "open"})
    assert key_of(a, HEAT_KEYS) == key_of(b, HEAT_KEYS)
    assert key_of(a, AIR_KEYS) != key_of(b, AIR_KEYS)


def test_verdict_rule():
    assert cards.verdict(dict(p5=1100, median=1500, p95=2000), 1000)["key"] == "over"
    assert cards.verdict(dict(p5=800, median=1100, p95=1500), 1000)["key"] == "mixed"
    assert cards.verdict(dict(p5=500, median=700, p95=900), 1000)["key"] == "under"


def test_bar_positions_clamped():
    b = cards.bar(dict(p5=-5, median=20, p95=80), 0, 50, limit=25)
    assert b["lo"] == 0 and b["hi"] == 100 and b["mid"] == 40 and b["thr"] == 50


@pytest.mark.skipif(not (ART / "answer-cards-v1.json").exists(), reason="run airlab.answers_v1 first")
def test_heat_cards_from_reference_output():
    for out in json.loads((ART / "answer-cards-v1.json").read_text()):
        vm = cards.heat_cards(out)
        meds = [float(r["value"].rstrip("%")) for r in vm["ranking"]]
        assert meds == sorted(meds, reverse=True)
        assert {c["id"] for c in vm["cards"]} >= {"away-days", "setpoint", "ventilation", "windows"}


@pytest.mark.skipif(not (ART / "iaq-v0.json").exists(), reason="run airlab.iaq_v0 first")
def test_air_cards_from_reference_output():
    run = json.loads((ART / "iaq-v0.json").read_text())["runs"][0]
    vm = cards.air_cards(dict(metrics=run["metrics"], mech_installed=False, tdr=[0.26, 0.40]), parse({}))
    ids = {c["id"] for c in vm["cards"]}
    assert {"door", "cooking"} <= ids


def _fake_heat(_a):
    return json.loads((ART / "answer-cards-v1.json").read_text())[0]


def _fake_air(_a):
    m = json.loads((ART / "iaq-v0.json").read_text())["runs"][0]["metrics"]
    return dict(metrics=m, mech_installed=True, tdr=[0.25, 0.26])


@pytest.mark.skipif(not (ART / "answer-cards-v1.json").exists() or not (ART / "iaq-v0.json").exists(),
                    reason="reference outputs missing")
def test_pages_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "engine", Engine(cache=tmp_path, heat=_fake_heat, air=_fake_air))
    client = TestClient(main.app)
    for path in ("/", "/start", "/evidence", "/design"):
        assert client.get(path).status_code == 200, path
    r = client.post("/runs", data={"era": "2009", "area": "84", "position": "mid", "end_unit": "no"},
                    follow_redirects=False)
    assert r.status_code == 303
    url = r.headers["location"]
    run_id = url.rsplit("/", 1)[1]
    for _ in range(100):
        st = client.get(f"/api/runs/{run_id}").json()
        if st["done"]:
            break
        time.sleep(0.05)
    assert st["heat"] == "done" and st["air"] == "done"
    page = client.get(url).text
    assert "효과 큰 순서" in page and "잘 때 안방 문" in page and "답하면 범위가 좁아지는 질문" in page
    assert client.get(f"/runs/{run_id}/part/air").status_code == 200
    assert client.post("/runs", data={"comfort": "hot"}).status_code == 200  # re-renders the form with an error
    assert client.get("/runs/doesnotexist").status_code == 404


def test_every_question_has_a_step():
    assert {q.step for q in QUESTIONS} == {"home", "heat", "air"}
