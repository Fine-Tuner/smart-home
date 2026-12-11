"""Fetch monthly complex energy use (K-apt 공동주택 에너지 사용정보) for Seoul district- and central-heated apartments.

Source: data.go.kr 15012964, ApHusEnergyUseInfoOfferServiceV2/getHsmpApHusUsgQtyInfoSearchV2
(이용허락범위 제한 없음). One call = one complex-month. For Magok the heat quantity `hheat` equals the sum of
the household heat meters (docs/accuracy-next-steps.md §3). Needs DATA_GO_KR_KEY in .env; the key is never
written to outputs. Resumable; stops cleanly at the daily traffic limit (dev account 5,000/day) — rerun to resume.
Many complexes return all-zero records, so every complex is probed for 2025-01 first and only the reporting ones
get the other months.

    uv run python -m scripts.fetch_kapt_energy                       # winter 2024-25 (2024-10 .. 2025-04)
    uv run python -m scripts.fetch_kapt_energy --first 202310 --last 202404
"""

from __future__ import annotations

import argparse
import json

from airlab import seoul_apt as sa
from scripts.fetch_seoul_apt_monthly import RAW, append, call, done_keys, record

ENERGY = "ApHusEnergyUseInfoOfferServiceV2/getHsmpApHusUsgQtyInfoSearchV2"
OUT = RAW / "kapt_energy_monthly.jsonl"
SOURCE = "https://www.data.go.kr/data/15012964/openapi.do (" + ENERGY + ")"


def months(first: str, last: str) -> list[str]:
    y, m = int(first[:4]), int(first[4:])
    out = []
    while f"{y}{m:02d}" <= last:
        out.append(f"{y}{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def target_codes() -> list[str]:
    """Seoul apartments (단지분류 아파트) with district heating first, then central heating."""
    rows = [r for r in sa.load_kapt() if r["k-단지분류(아파트,주상복합등등)"] == "아파트"]
    by = {h: sorted(r["k-아파트코드"] for r in rows if r["k-난방방식"].strip() == h) for h in ("지역난방", "중앙난방")}
    return by["지역난방"] + by["중앙난방"]


PROBE = "202501"  # many complexes return all-zero records (they do not report): probe one month first


def reports(rec: dict) -> bool:
    it = rec["response"]["body"].get("item") or {}
    return any(float(it.get(k) or 0) != 0 for k in ("heat", "hheat", "elect", "helect"))


def fetch(jobs: list[tuple[str, str]], label: str) -> None:
    print(f"{label}: {len(jobs)} complex-months to fetch", flush=True)
    for i, (code, ym) in enumerate(jobs, 1):
        data = call(ENERGY, {"kaptCode": code, "reqDate": ym})
        if data is not None:
            append(OUT, {"kaptCode": code, "reqDate": ym, "response": data["response"]})
        if i % 100 == 0:
            print(f"{label}: {i}/{len(jobs)}", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--first", default="202410")
    ap.add_argument("--last", default="202504")
    args = ap.parse_args()
    codes = target_codes()
    done = done_keys(OUT, lambda r: (r["kaptCode"], r["reqDate"]))
    fetch([(c, PROBE) for c in codes if (c, PROBE) not in done], "probe " + PROBE)
    lines = OUT.read_text(encoding="utf-8").splitlines() if OUT.exists() else []
    recs = [json.loads(line) for line in lines if line]
    live = {r["kaptCode"] for r in recs if r["reqDate"] == PROBE and reports(r)}
    print(f"{len(live)} of {len(codes)} complexes report energy in {PROBE}", flush=True)
    done = {(r["kaptCode"], r["reqDate"]) for r in recs}
    fetch([(c, ym) for c in codes if c in live for ym in months(args.first, args.last) if (c, ym) not in done],
          "months")
    record([OUT], {OUT.name: SOURCE})
    print("done", flush=True)


if __name__ == "__main__":
    main()
