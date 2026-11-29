"""Magok M-Valley household heat data (Seoul OA-22837) joined to the building registry.

Protocol: docs/magok-rc-protocol.md. Raw ZIP: .cache/korea_apt/magok/home_energy_hourly.zip (not in git).
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import zipfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "korea_apt" / "raw"
CACHE = ROOT / ".cache" / "korea_apt" / "magok"
ZIP = CACHE / "home_energy_hourly.zip"
DAILY = CACHE / "daily_heat.npz"
DAY0 = dt.date(2025, 1, 1)
NDAYS = (dt.date(2025, 11, 25) - DAY0).days + 1
JAN_HOURS = 31 * 24
MAIN_BLOCKS = ("MG02", "MG03", "MG04", "MG14")  # 2014 completion, 2009-2010 permits
BLOCKS = MAIN_BLOCKS + ("MG09",)


@dataclass(frozen=True)
class Unit:
    block: str
    dong: str  # e.g. "0403" as in OA-22837 BUILDING_CD
    ho: str
    floor: int
    line: int
    area: float


def registry_units() -> dict[tuple[str, str, str], Unit]:
    """Private-area units from 건축물대장 전유부, keyed like OA-22837 (block, building code, room code)."""
    out = {}
    for block in BLOCKS:
        rows = json.loads((RAW / f"magok_{block}_getBrExposPubuseAreaInfo.json").read_text())
        area: dict[tuple[str, str], float] = {}
        floor: dict[tuple[str, str], int] = {}
        for r in rows:
            if r["exposPubuseGbCd"] != "1" or not r["hoNm"].isdigit():
                continue
            k = (r["dongNm"], r["hoNm"])
            area[k] = area.get(k, 0.0) + float(r["area"])
            floor[k] = int(r.get("flrNo") or int(r["hoNm"][:-2]))
        for (dong_nm, ho), a in area.items():
            code = "".join(ch for ch in dong_nm if ch.isdigit()).zfill(4)
            out[(block, code, ho.zfill(4))] = Unit(block, code, ho.zfill(4), floor[(dong_nm, ho)], int(ho[-2:]), round(a, 2))
    return out


def extract(zip_path: Path = ZIP, out: Path = DAILY) -> None:
    """One streaming pass: last HEAT_ACCUM per unit-day, and every hourly HEAT_ACCUM in January."""
    zf = zipfile.ZipFile(zip_path)
    reader = csv.reader(io.TextIOWrapper(zf.open(zf.namelist()[0]), encoding="utf-8-sig"))
    header = next(reader)
    col = {name: i for i, name in enumerate(header)}
    keys: dict[tuple[str, str, str], int] = {}
    day_val: list[np.ndarray] = []
    day_hour: list[np.ndarray] = []
    jan: list[np.ndarray] = []
    for row in reader:
        try:
            acc = float(row[col["HEAT_ACCUM"]])
        except ValueError:
            continue
        k = (row[col["BLCK_CD"]], row[col["BUILDING_CD"]], row[col["ROOM_CD"]])
        i = keys.get(k)
        if i is None:
            i = keys[k] = len(keys)
            day_val.append(np.full(NDAYS, np.nan))
            day_hour.append(np.full(NDAYS, -1, dtype=np.int16))
            jan.append(np.full(JAN_HOURS, np.nan, dtype=np.float32))
        ymd, hhmi = row[col["READ_YMD"]], row[col["READ_HHMI"]]
        d = (dt.date(int(ymd[:4]), int(ymd[4:6]), int(ymd[6:])) - DAY0).days
        if not 0 <= d < NDAYS:
            continue
        h = int(hhmi[:2])
        if h >= day_hour[i][d]:
            day_hour[i][d] = h
            day_val[i][d] = acc
        if d < 31:
            jan[i][d * 24 + h] = acc
    names = np.array(["|".join(k) for k in keys])
    np.savez_compressed(out, keys=names, day_end=np.array(day_val), day_end_hour=np.array(day_hour), jan_hourly=np.array(jan))


@dataclass
class HeatData:
    units: list[Unit]
    daily: np.ndarray  # (unit, day) heat used on each day; NaN when either day end is missing or implausible
    jan_hourly: np.ndarray  # (unit, hour) cumulative heat in January
    days: list[dt.date]
    day_end: np.ndarray  # (unit, day) last cumulative reading of each day

    def window(self, first: dt.date, last: dt.date) -> np.ndarray:
        """Heat over first..last from the cumulative counter: end(last) - end(first - 1 day)."""
        i0 = (first - DAY0).days - 1
        i1 = (last - DAY0).days
        if i0 < 0:
            raise ValueError("no counter reading before the first day")
        out = self.day_end[:, i1] - self.day_end[:, i0]
        out[out < 0] = np.nan
        return out


def load(path: Path = DAILY) -> HeatData:
    z = np.load(path)
    reg = registry_units()
    idx, units = [], []
    for i, name in enumerate(z["keys"]):
        u = reg.get(tuple(name.split("|")))
        if u is not None:
            idx.append(i)
            units.append(u)
    end = z["day_end"][idx]
    # day d heat = end(d) - end(d-1); day 0 has no previous end.
    daily = np.full_like(end, np.nan)
    daily[:, 1:] = end[:, 1:] - end[:, :-1]
    daily[daily < 0] = np.nan
    pos = np.where(daily > 0, daily, np.nan)
    has = np.isfinite(pos).any(axis=1)
    med = np.full((len(units), 1), np.inf)
    med[has, 0] = np.nanmedian(pos[has], axis=1)
    daily[daily > 50 * med] = np.nan
    days = [DAY0 + dt.timedelta(days=d) for d in range(end.shape[1])]
    return HeatData(units, daily, z["jan_hourly"][idx], days, end)


if __name__ == "__main__":
    extract()
    data = load()
    print(len(data.units), "units joined;", int(np.isfinite(data.daily).sum()), "unit-days")
