"""Approval dates, floors and households per 동 for the complexes of scripts/fetch_kapt_energy.py.

The model's era key is the 사업계획승인 application date (건축물대장 표제부 pmsDay), which K-apt does not carry.
Only complexes that report heat in data/seoul_apt/raw/kapt_energy_monthly.jsonl (run scripts.fetch_kapt_energy
first). Per complex: K-apt basis (one call) and the registry title sheet of its lot (webapp.registry.find_lot: the K-apt
lot number, else a 법정동 scan). Only the fields the comparison needs are kept. Resumable; failures are recorded
and retried on the next run.

    uv run python -m scripts.fetch_dh_registry
"""

from __future__ import annotations

import json

from scripts.fetch_kapt_energy import OUT as ENERGY_OUT
from scripts.fetch_kapt_energy import target_codes
from scripts.fetch_seoul_apt_monthly import RAW, append, done_keys, record
from webapp import registry as rg

OUT = RAW / "dh_registry_titles.jsonl"
BASIS_KEEP = ("kaptCode", "kaptName", "kaptAddr", "doroJuso", "bjdCode", "codeHeatNm", "codeHallNm", "codeAptNm",
              "kaptUsedate", "kaptdaCnt", "kaptDongCnt", "kaptTopFloor", "kaptBaseFloor", "privArea",
              "kaptMparea60", "kaptMparea85", "kaptMparea135", "kaptMparea136")
TITLE_KEEP = ("dongNm", "bldNm", "mainPurpsCdNm", "etcPurps", "pmsDay", "stcnsDay", "useAprDay", "grndFlrCnt",
              "ugrndFlrCnt", "hhldCnt", "archArea", "totArea", "heit", "platGbCd", "bun", "ji")


def reporting() -> set[str]:
    """Complexes with heat in the K-apt energy file: only these need registry data (a 법정동 scan is costly)."""
    if not ENERGY_OUT.exists():
        return set()
    recs = map(json.loads, ENERGY_OUT.read_text(encoding="utf-8").splitlines())
    return {r["kaptCode"] for r in recs if float((r["response"]["body"].get("item") or {}).get("hheat") or 0) > 0}


def one(code: str, key: str) -> dict:
    it = rg.items(rg.call(rg.BASIS, dict(kaptCode=code), key))
    if not it:
        return {"kaptCode": code, "error": "no K-apt basis"}
    basis = it[0]
    try:
        lot, rows = rg.find_lot(basis, key)
    except rg.RegistryError as e:
        return {"kaptCode": code, "basis": {k: basis.get(k) for k in BASIS_KEEP}, "error": str(e)}
    rows = [{k: r.get(k) for k in TITLE_KEEP} for r in rows if int(r.get("hhldCnt") or 0) > 0]
    return {"kaptCode": code, "basis": {k: basis.get(k) for k in BASIS_KEEP}, "lot": lot, "title": rows}


def main() -> None:
    key = rg.load_key()
    if not key:
        raise SystemExit("DATA_GO_KR_KEY not found in .env")
    ok = done_keys(OUT, lambda r: r["kaptCode"] if "error" not in r else None) - {None}
    todo = [c for c in target_codes() if c in reporting() and c not in ok]
    print(f"{len(todo)} complexes to fetch ({len(ok)} already)", flush=True)
    for i, code in enumerate(todo, 1):
        try:
            rec = one(code, key)
        except rg.RegistryError as e:
            if "한도" in str(e):
                raise SystemExit("daily traffic limit reached; rerun tomorrow to resume")
            rec = {"kaptCode": code, "error": str(e)}
        append(OUT, rec)
        if i % 50 == 0:
            print(f"{i}/{len(todo)}", flush=True)
    # keep the last record per complex (an earlier failure is superseded by a later success)
    last = {}
    for line in OUT.read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        if rec["kaptCode"] not in last or "error" not in rec:
            last[rec["kaptCode"]] = rec
    OUT.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in last.values()), encoding="utf-8")
    record([OUT], {OUT.name: "https://www.data.go.kr/data/15058453/openapi.do (" + rg.BASIS + ") + "
                              "https://www.data.go.kr/data/15134735/openapi.do (BldRgstHubService/getBrTitleInfo)"})
    print("done", flush=True)


if __name__ == "__main__":
    main()
