"""Fetch 2023 monthly gas use for a random sample of Seoul individual-heating apartments.

Follows docs/seoul-apt-monthly-protocol.md. Needs DATA_GO_KR_KEY in .env
(data.go.kr key approved for 공동주택 기본 정보제공 서비스 and 건축HUB 건물에너지정보 서비스).
The key is never written to disk outputs. Resumable: completed requests are skipped.

    uv run python -m scripts.fetch_seoul_apt_monthly
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from airlab import seoul_apt_monthly as sm

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "seoul_apt" / "raw"
API = "https://apis.data.go.kr/1613000/"
BASIS = "AptBasisInfoServiceV5/getAphusBassInfoV5"
GAS = "BldEngyHubService/getBeGasUsgInfo"
MONTHS = [f"2023{m:02d}" for m in range(1, 13)]
WORKERS = 1
MIN_INTERVAL_S = 0.4  # data.go.kr returns HTTP 429 under concurrent bursts


def load_key() -> str:
    for line in (ROOT / ".env").read_text().splitlines():
        if line.startswith("DATA_GO_KR_KEY="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("DATA_GO_KR_KEY not found in .env")


KEY = load_key()
LOCK = threading.Lock()
_last_call = [0.0]


def _pace() -> None:
    with LOCK:
        wait = _last_call[0] + MIN_INTERVAL_S - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.monotonic()


def call(path: str, params: dict[str, str]) -> dict:
    url = API + path + "?" + urllib.parse.urlencode(dict(params, serviceKey=KEY, _type="json"))
    last = ""
    for attempt in range(6):
        _pace()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (indoor-air-lab)"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                text = resp.read().decode("utf-8", "replace")
            if "LIMITED_NUMBER_OF_SERVICE_REQUESTS" in text:
                raise SystemExit(f"daily traffic limit reached on {path}; rerun tomorrow to resume")
            data = json.loads(text)
            if "response" not in data:  # gateway error envelope (e.g. SERVICETIMEOUT_ERROR)
                last = "gateway " + str(data)[:80]
            else:
                code = data["response"]["header"]["resultCode"]
                if code in ("00", "03"):  # 03 = no data
                    return data
                if code == "22":
                    raise SystemExit(f"daily traffic limit reached on {path}; rerun tomorrow to resume")
                last = f"resultCode {code}"
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            if "LIMITED_NUMBER_OF_SERVICE_REQUESTS" in body:
                raise SystemExit(f"daily traffic limit reached on {path}; rerun tomorrow to resume")
            last = f"HTTP {e.code}"
            if e.code == 429:
                time.sleep(20 * (attempt + 1))
                continue
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            last = type(e).__name__
        time.sleep(min(30, 2 ** attempt))
    print(f"giving up for now on {path} {params}: {last}", flush=True)
    return None


def append(path: Path, rec: dict) -> None:
    with LOCK, path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def done_keys(path: Path, key) -> set:
    if not path.exists():
        return set()
    return {key(json.loads(line)) for line in path.read_text(encoding="utf-8").splitlines() if line}


def fetch_basis(codes: list[str]) -> Path:
    out = RAW / "kapt_basis_v5.jsonl"
    done = done_keys(out, lambda r: r["kaptCode"])
    todo = [c for c in codes if c not in done]

    def one(code: str) -> None:
        data = call(BASIS, {"kaptCode": code})
        if data is None:
            return
        append(out, {"kaptCode": code, "response": data["response"]})

    with ThreadPoolExecutor(WORKERS) as ex:
        list(ex.map(one, todo))
    print(f"basis: {len(todo)} fetched, {len(done) + len(todo)} total", flush=True)
    return out


def fetch_gas(basis_path: Path) -> Path:
    out = RAW / "bld_gas_2023.jsonl"
    done = done_keys(out, lambda r: (r["kaptCode"], r["useYm"]))
    jobs = []
    for line in basis_path.read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        loc = sm.basis_location(rec["response"])
        if loc is None:
            continue
        for ym in MONTHS:
            if (rec["kaptCode"], ym) not in done:
                jobs.append((rec["kaptCode"], loc, ym))

    def one(job) -> None:
        code, (sigungu, bjdong, bun, ji), ym = job
        data = call(GAS, {"sigunguCd": sigungu, "bjdongCd": bjdong, "bun": bun, "ji": ji,
                          "useYm": ym, "numOfRows": "100", "pageNo": "1"})
        if data is None:
            return
        append(out, {"kaptCode": code, "useYm": ym, "response": data["response"]})

    with ThreadPoolExecutor(WORKERS) as ex:
        for i, _ in enumerate(ex.map(one, jobs), 1):
            if i % 500 == 0:
                print(f"gas: {i}/{len(jobs)}", flush=True)
    print(f"gas: {len(jobs)} fetched", flush=True)
    return out


def fetch_weather() -> Path:
    out = RAW / "openmeteo_seoul_2023.json"
    if not out.exists():
        url = ("https://archive-api.open-meteo.com/v1/archive?latitude=37.57&longitude=126.98"
               "&start_date=2023-01-01&end_date=2023-12-31&daily=temperature_2m_mean&timezone=Asia%2FSeoul")
        with urllib.request.urlopen(url, timeout=60) as resp:
            out.write_bytes(resp.read())
    return out


def main() -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    codes = sm.sample_codes()
    (RAW / "monthly_sample_codes.json").write_text(json.dumps(codes) + "\n")
    basis = fetch_basis(codes)
    gas = fetch_gas(basis)
    weather = fetch_weather()
    prov_path = RAW / "provenance.json"
    prov = json.loads(prov_path.read_text()) if prov_path.exists() else {"sources": {}, "sha256": {}}
    prov["monthly_retrieved_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    prov["sources"].update({
        basis.name: "https://www.data.go.kr/data/15058453/openapi.do (" + BASIS + ")",
        gas.name: "https://www.data.go.kr/data/15135963/openapi.do (" + GAS + ")",
        weather.name: "https://archive-api.open-meteo.com (ERA5-based, CC BY 4.0)",
    })
    for f in (basis, gas, weather, RAW / "monthly_sample_codes.json"):
        prov["sha256"][f.name] = hashlib.sha256(f.read_bytes()).hexdigest()
    prov_path.write_text(json.dumps(prov, ensure_ascii=False, indent=2) + "\n")
    print("done", flush=True)


if __name__ == "__main__":
    main()
