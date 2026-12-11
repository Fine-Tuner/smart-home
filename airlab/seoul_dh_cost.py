"""Seoul district heating, cost-based heat (docs/seoul-dh-cost-protocol.md, confirmed 2026-12-11).

Heat from the complex's heating charge (K-apt `heat`, won) instead of its metered quantity, so complexes whose `hheat`
is not heat (flow-metered, r ~ 0.018) can be compared too:

    q_c = (heat_Jan + heat_Feb - 2 * max(a, 0)) / P * 1163 / A      [kWh/m2, P in won/Gcal incl. VAT]

a = the fixed monthly part from heat = a + s * hheat over 2024-10..2025-04 (unit-free). P by supplier (address rule).
The model side is the saved 2026-12-09 prediction (artifacts/seoul-dh-model.json, original windows); it is not rerun.

    uv run python -m airlab.seoul_dh_cost
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict

import numpy as np

from airlab import seoul_dh as sd

# ---------------------------------------------------------------- suppliers (protocol §공급사 판정)
SEC_AREA = {"양천구": {"목동", "신정동", "신월동"},
            "강서구": {"마곡동", "가양동", "등촌동", "방화동", "화곡동", "내발산동", "외발산동"},
            "구로구": {"고척동"}, "노원구": {"상계동", "중계동", "하계동", "공릉동", "월계동"},
            "도봉구": {"도봉동", "창동"}, "중랑구": {"묵동", "신내동", "상봉동", "망우동"}, "성북구": {"장위동"}}
NARAE_AREA = {"강동구": {"강일동", "상일동", "고덕동", "둔촌동", "천호동", "성내동"}, "송파구": {"장지동", "거여동", "마천동"}}
GS_AREA = {"구로구": {"항동"}}
UNCERTAIN = {("서대문구", "남가좌동"), ("서대문구", "북가좌동"), ("금천구", "독산동"), ("동작구", "사당동"),
             ("성북구", "종암동"), ("성동구", "행당동")}  # district-heated but in no supplier's list -> KDHC, sensitivity SEC

# Jan-Feb 2025 residential prices, won per Gcal: (main incl. VAT, dearest incl. VAT, cheapest excl. VAT)
PRICE = {"KDHC": (123_552, 127_149, 112_320), "SEC": (133_496, 133_496, 121_360),
         "SEC_RENT": (113_289, 113_289, 102_990), "NARAE": (123_552, 123_552, 112_320),
         "GS": (127_149, 127_149, 115_590)}
KWH_PER_GCAL = 1163.0
FLOW_R = (0.008, 0.05)  # the flow-metered cluster of the unit check (protocol §이미 본 것)
OUT = sd.ART / "seoul-dh-cost.json"


def supplier(gu: str, dong: str, sale_type: str = "") -> str:
    gu, dong = gu.strip(), dong.strip()
    if dong in SEC_AREA.get(gu, set()):
        return "SEC_RENT" if sale_type.strip() == "임대" else "SEC"
    if dong in NARAE_AREA.get(gu, set()):
        return "NARAE"
    if dong in GS_AREA.get(gu, set()):
        return "GS"
    return "KDHC"


def fixed_part(months: dict[str, dict]) -> dict:
    """heat = a + s * hheat over the months with hheat > 0 (protocol §대상 b)."""
    pts = [(float(m.get("hheat") or 0), float(m.get("heat") or 0)) for ym, m in months.items() if ym in sd.MONTHS]
    pts = [(q, w) for q, w in pts if q > 0]
    if len(pts) < sd.MIN_MONTHS:
        return dict(ok=False, why=f"{len(pts)} months")
    q, w = np.array(pts).T
    s, a = np.polyfit(q, w, 1)
    return dict(ok=bool(s > 0), a=float(a), s=float(s), why="" if s > 0 else "slope <= 0")


def q_cost(jan: float, feb: float, a: float, area: float, sup: str) -> dict:
    main, dear, cheap = PRICE[sup]
    var = jan + feb - 2 * max(a, 0.0)
    return dict(q=var / main * KWH_PER_GCAL / area, lo=var / dear * KWH_PER_GCAL / area,
                hi=(jan + feb) / cheap * KWH_PER_GCAL / area)


def metering(unit: dict) -> str:
    if unit.get("unit"):
        return "heat"
    r = unit.get("r")
    return "flow" if r is not None and FLOW_R[0] <= r <= FLOW_R[1] else "other"


def complexes() -> list[dict]:
    kapt, energy, titles = sd.load_kapt(), sd.load_energy(), sd.load_titles()
    out = []
    for code, months in energy.items():
        k = kapt.get(code)
        if k is None or k["k-단지분류(아파트,주상복합등등)"] != "아파트" or k["k-난방방식"].strip() != "지역난방":
            continue
        g = lambda ym, f: float(months.get(ym, {}).get(f) or 0)  # noqa: E731
        hj, hf = g("202501", "hheat"), g("202502", "hheat")
        cj, cf = g("202501", "heat"), g("202502", "heat")
        n_pos = sum(1 for m in sd.MONTHS if g(m, "hheat") > 0)
        t = titles.get(code, {})
        comp = sd.composition(k, t) if "title" in t else None
        lot = t.get("lot") or {}
        priv = float(k.get("k-주거전용면적") or 0)
        gu, dong = k.get("주소(시군구)", "").strip(), k.get("주소(읍면동)", "").strip()
        sup = supplier(gu, dong, k.get("k-세대타입(분양형태)", ""))
        fp = fixed_part(months)
        unit = sd.unit_of(months)
        c = dict(code=code, name=k["k-아파트명"], gu=gu, dong=dong, supplier=sup, uncertain=(gu, dong) in UNCERTAIN,
                 sale=k.get("k-세대타입(분양형태)", "").strip(), magok=code in sd.MAGOK, priv_m2=priv, comp=comp,
                 metering=metering(unit), unit=unit, fixed=fp)
        why = []
        if not (hj > 0 and hf > 0 and n_pos >= sd.MIN_MONTHS):  # first comparison's condition 1
            why.append("months")
        if not (cj > 0 and cf > 0):  # a
            why.append("cost")
        if not fp["ok"]:  # b
            why.append("fit")
        elif fp["a"] > 0.5 * (cj + cf) / 2:  # c
            why.append("fixed part")
        if comp is None or not lot.get("same"):  # condition 3
            why.append("registry")
        elif comp["era"] is None:  # condition 4
            why.append("pre-1987" if comp["approval"] else "no approval date")
        if comp is not None and not comp["weights"]:
            why.append("no area bands")
        if priv <= 0:  # condition 5
            why.append("area")
        c["excluded"] = why
        if fp["ok"] and priv > 0 and cj > 0 and cf > 0:
            c.update(q_cost(cj, cf, fp["a"], priv, sup))
            if c["uncertain"] or sup == "SEC" and c["sale"] == "기타":
                alt = "SEC_RENT" if sup == "SEC" else "SEC"
                c["q_alt"] = q_cost(cj, cf, fp["a"], priv, alt)["q"]  # sensitivity price
        out.append(c)
    return out


def judged(cs: list[dict]) -> list[dict]:
    return [c for c in cs if not c["excluded"] and not c["magok"]]


def _group(c: dict) -> str | None:
    return sd.group_of(c["comp"]["era"])


def metrics(cs: list[dict], types: dict, qkey: str = "q") -> dict:
    rng = np.random.default_rng(sd.SEED + 11)
    by = defaultdict(list)
    for c in judged(cs):
        by[_group(c)].append(c)
    mvals = lambda g: np.array([sd.complex_model(c["comp"], types) for c in by[g]])  # noqa: E731
    q = lambda c: c.get(qkey, c["q"])  # noqa: E731  sensitivity key falls back to the main value
    out = {"n": {g: len(by[g]) for g in sd.GROUPS}, "C1": {}, "C2": {}}
    for g in sd.GROUPS:
        if not by[g]:
            continue
        lo, hi = float(np.median([c["lo"] for c in by[g]])), float(np.median([c["hi"] for c in by[g]]))
        m = np.median(mvals(g), axis=0)
        mlo, mhi = np.percentile(m, [5, 95])
        out["C1"][g] = dict(obs=[lo, float(np.median([q(c) for c in by[g]])), hi],
                            model=[float(mlo), float(np.median(m)), float(mhi)],
                            ratio_model_obs=float(np.median(m) / np.median([q(c) for c in by[g]])),
                            side=sd.overlap(lo, hi, mlo, mhi), judged=len(by[g]) >= sd.MIN_GROUP)
    new = [c for g in sd.NEW for c in by[g]]
    qn = np.array([q(c) for c in new])
    mn = np.median(np.vstack([mvals(g) for g in sd.NEW if by[g]]), axis=0)
    for name, g in (("C2a", "1990"), ("C2b", "2003")):
        est, lo, hi = sd.boot_ratio(np.array([q(c) for c in by[g]]), qn, rng)
        mr = np.median(mvals(g), axis=0) / mn
        mlo, mhi = np.percentile(mr, [5, 95])
        out["C2"][name] = dict(obs=[est, lo, hi], model=[float(mlo), float(np.median(mr)), float(mhi)],
                               side=sd.overlap(lo, hi, mlo, mhi),
                               judged=len(by[g]) >= sd.MIN_GROUP and len(new) >= sd.MIN_GROUP)
    return out


def reports(cs: list[dict], types: dict) -> dict:
    rng = np.random.default_rng(sd.SEED + 12)
    J = judged(cs)
    r: dict = {"C3_flow_over_heat": {}, "C4_cost_over_meter": {}}
    for g in ("1990", "2003"):
        f = [c for c in J if _group(c) == g and c["metering"] == "flow"]
        h = [c for c in J if _group(c) == g and c["metering"] == "heat"]
        if len(f) >= 3 and len(h) >= 3:
            est, lo, hi = sd.boot_ratio(np.array([c["q"] for c in f]), np.array([c["q"] for c in h]), rng)
            mr = (np.median([sd.complex_model(c["comp"], types) for c in f], axis=0)
                  / np.median([sd.complex_model(c["comp"], types) for c in h], axis=0))
            r["C3_flow_over_heat"][g] = dict(n=[len(f), len(h)], obs=[est, lo, hi],
                                             model=np.percentile(mr, [5, 50, 95]).tolist())
    for g in sd.GROUPS:
        h = [c for c in J if _group(c) == g and c["metering"] == "heat" and c["code"] in _METER]
        if h:
            ratio = [c["q"] / _METER[c["code"]] for c in h]  # cost-based ÷ metered (first comparison, main unit)
            r["C4_cost_over_meter"][g] = dict(n=len(h), p25_50_75=np.percentile(ratio, [25, 50, 75]).tolist())
    r["C5"] = dict(
        judged_by_group=Counter(_group(c) for c in J),
        judged_by_group_metering=Counter(f"{_group(c)}|{c['metering']}" for c in J),
        judged_by_supplier=Counter(c["supplier"] for c in J),
        exclusions=Counter(w for c in cs for w in c["excluded"] if not c["magok"]),
        fixed_part_per_m2_p25_50_75=np.percentile([c["fixed"]["a"] / c["priv_m2"] for c in J], [25, 50, 75]).tolist(),
        uncertain_judged=sum(c["uncertain"] for c in J))
    # sensitivities: uncertain-dong complexes at the SEC price, SEC "기타" complexes at the rental price
    r["sensitivity_alt_price"] = metrics(cs, types, qkey="q_alt")["C2"]
    r["R4_magok"] = {c["name"]: dict(q=[c["lo"], c["q"], c["hi"]], model=np.percentile(
        sd.complex_model(c["comp"], types), [5, 50, 95]).tolist()) for c in cs
        if c["magok"] and "q" in c and c["comp"] and c["comp"]["era"]}
    return r


_METER: dict[str, float] = {}  # metered q of the first comparison (artifacts/seoul-dh.json), for C4


def main() -> None:
    types = json.loads((sd.ART / "seoul-dh-model.json").read_text())["types"]
    first = json.loads((sd.ART / "seoul-dh.json").read_text())["complexes"]
    _METER.update({c["code"]: c["q"] for c in first if c.get("q") is not None})
    cs = complexes()
    out = {"protocol": "docs/seoul-dh-cost-protocol.md", "model_file": "seoul-dh-model.json",
           "metrics": metrics(cs, types), "reports": reports(cs, types),
           "complexes": [{k: v for k, v in c.items() if k != "comp"} | {"comp": c["comp"] and {
               k: v for k, v in c["comp"].items() if k != "weights"}} for c in cs]}
    OUT.write_text(json.dumps(out, indent=1, ensure_ascii=False, default=float))
    m = out["metrics"]
    print("n", m["n"])
    for k, v in {**m["C1"], **m["C2"]}.items():
        print(k, v)


if __name__ == "__main__":
    main()
