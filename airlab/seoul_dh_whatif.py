"""Post-hoc what-if for the Seoul district-heating comparison (docs/seoul-dh-results.md §사후): NOT a judged check.

Question: how much of the model's 1990 / 2009+ ratio (2.00 vs measured 1.32) goes away if the 1990 and 2003 homes
have replaced windows the way the window card computes them (airlab/answers_v1.py `window`: the outer window to the
replacement range 1.3-2.7, and the inner sash of an unextended balcony to min(inner, replacement))? The "창 교체함"
answer path (spec_v1.draw_building) replaces only the outer window; that is R3 of the protocol.

Same draws, households, seeds and complex compositions as airlab.seoul_dh; only the 1990/2003 window values change.
Nothing here changes the app, the spec or the saved model file.

    uv run python -m airlab.seoul_dh_whatif
"""

from __future__ import annotations

import json
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from airlab import seoul_dh as sd

OLD = (1990, 2003)
OUT = sd.ART / "seoul-dh-whatif.json"
MIX = (1.0, 0.9)  # share of homes with replaced windows: all, and the KIER-KICT 2002 survey's ~90 % for 20+ year-olds


def _card_buildings(era: int, window_replaced: bool, n_draws: int) -> list[dict]:
    blds = _ORIG(era, window_replaced, n_draws)
    if not window_replaced:
        return blds
    # card-style replacement: unextended (all pre-2009 homes here) -> the inner sash is replaced as well
    return [dict(b, u_win_ind=min(b["u_win_ind"], b["u_win_dir"])) for b in blds]


_ORIG = sd._buildings


def _init() -> None:
    sd._init()
    sd._buildings = _card_buildings  # type_job looks the function up at call time


def card_types(n_draws: int = sd.N_DRAWS, workers: int = 8) -> dict[str, list[float]]:
    jobs = [(e, p, q, end, True, d0, min(d0 + sd.CHUNK, n_draws), n_draws)
            for e in OLD for p in sd.PLANS for q in sd.POSITIONS for end in (False, True)
            for d0 in range(0, n_draws, sd.CHUNK)]
    vals: dict[tuple, np.ndarray] = {}
    with ProcessPoolExecutor(workers, initializer=_init) as ex:
        for key, d0, v, sec in ex.map(sd.type_job, jobs):
            arr = vals.setdefault(key, np.full(n_draws, np.nan))
            arr[d0:d0 + len(v)] = v
            print(f"{key} draws {d0}-{d0 + len(v) - 1}: median {np.median(v):.1f} ({sec:.0f}s)", flush=True)
    return {"|".join(map(str, k)): v.tolist() for k, v in vals.items()}


# ---------------------------------------------------------------- survey split (KICT 2002 report, pp. 9-15)
# 「노후건축물의 안전도 강화 및 에너지효율화를 위한 개ㆍ보수 전용창호 개발」(2002), <표 2-2> by 분양 평형대, shares of all
# households: none / full ("전면 개보수 (발코니, 거실, 방 등)") / partial ("부분 창호 개보수", mostly "거실 발코니만").
# Plan mapping (C): 59 m2 plan (분양 ~24-25평) <- 21-28평 groups; 84 m2 plan (분양 ~33-34평) <- 29-31평 groups.
SURVEY = {
    59.0: dict(n=370, none=49, full=53, partial=268),   # 21평 15/22/83, 26평 13/20/77, 28평 21/11/108
    84.0: dict(n=360, none=30, full=129, partial=201),  # 29평 5/23/32, 30평 9/53/78, 31평 16/53/91
}
_VARIANT = {"v": None}


def _variant_buildings(era: int, window_replaced: bool, n_draws: int) -> list[dict]:
    """The saved original-window draws (same envelope and households) with only the windows changed.
    full: outer and unextended inner sash replaced; inner: only the balcony-side (indirect) windows replaced."""
    blds = _ORIG(era, False, n_draws)
    lo, hi = sd.sv.era_ranges(era)["u_win_replaced"]
    out = []
    for i, b in enumerate(blds):
        u = float(np.random.default_rng([sd.SEED, era, 7, i]).uniform(lo, hi))
        b = dict(b, u_win_ind=min(b["u_win_ind"], u))
        if _VARIANT["v"] == "full":
            b["u_win_dir"] = u
        out.append(b)
    return out


def _init_variant(v: str) -> None:
    sd._init()
    _VARIANT["v"] = v
    sd._buildings = _variant_buildings


def variant_types(v: str, n_draws: int = sd.N_DRAWS, workers: int = 8) -> dict[str, list[float]]:
    jobs = [(e, p, q, end, False, d0, min(d0 + sd.CHUNK, n_draws), n_draws)  # wr False: same households as saved
            for e in OLD for p in sd.PLANS for q in sd.POSITIONS for end in (False, True)
            for d0 in range(0, n_draws, sd.CHUNK)]
    vals: dict[tuple, np.ndarray] = {}
    with ProcessPoolExecutor(workers, initializer=_init_variant, initargs=(v,)) as ex:
        for key, d0, vv, sec in ex.map(sd.type_job, jobs):
            arr = vals.setdefault(key, np.full(n_draws, np.nan))
            arr[d0:d0 + len(vv)] = vv
    print(f"variant {v} done", flush=True)
    return {"|".join(map(str, k)): v_.tolist() for k, v_ in vals.items()}


def survey_main() -> None:
    saved = json.loads((sd.ART / "seoul-dh-model.json").read_text())["types"]
    full, inner = variant_types("full"), variant_types("inner")
    cs = sd.complexes()
    out = {"note": "post-hoc what-if with the KICT 2002 survey split, not judged", "survey": {str(k): v for k, v in SURVEY.items()},
           "full_types": full, "inner_types": inner, "results": {}}
    for label, eras in (("1990 mixed, 2003 original (v1.1 draft rule)", (1990,)), ("1990 and 2003 mixed", OLD)):
        types = dict(saved)
        for k in full:  # keys "era|plan|pos|end|False" = the original-window keys of the saved file
            era, plan = int(k.split("|")[0]), float(k.split("|")[1])
            if era not in eras:
                continue
            s = SURVEY[plan]
            types[k] = ((s["none"] * np.array(saved[k]) + s["full"] * np.array(full[k])
                         + s["partial"] * np.array(inner[k])) / s["n"]).tolist()
        m = sd.metrics(cs, types)
        out["results"][label] = m
        print(label)
        for kk, v in {**m["D1"], **m["D2"]}.items():
            print(" ", kk, {x: v[x] for x in ("obs", "model", "side")})
    (sd.ART / "seoul-dh-whatif-survey.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))


def main() -> None:
    saved = json.loads((sd.ART / "seoul-dh-model.json").read_text())["types"]
    card = card_types()
    cs = sd.complexes()
    out = {"note": "post-hoc what-if, not judged (docs/seoul-dh-results.md)", "card_types": card, "results": {}}
    for share in MIX:
        types = dict(saved)
        for k, v in card.items():  # expected value over homes: share replaced (card-style), rest original
            orig = np.array(saved[k.rsplit("|", 1)[0] + "|False"])  # same unit type, original windows
            types[k] = (share * np.array(v) + (1 - share) * orig).tolist()
        m = sd.metrics(cs, types, window_replaced_old=True)
        out["results"][f"replaced_{share:.0%}"] = m
        print(f"replaced share {share:.0%}")
        for k, v in {**m["D1"], **m["D2"]}.items():
            print(" ", k, {kk: v[kk] for kk in ("obs", "model", "side")})
    OUT.write_text(json.dumps(out, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    import sys
    survey_main() if sys.argv[1:] == ["survey"] else main()
