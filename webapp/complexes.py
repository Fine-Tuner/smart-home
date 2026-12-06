"""Seoul apartment complexes (서울 열린데이터광장 OA-15818, from K-apt): search by name or address, then fill the
completion date and keep the coordinates for today's weather. Local file, no API key.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

CSV = Path(__file__).resolve().parents[1] / "data" / "seoul_apt" / "raw" / "seoul_openaptinfo_OA-15818.csv"
BASIS = CSV.with_name("kapt_basis_v5.jsonl")  # K-apt basic info for a sample of complexes: top floor
SOURCE = "서울 열린데이터광장 공동주택 아파트 정보(K-apt)"


@dataclass(frozen=True)
class Complex:
    code: str
    name: str
    kind: str
    address: str
    dong: str
    heat: str  # 개별난방 | 지역난방 | 중앙난방 | 기타 | ""
    households: int
    completed: dt.date | None
    lat: float | None
    lon: float | None
    units_60: int  # households by exclusive area band
    units_85: int
    top_floor: int = 0  # 0 = unknown
    hall: str = ""  # K-apt 복도유형: 계단식 | 복도식 | 혼합식 | ""

    @property
    def built(self) -> str:
        return f"{self.completed:%Y-%m}" if self.completed else ""

    @property
    def summary(self) -> str:
        bits = [f"{self.completed:%Y년 %m월} 준공" if self.completed else "준공일 없음", self.heat or "난방 방식 없음",
                f"{self.households:,}세대" if self.households else "", f"최고 {self.top_floor}층" if self.top_floor else ""]
        return " · ".join(b for b in bits if b)


def _num(v: str) -> float | None:
    try:
        return float(v)
    except ValueError:
        return None


def _date(v: str) -> dt.date | None:
    try:
        return dt.date.fromisoformat(v[:10])
    except ValueError:
        return None


def _top_floors() -> dict[str, int]:
    out = {}
    if BASIS.exists():
        for line in BASIS.read_text().splitlines():
            item = (json.loads(line).get("response", {}).get("body") or {}).get("item") or {}
            if item.get("kaptCode") and item.get("kaptTopFloor"):
                out[item["kaptCode"]] = int(item["kaptTopFloor"])
    return out


@lru_cache(maxsize=1)
def load() -> dict[str, Complex]:
    out = {}
    top = _top_floors()
    with CSV.open(encoding="cp949", newline="") as f:
        for r in csv.DictReader(f):
            code = r["k-아파트코드"].strip()
            if not code:
                continue
            out[code] = Complex(
                code=code, name=r["k-아파트명"].strip(), kind=r["k-단지분류(아파트,주상복합등등)"].strip(),
                address=r["kapt도로명주소"].strip(), dong=f"{r['주소(시군구)']} {r['주소(읍면동)']}".strip(),
                heat=r["k-난방방식"].strip(), households=int(_num(r["k-전체세대수"]) or 0),
                completed=_date(r["k-사용검사일-사용승인일"]), lat=_num(r["좌표Y"]), lon=_num(r["좌표X"]),
                units_60=int(_num(r["k-전용면적별세대현황(60㎡이하)"]) or 0),
                units_85=int(_num(r["k-전용면적별세대현황(60㎡~85㎡이하)"]) or 0), top_floor=top.get(code, 0),
                hall=r.get("k-복도유형", "").strip())
    return out


def _norm(s: str) -> str:
    return "".join(s.split()).lower()


def search(q: str, limit: int = 8) -> list[Complex]:
    """Name matches first (prefix before substring), then address or 동 matches. Spaces are ignored."""
    key = _norm(q)
    if len(key) < 2:
        return []
    scored = []
    for c in load().values():
        name, place = _norm(c.name), _norm(c.address + c.dong)
        if name.startswith(key):
            rank = 0
        elif key in name:
            rank = 1
        elif key in place:
            rank = 2
        else:
            continue
        scored.append((rank, -c.households, c.name, c))
    scored.sort(key=lambda t: t[:3])
    return [t[3] for t in scored[:limit]]


def get(code: str) -> Complex | None:
    return load().get(code) if code else None
