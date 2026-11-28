"""Local-only computational workbench. No shell or file mutation API."""
from __future__ import annotations

import argparse
import gzip
import json
import math
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

from .cfd import ROOT
from .experiment import DEFAULT, FLOWS, Laboratory


def number(payload,key,low,high,default):
    value = payload.get(key,default)
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{key}: expected a number in [{low}, {high}]")
    return value


def configuration(payload):
    config = {key:payload.get(key,value) for key,value in DEFAULT.items()}
    for key in ("flow_before","flow_after"):
        config[key] = number(payload,key,.5,1.5,DEFAULT[key])
        if config[key] not in FLOWS: raise ValueError(f"{key}: choose 0.5, 1, or 1.5")
    limits = dict(flow_minute=(5,55),source_minute=(5,55),source_x=(.5,8.5),source_y=(.3,2.7),rate_before=(0,72),rate_after=(0,72),noise=(0,100),model_factor=(.75,1.25))
    for key,(low,high) in limits.items(): config[key] = number(payload,key,low,high,DEFAULT[key])
    for key in ("flow_minute","source_minute"):
        if int(config[key]) != config[key]: raise ValueError(f"{key}: whole minutes only")
    return config


def serve(port=8765):
    lab = Laboratory()
    lab.modes = np.load(ROOT/"artifacts/rom.npz")["modes"]
    lock = threading.Lock()
    search_cache = {}

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self,*args,**kwargs): super().__init__(*args,directory=str(ROOT/"web"),**kwargs)

        def json_response(self,value,status=200):
            raw = json.dumps(value,allow_nan=False,separators=(",",":")).encode()
            compressed = len(raw)>4096 and "gzip" in self.headers.get("Accept-Encoding","")
            content = gzip.compress(raw) if compressed else raw
            self.send_response(status)
            self.send_header("Content-Type","application/json; charset=utf-8")
            self.send_header("Cache-Control","no-store")
            if compressed: self.send_header("Content-Encoding","gzip")
            self.send_header("Content-Length",str(len(content)))
            self.end_headers()
            try: self.wfile.write(content)
            except (BrokenPipeError,ConnectionResetError): pass

        def do_GET(self):
            if self.path == "/api/twinhouse-rom":
                result=ROOT/"artifacts/twinhouse-rom.json"
                if not result.exists(): self.json_response({"error":"POD + Kalman comparison not built"},404); return
                self.json_response(json.loads(result.read_text()))
            elif self.path in ("/twinhouse-rom-comparison.png","/twinhouse-rom.npz"):
                result=ROOT/"artifacts"/self.path[1:]
                if not result.exists(): self.send_error(404); return
                content=result.read_bytes()
                kind="image/png" if self.path.endswith('.png') else "application/octet-stream"
                self.send_response(200);self.send_header("Content-Type",kind);self.send_header("Content-Length",str(len(content)));self.end_headers();self.wfile.write(content)
            elif self.path == "/api/twinhouse3d":
                result=ROOT/"artifacts/twinhouse3d.json"
                if not result.exists(): self.json_response({"error":"Whole-house 3D comparison not built"},404); return
                self.json_response(json.loads(result.read_text()))
            elif self.path in ("/twinhouse3d-surface.json","/twinhouse3d-comparison.png"):
                result=ROOT/"artifacts"/self.path[1:]
                if not result.exists(): self.send_error(404); return
                content=result.read_bytes();kind="image/png" if self.path.endswith('.png') else "application/json"
                self.send_response(200);self.send_header("Content-Type",kind);self.send_header("Content-Length",str(len(content)));self.end_headers();self.wfile.write(content)
            elif self.path == "/api/twinhouse":
                result = ROOT/"artifacts/twinhouse.json"
                if not result.exists(): self.json_response({"error":"Multiroom comparison not built"},404); return
                self.json_response(json.loads(result.read_text()))
            elif self.path in ("/twinhouse-comparison.png","/twinhouse-floorplan.pdf"):
                if self.path.endswith('.png'):
                    result,kind=ROOT/"artifacts/twinhouse-comparison.png","image/png"
                else:
                    result,kind=ROOT/"data/twinhouse/raw/Plans_TwinHouses.pdf","application/pdf"
                if not result.exists(): self.send_error(404); return
                content=result.read_bytes()
                self.send_response(200);self.send_header("Content-Type",kind)
                self.send_header("Content-Length",str(len(content)));self.end_headers();self.wfile.write(content)
            elif self.path == "/api/minibat":
                result = ROOT/"artifacts/minibat-coarse.json"
                if not result.exists(): result = ROOT/"artifacts/minibat-coarse-diagnostic.json"
                if not result.exists(): self.json_response({"error":"3D result not built"},404); return
                self.json_response(json.loads(result.read_text()))
            elif self.path in ("/minibat-coarse.png","/minibat-coarse-diagnostic.png"):
                result = ROOT/"artifacts"/self.path[1:]
                if not result.exists(): self.send_error(404); return
                content = result.read_bytes()
                self.send_response(200); self.send_header("Content-Type","image/png")
                self.send_header("Content-Length",str(len(content))); self.end_headers(); self.wfile.write(content)
            elif self.path == "/api/metadata":
                baseline = json.loads((ROOT/"artifacts/annex20-q1-r1.json").read_text())
                refinement = ROOT/"artifacts/annex20-q1-r2.json"
                self.json_response({"baseline":baseline,"fine":json.loads(refinement.read_text()) if refinement.exists() else None,"rom":json.loads((ROOT/"artifacts/rom.json").read_text()),"default":DEFAULT})
            elif self.path == "/benchmark.png":
                image = ROOT/"artifacts/benchmark.png"
                if not image.exists(): self.send_error(404); return
                content = image.read_bytes()
                self.send_response(200); self.send_header("Content-Type","image/png")
                self.send_header("Content-Length",str(len(content))); self.end_headers(); self.wfile.write(content)
            elif self.path.split("?")[0] == "/api/apt-guide":
                from urllib.parse import parse_qs, urlsplit
                from . import apt_guide
                raw={k:v[-1] for k,v in parse_qs(urlsplit(self.path).query).items()}
                try:
                    q={k:(float(v) if k in ("area","year","price") else v) for k,v in raw.items()}
                    area=number(q,"area",20,300,84.0); year=int(number(q,"year",1960,2030,2005))
                    tenure=q.get("tenure","분양") if q.get("tenure") in ("분양","임대","기타") else "분양"
                    price=number(q,"price",0,1000,0.0) or None
                    self.json_response(apt_guide.live_guide(area=area,year_built=year,tenure=tenure,price_per_mj=price))
                except FileNotFoundError as e: self.json_response({"error":str(e)},404)
                except ValueError as e: self.json_response({"error":str(e)},400)
                except OSError as e: self.json_response({"error":f"forecast fetch failed: {e}"},502)
            else: super().do_GET()

        def do_POST(self):
            if self.path not in ("/api/simulate","/api/placement"): self.send_error(404); return
            try:
                length = int(self.headers.get("Content-Length","0"))
                if not 0 < length <= 16384: raise ValueError("Invalid request size")
                if self.headers.get_content_type() != "application/json": raise ValueError("Expected JSON")
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload,dict): raise ValueError("Expected an object")
                with lock:
                    if self.path == "/api/simulate":
                        config = configuration(payload)
                        sensors = payload.get("sensors",[3,4,5])
                        if not isinstance(sensors,list) or len(sensors)>9 or any(type(x) is not int or not 0<=x<9 for x in sensors) or len(set(sensors))!=len(sensors): raise ValueError("Invalid sensor positions")
                        result = lab.run(config,sorted(sensors))
                    else:
                        noise = number(payload,"noise",0,100,25)
                        factor = number(payload,"model_factor",.75,1.25,1)
                        target = number(payload,"target",5,300,25)
                        count = number(payload,"max_sensors",1,4,4)
                        if int(count)!=count: raise ValueError("max_sensors must be an integer")
                        key = (noise,factor,target,count)
                        if key not in search_cache:
                            if len(search_cache)>=8: search_cache.pop(next(iter(search_cache)))
                            search_cache[key] = lab.placement(noise,factor,target,int(count))
                        result = search_cache[key]
                self.json_response(result)
            except (ValueError,TypeError,json.JSONDecodeError) as error:
                self.json_response({"error":str(error)},400)

    server = ThreadingHTTPServer(("127.0.0.1",port),Handler)
    print(f"Airflow Lab: http://127.0.0.1:{port}",flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port",type=int,default=8765)
    serve(parser.parse_args().port)
