"""Fetch Seoul apartment complex info and 2021 per-complex energy use.

Sources (public, no account or key):
- 서울 열린데이터광장 OA-15818 "서울시 공동주택 아파트 정보" (K-apt 기반 단지 정보)
- 서울부동산정보광장 "공동주택 에너지사용량" (2021, 단지·전용면적 구간별 전기/열 kWh/㎡·년)

Raw responses are stored unchanged under data/seoul_apt/raw/. Requests are
sequential with a delay so the public portal is not loaded heavily.

    uv run python -m scripts.fetch_seoul_apt_energy
"""

from __future__ import annotations

import hashlib
import json
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "seoul_apt" / "raw"
LAND = "https://land.seoul.go.kr"
ENERGY_PAGE = LAND + "/land/other/energyConsumption.do"
APT_CSV_URL = "https://datafile.seoul.go.kr/bigfile/iot/sheet/csv/download.do"
UA = "Mozilla/5.0 (indoor-air-lab research script)"
DELAY_S = 0.3


def _post(url: str, data: dict[str, str], referer: str) -> bytes:
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "User-Agent": UA,
            "Referer": referer,
            "X-Requested-With": "XMLHttpRequest",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        },
    )
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.read()
        except Exception:  # noqa: BLE001 - retry transient network errors
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)
    raise RuntimeError("unreachable")


def _land(path: str, data: dict[str, str]) -> dict:
    time.sleep(DELAY_S)
    return json.loads(_post(LAND + path, data, ENERGY_PAGE))


def fetch_apt_csv() -> Path:
    out = RAW / "seoul_openaptinfo_OA-15818.csv"
    if out.exists():
        return out
    raw = _post(
        APT_CSV_URL,
        {
            "srvType": "S",
            "infId": "OA-15818",
            "serviceKind": "0",
            "pageNo": "1",
            "ssUserId": "SAMPLE_VIEW",
            "strWhere": "",
            "strOrderby": "SN ASC",
            "filterCol": "필터선택",
            "txtFilter": "",
        },
        "https://data.seoul.go.kr/",
    )
    out.write_bytes(raw)  # original CP949 bytes
    return out


def fetch_energy() -> Path:
    out = RAW / "land_seoul_energy_2021.jsonl"
    done: set[str] = set()
    if out.exists():
        for line in out.read_text(encoding="utf-8").splitlines():
            done.add(json.loads(line)["complex"]["bldrgstPk"])
    sggs = [s for s in _land("/land/common/getSggList.do", {})["result"] if s["sggCd"] != "11000"]
    with out.open("a", encoding="utf-8") as fh:
        for sgg in sggs:
            dongs = _land("/land/common/getBjdongList.do", {"sggCd": sgg["sggCd"]})["result"]
            for dong in dongs:
                land_cd = sgg["sggCd"] + dong["bjdongCd"]
                complexes = _land(
                    "/land/other/getGreenApartList.do", {"landCd": land_cd, "orgBldNm": ""}
                )["result"]
                for c in complexes:
                    if c["bldrgstPk"] in done:
                        continue
                    rows = _land(
                        "/land/other/getGreenList.do",
                        {
                            "bldrgstPk": c["bldrgstPk"],
                            "bldNm": c["orgBldNm"],
                            "bobn": c["bobn"],
                            "bubn": c["bubn"],
                        },
                    )["result"]
                    rec = {
                        "sggCd": sgg["sggCd"],
                        "sggNm": sgg["sggNm"],
                        "bjdongCd": dong["bjdongCd"],
                        "bjdongNm": dong["bjdongNm"],
                        "complex": c,
                        "rows": rows,
                    }
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    fh.flush()
                    done.add(c["bldrgstPk"])
            print(f"{sgg['sggNm']}: {len(done)} complexes so far", flush=True)
    return out


def main() -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    files = [fetch_apt_csv(), fetch_energy()]
    prov = {
        "retrieved_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sources": {
            "seoul_openaptinfo_OA-15818.csv": "https://data.seoul.go.kr/dataList/OA-15818/S/1/datasetView.do",
            "land_seoul_energy_2021.jsonl": ENERGY_PAGE,
        },
        "sha256": {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in files},
    }
    (RAW / "provenance.json").write_text(json.dumps(prov, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(prov, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
