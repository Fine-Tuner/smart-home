"""Magok occupancy / heating-type experiment (docs/magok-occupancy-protocol.md).

Stage 0 only for now: hourly electricity, water and hot water per unit for January-February 2025, occupancy rules,
and checks that use electricity and water alone. Heat is extracted too, but stage 0 never reports it by group.

    uv run python -m airlab.magok_occupancy extract   # one pass over the raw ZIP
    uv run python -m airlab.magok_occupancy stage0
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import sys
import zipfile

import numpy as np

from airlab.magok_data import CACHE, DAY0, MAIN_BLOCKS, ZIP, load
from airlab.magok_rc import classify
from airlab.magok_shade import rel_floor

HOURLY = CACHE / "hourly_janfeb.npz"
NDAYS = 59  # 2025-01-01 .. 02-28
NH = NDAYS * 24
CHANNELS = ("ELEC_INTER", "WTR_INTER", "HOTWTR_INTER", "HEAT_INTER")
ELEC_MAX = 10.0  # kWh in one hour; above this the reading is a catch-up after a gap
HEAT_MAX = 0.05  # meter units (~50 kWh) in one hour; HEAT_INTER has rare spikes far above the cumulative counter
FIRST, LAST = dt.date(2025, 1, 2), dt.date(2025, 2, 28)
HOLIDAY = (dt.date(2025, 1, 25), dt.date(2025, 1, 30))
THRESHOLDS = (0.1, 0.2, 0.3)
THR = 0.2
OUT = "artifacts/magok-occupancy-stage0.json"


def extract() -> None:
    """Index k holds use during the hour starting DAY0 + k hours (a reading stamped hh:00 covers the hour before)."""
    zf = zipfile.ZipFile(ZIP)
    reader = csv.reader(io.TextIOWrapper(zf.open(zf.namelist()[0]), encoding="utf-8-sig"))
    col = {name: i for i, name in enumerate(next(reader))}
    ci = [col[c] for c in CHANNELS]
    keys: dict[tuple[str, str, str], int] = {}
    arrs: list[np.ndarray] = []
    stop = (dt.date(2025, 3, 1) - DAY0).days
    for row in reader:
        ymd = row[col["READ_YMD"]]
        d = (dt.date(int(ymd[:4]), int(ymd[4:6]), int(ymd[6:])) - DAY0).days
        if d > stop:
            break  # the file is sorted by date
        k = d * 24 + int(row[col["READ_HHMI"]][:2]) - 1
        if not 0 <= k < NH:
            continue
        key = (row[col["BLCK_CD"]], row[col["BUILDING_CD"]], row[col["ROOM_CD"]])
        i = keys.get(key)
        if i is None:
            i = keys[key] = len(keys)
            arrs.append(np.full((len(CHANNELS), NH), np.nan, dtype=np.float32))
        for c, j in enumerate(ci):
            try:
                arrs[i][c, k] = float(row[j])
            except ValueError:
                pass
    names = np.array(["|".join(k) for k in keys])
    np.savez_compressed(HOURLY, keys=names, hourly=np.stack(arrs), channels=np.array(CHANNELS))
    print(len(names), "units,", NH, "hours")


def joined(units) -> np.ndarray:
    """(unit, channel, hour) aligned with magok_data.load() unit order; NaN where the unit is missing."""
    z = np.load(HOURLY)
    pos = {name: i for i, name in enumerate(z["keys"])}
    out = np.full((len(units), len(CHANNELS), NH), np.nan, dtype=np.float32)
    for r, u in enumerate(units):
        i = pos.get(f"{u.block}|{u.dong}|{u.ho}")
        if i is not None:
            out[r] = z["hourly"][i]
    elec = out[:, 0]
    elec[(elec < 0) | (elec > ELEC_MAX)] = np.nan
    for c in (1, 2):
        out[:, c][out[:, c] < 0] = np.nan
    heat = out[:, 3]
    heat[(heat < 0) | (heat > HEAT_MAX)] = np.nan
    return out


def day_index(d: dt.date) -> int:
    return (d - DAY0).days


def classification_days() -> list[int]:
    days = []
    for i in range(NDAYS):
        d = DAY0 + dt.timedelta(days=i)
        if FIRST <= d <= LAST and not HOLIDAY[0] <= d <= HOLIDAY[1] and d.weekday() < 5:
            days.append(i)
    return days


def occupancy(h: np.ndarray, base: np.ndarray, thr: float):
    """Returns active (unit, day, hour) as float (NaN unknown), whole-day absence (unit, day) and away (unit, day, hour)."""
    elec, wtr, hot = (h[:, c].reshape(len(h), NDAYS, 24) for c in range(3))
    known = np.isfinite(elec)
    act = (elec >= base[:, None, None] + thr - 1e-6) | (np.nan_to_num(wtr) > 0) | (np.nan_to_num(hot) > 0)
    active = np.where(known | act, act.astype(float), np.nan)
    absent_day = (np.isfinite(active).all(2)) & (np.nan_to_num(active, nan=1).sum(2) == 0)
    away = np.zeros(active.shape, dtype=bool)
    idle = active == 0  # NaN breaks a run
    for hr0 in range(8, 22):
        for hr1 in range(hr0 + 4, 23):
            run = idle[:, :, hr0:hr1].all(2)
            away[:, :, hr0:hr1] |= run[:, :, None]
    away |= absent_day[:, :, None]
    return active, absent_day, away


def stage0() -> None:
    data = load()
    pos, gid, _ = classify(data)
    relf = rel_floor(data, gid)
    block = np.array([u.block for u in data.units])
    h = joined(data.units)
    cdays = classification_days()
    d0, d1 = day_index(FIRST), day_index(LAST)
    heat_complete = np.isfinite(data.daily[:, d0:d1 + 1]).all(1)  # selection only; heat values are not used
    elec_cls = h[:, 0].reshape(len(h), NDAYS, 24)[:, cdays]
    elec_ok = np.isnan(elec_cls).mean((1, 2)) < 0.05
    target = (pos == "mid") & (relf > 0.25) & heat_complete & elec_ok
    night = elec_cls[:, :, 2:5].reshape(len(h), -1)
    base = np.nanpercentile(np.where(np.isfinite(night), night, np.nan), 25, axis=1)
    out: dict = {"protocol": "docs/magok-occupancy-protocol.md", "stage": 0, "threshold_kwh": THR,
                 "classification_weekdays": len(cdays),
                 "selection": {"main_mid_rel_gt_0_25": int(np.sum(np.isin(block, MAIN_BLOCKS) & (pos == "mid") & (relf > 0.25))),
                               "main_target": int(np.sum(target & np.isin(block, MAIN_BLOCKS))),
                               "mg09_target": int(np.sum(target & (block == "MG09")))},
                 "night_base_kwh": {"P10_P50_P90": np.nanpercentile(base[target], [10, 50, 90]).round(3).tolist()}}
    groups: dict[float, np.ndarray] = {}
    for thr in THRESHOLDS:
        active, absent_day, away = occupancy(h, base, thr)
        ac, ab, aw = active[:, cdays], absent_day[:, cdays], away[:, cdays]
        vacant = ab.mean(1) >= 0.5
        day_away = aw[:, :, 10:17].mean((1, 2))
        main = target & np.isin(block, MAIN_BLOCKS) & ~vacant
        q1, q2 = np.quantile(day_away[main], [1 / 3, 2 / 3])
        grp = np.full(len(h), -1)
        sel = target & ~vacant
        grp[sel] = np.digitize(day_away[sel], [q1, q2], right=True)  # 0 always home, 1 middle, 2 away by day
        groups[thr] = grp
        present = ~aw  # hour-level presence state
        prof = np.nanmean(np.where(np.isfinite(ac), present, np.nan)[target & ~vacant], axis=(0, 1))
        any_day_presence = (present[:, :, 10:17] & np.isfinite(ac[:, :, 10:17])).any((1, 2))
        r: dict = {
            "vacant_main": int(np.sum(target & np.isin(block, MAIN_BLOCKS) & vacant)),
            "vacant_mg09": int(np.sum(target & (block == "MG09") & vacant)),
            "tercile_cuts_day_away_share": [round(float(q1), 3), round(float(q2), 3)],
            "day_away_share_P10_P50_P90_main": np.percentile(day_away[main], [10, 50, 90]).round(3).tolist(),
            "check_a_share_with_weekday_daytime_presence": round(float(any_day_presence[target & ~vacant].mean()), 3),
            "presence_by_hour": prof.round(3).tolist(),
            "check_b_day_10_17": round(float(prof[10:17].mean()), 3),
            "check_b_evening_19_22": round(float(prof[19:22].mean()), 3),
            "active_hour_share": round(float(np.nanmean(ac[target])), 3),
        }
        r["check_a_pass"] = r["check_a_share_with_weekday_daytime_presence"] >= 0.9
        r["check_b_pass"] = r["check_b_day_10_17"] < r["check_b_evening_19_22"]
        for name, blocks in (("main", MAIN_BLOCKS), ("mg09", ("MG09",))):
            m = np.isin(block, blocks)
            r[f"group_counts_{name}"] = [int(np.sum(m & (grp == g))) for g in range(3)]
        # holiday groups (electricity and water only)
        hol = [day_index(HOLIDAY[0]) + i for i in range(6)]
        core = [day_index(dt.date(2025, 1, 26)) + i for i in range(4)]
        away_hol = absent_day[:, core].sum(1) >= 3
        home_hol = absent_day[:, hol].sum(1) == 0
        for name, blocks in (("main", MAIN_BLOCKS), ("mg09", ("MG09",))):
            m = np.isin(block, blocks) & target & ~vacant
            r[f"holiday_absent_{name}"] = int(np.sum(m & away_hol))
            r[f"holiday_present_{name}"] = int(np.sum(m & home_hol))
        # household-size proxy: hot water per day by group (not heat)
        hot = np.nansum(h[:, 2].reshape(len(h), NDAYS, 24)[:, cdays], axis=(1, 2)) / len(cdays)
        m = np.isin(block, MAIN_BLOCKS)
        r["hot_water_per_day_median_by_group_main"] = [round(float(np.median(hot[m & (grp == g)])), 3) for g in range(3)]
        out[f"thr_{thr}"] = r
    ref = groups[THR]
    out["tercile_agreement_vs_0.2"] = {
        str(t): round(float(np.mean(groups[t][ref >= 0] == ref[ref >= 0])), 3) for t in THRESHOLDS if t != THR}
    out["pass"] = out[f"thr_{THR}"]["check_a_pass"] and out[f"thr_{THR}"]["check_b_pass"]
    np.savez_compressed(CACHE / "occupancy_groups.npz", keys=np.array([f"{u.block}|{u.dong}|{u.ho}" for u in data.units]),
                        group=ref, base=base)
    with open(OUT, "w") as f:
        json.dump(out, f, indent=1, ensure_ascii=False)
    print(json.dumps({k: v for k, v in out.items() if not k.startswith("thr_")}, indent=1, ensure_ascii=False))
    for t in THRESHOLDS:
        r = out[f"thr_{t}"]
        print(t, {k: v for k, v in r.items() if k != "presence_by_hour"})
    print("presence by hour (0.2):", out[f"thr_{THR}"]["presence_by_hour"])


if __name__ == "__main__":
    {"extract": extract, "stage0": stage0}[sys.argv[1]]()
