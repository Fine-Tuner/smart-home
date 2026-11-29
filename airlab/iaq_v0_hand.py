"""Hand calculations behind docs/iaq-spec-v0.md §6.

Not the IAQ model: well-mixed one- or two-zone balances with values from the v0 parameter tables, used to check
that each answer card's conclusion holds across the whole range before any model code is written.

    uv run python -m airlab.iaq_v0_hand
"""
from __future__ import annotations

import math

CEILING_H = 2.3  # m, same as airlab.apt_rc
AREA = 84.0  # m2
V_UNIT = AREA * CEILING_H
V_BED = AREA * 0.17 * CEILING_H  # master bedroom zone share (model-spec-v1 §1.1)
V_LIVING = AREA * 0.38 * CEILING_H
C_OUT = 450.0  # ppm, Seoul winter (§2.1)
T_FACTOR = 295 / 273  # Persily & de Jonge 2017 table is at 273 K and 101 kPa (ideal gas: x T/273 x 101/P)

# L/s at 273 K, 1.0 MET (asleep), Persily & de Jonge 2017 Table 4
CO2_SLEEP = {"male_30_50": 0.0037, "female_30_50": 0.0029, "male_11_16": 0.0034, "male_3_6": 0.0019}

# Gas burner combustion per kW of HHV input, Korean city gas (CH4 90.8%, HHV 43.8 MJ/Nm3): stoichiometry
GAS_CO2_M3H_PER_KW = 0.100  # m3/h at 20 C
GAS_H2O_GH_PER_KW = 141.0  # g/h


def co2_m3h(*people: str) -> float:
    return sum(CO2_SLEEP[p] for p in people) * T_FACTOR * 3.6  # L/s -> m3/h


def bedroom_wake_co2(gen_m3h: float, infil: float, door: float, mech: float = 0.0, hours: float = 7.5,
                     c0: float = 800.0) -> float:
    """Closed two-zone night: bedroom with sleepers, rest of the unit empty. door = exchange flow m3/h."""
    v_rest = V_UNIT - V_BED
    q_bed, q_rest = (infil + mech) * V_BED, (infil + mech) * v_rest
    cb = cr = c0
    dt = 1 / 60
    for _ in range(int(hours / dt)):
        dcb = (gen_m3h * 1e6 - q_bed * (cb - C_OUT) - door * (cb - cr)) / V_BED
        dcr = (-q_rest * (cr - C_OUT) - door * (cr - cb)) / v_rest
        cb, cr = cb + dcb * dt, cr + dcr * dt
    return cb


def de_gids_phaff(area: float, u10: float, height: float, d_t: float) -> float:
    """Single-sided window airflow m3/h (EN 15242 form; overestimates in about half the cases)."""
    return 0.5 * area * math.sqrt(0.001 * u10**2 + 0.0035 * height * d_t + 0.01) * 3600


def p_sat(t: float) -> float:
    return 610.94 * math.exp(17.625 * t / (t + 243.04))


def main() -> None:
    two = co2_m3h("male_30_50", "female_30_50")
    three_teen = co2_m3h("male_30_50", "female_30_50", "male_11_16")
    three_small = co2_m3h("male_30_50", "female_30_50", "male_3_6")
    print(f"unit {V_UNIT:.0f} m3, master bedroom {V_BED:.1f} m3, living {V_LIVING:.1f} m3")

    print("\n[A] master bedroom CO2 at wake (ppm), 2 adults asleep 7.5 h, start 800 ppm, ventilation unit off")
    doors = (0, 10, 30, 100, 300)
    print("infil\\door m3/h " + " ".join(f"{d:>6}" for d in doors))
    for a in (0.05, 0.1, 0.2, 0.3, 0.4):
        print(f"{a:<15} " + " ".join(f"{bedroom_wake_co2(two, a, d):>6.0f}" for d in doors))
    print("ventilation unit on, delivered 0.35/0.5/0.7 ach, infil 0.1, door closed (10 m3/h):",
          [round(bedroom_wake_co2(two, 0.1, 10, m)) for m in (0.35, 0.5, 0.7)])
    for label, gen in (("child 3-6", three_small), ("child 11-16", three_teen)):
        print(f"2 adults + {label} (check vs 2,500 ppm report), door 10 m3/h, infil 0.05/0.1/0.2/0.3:",
              [round(bedroom_wake_co2(gen, a, 10)) for a in (0.05, 0.1, 0.2, 0.3)])

    print("\n[A2] one-at-a-time around 2 adults, infil 0.2, door 10 m3/h")
    base = dict(gen_m3h=two, infil=0.2, door=10.0)

    def oat(**k: float) -> int:
        return round(bedroom_wake_co2(**{**base, **k}))

    print(f"  base {oat()}; sleepers 1/3: {oat(gen_m3h=co2_m3h('male_30_50'))}/{oat(gen_m3h=three_teen)};"
          f" infil 0.05/0.4: {oat(infil=0.05)}/{oat(infil=0.4)}; door 0/30/100: {oat(door=0)}/{oat(door=30)}/"
          f"{oat(door=100)}; generation x0.8/x1.1: {oat(gen_m3h=two * 0.8)}/{oat(gen_m3h=two * 1.1)};"
          f" start 600/1000: {oat(c0=600)}/{oat(c0=1000)}")

    print("\n[B] window airing, single-sided, h 1.5 m, dT 20 K")
    for area in (0.4, 0.9):
        for u in (1, 3):
            q = de_gids_phaff(area, u, 1.5, 20)
            print(f"  open {area} m2, wind {u} m/s: {q:.0f} m3/h = {q / V_LIVING:.1f} ach of living zone")
    for ach in (3, 5, 8):
        frac = 1 - math.exp(-ach / 6)
        kwh = frac * V_LIVING * 1.2 * 1005 * 25 / 3.6e6
        print(f"  10 min at {ach} ach: {frac:.0%} of living-zone air replaced, air-only heat {kwh:.2f} kWh (dT 25 K)")
    print(f"  one whole-unit air change at dT 20 K: {V_UNIT * 1.2 * 1005 * 20 / 3.6e6:.2f} kWh;"
          f" mean heating day (71 kWh/m2 over 83 days): {AREA * 71 / 83:.0f} kWh")

    print("\n[C] PM2.5 steady indoor/outdoor ratio, windows closed, no indoor source")
    for a in (0.1, 0.3):
        for p, k in ((0.8, 0.4), (0.94, 0.2), (1.0, 0.1)):
            print(f"  infil {a}, P {p}, k {k}: {p * a / (a + k):.2f}")
    for eta in (0.6, 0.9):
        a, p, k, m = 0.1, 0.94, 0.2, 0.5
        print(f"  + ventilation unit 0.5 ach, filter {eta:.0%}: {(p * a + m * (1 - eta)) / (a + m + k):.2f}")

    print("\n[D] cooking 12 min into the living zone, removal 0.5 /h, rise after 12 min (ug/m3)")
    for e in (1, 3.7, 10, 20):
        row = []
        for capture in (0.0, 0.85):
            c, dt = 0.0, 1 / 60
            for _ in range(12):
                c += e * 60 * (1 - capture) * 1000 / V_LIVING * dt - 0.5 * c * dt
            row.append(f"{c:.0f}")
        print(f"  {e} mg/min: no hood {row[0]}, hood 85% {row[1]}")

    print("\n[F] one gas burner 20 min into the living zone (73 m3), removal 0.2 /h, rise at the end")
    for kw in (2.9, 3.5, 4.65):
        for capture in (0.0, 0.6):
            c = w = 0.0
            dt = 1 / 60
            for _ in range(20):
                c += (kw * GAS_CO2_M3H_PER_KW * (1 - capture) * 1e6 / V_LIVING - 0.2 * c) * dt
                w += (kw * GAS_H2O_GH_PER_KW * (1 - capture) / V_LIVING - 0.2 * w) * dt
            rh = w / 19.4  # saturation vapour density at 22 C, g/m3
            print(f"  {kw} kW, hood capture {capture:.0%}: CO2 +{c:.0f} ppm, vapour +{w:.1f} g/m3 (= +{rh:.0%} RH at 22 C)")

    print("\n[E] indoor RH limit at a cold spot: surface T = Tin - TDR (Tin - Tout); mould 80% / condensation 100%")
    for t_in in (20, 22, 24):
        for t_out in (-5, -10):
            cells = []
            for tdr in (0.18, 0.24, 0.26, 0.33, 0.40):
                ts = t_in - tdr * (t_in - t_out)
                cells.append(f"{tdr}:{0.8 * p_sat(ts) / p_sat(t_in):.0%}/{p_sat(ts) / p_sat(t_in):.0%}")
            print(f"  Tin {t_in} Tout {t_out}  " + "  ".join(cells))


if __name__ == "__main__":
    main()
