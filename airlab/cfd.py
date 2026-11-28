"""Reproducible OpenFOAM RANS cases and measured Annex 20 comparison."""
from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

import numpy as np
from scipy.interpolate import RegularGridInterpolator

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "opencfd/openfoam-default:2412@sha256:1ba02114b1c025c370f2e269a07677c16c9bea8d990fcd75ac8378aff9d41b50"
DEPTH = 0.1  # empty front/back: two-dimensional approximation, not a 3-D room.


def header(name, kind="dictionary"):
    return f"FoamFile\n{{ version 2.0; format ascii; class {kind}; object {name}; }}\n"


def build_case(path: Path, speed=1.0, refinement=1):
    spec = json.loads((ROOT / "data/annex20/measurements.json").read_text())
    inlet = spec["inlet"]
    u0 = inlet["U0_m_s"] * speed
    k0 = 1.5 * (inlet["turbulence_intensity"] * u0) ** 2
    eps = k0**1.5 / inlet["length_scale_m"]
    for directory in ("system", "constant", "0"):
        (path / directory).mkdir(parents=True, exist_ok=True)
    def put(name, text, kind="dictionary"):
        (path / name).write_text(header(Path(name).name, kind) + text)
    ys = [0, 0.168, 2.52, 3.0]
    vertices = [(x, y, z) for z in [0, DEPTH] for y in ys for x in [0, 9]]
    def v(i, j, k): return i + 2*j + 8*k
    def face(indices): return "(" + " ".join(map(str, indices)) + ")"
    blocks, inlet_faces, outlet_faces, walls, empty = [], [], [], [], []
    for j, ny in enumerate([6, 36, 8]):
        ids = [v(0,j,0),v(1,j,0),v(1,j+1,0),v(0,j+1,0),v(0,j,1),v(1,j,1),v(1,j+1,1),v(0,j+1,1)]
        blocks.append(f"hex {face(ids)} ({90*refinement} {ny*refinement} 1) simpleGrading (1 1 1)")
        left = face([v(0,j,0),v(0,j,1),v(0,j+1,1),v(0,j+1,0)])
        right = face([v(1,j,0),v(1,j+1,0),v(1,j+1,1),v(1,j,1)])
        (inlet_faces if j == 0 else walls).append(left)
        (outlet_faces if j == 2 else walls).append(right)
        empty.extend([face([v(0,j,0),v(0,j+1,0),v(1,j+1,0),v(1,j,0)]), face([v(0,j,1),v(1,j,1),v(1,j+1,1),v(0,j+1,1)])])
    walls.extend([face([v(0,0,0),v(1,0,0),v(1,0,1),v(0,0,1)]), face([v(0,3,0),v(0,3,1),v(1,3,1),v(1,3,0)])])
    patches = [("inlet","patch",inlet_faces),("outlet","patch",outlet_faces),("walls","wall",walls),("frontBack","empty",empty)]
    put("system/blockMeshDict", "scale 1;\nvertices (\n" + "\n".join(face(p) for p in vertices) + ");\nblocks (\n" + "\n".join(blocks) + ");\nedges ();\nboundary (\n" + "\n".join(f"{name} {{ type {kind}; faces ({' '.join(faces)}); }}" for name,kind,faces in patches) + "\n);\nmergePatchPairs ();\n")
    put("constant/transportProperties", f"transportModel Newtonian;\nnu [0 2 -1 0 0 0 0] {inlet['kinematic_viscosity_m2_s']};\n")
    put("constant/turbulenceProperties", "simulationType RAS;\nRAS { RASModel kEpsilon; turbulence on; printCoeffs on; }\n")
    def field(name, dimensions, value, inlet_bc, outlet_bc, wall_bc, vector=False):
        put("0/"+name, f"dimensions {dimensions};\ninternalField uniform {value};\nboundaryField\n{{\ninlet {{ {inlet_bc} }}\noutlet {{ {outlet_bc} }}\nwalls {{ {wall_bc} }}\nfrontBack {{ type empty; }}\n}}\n", "volVectorField" if vector else "volScalarField")
    field("U", "[0 1 -1 0 0 0 0]", "(0 0 0)", f"type fixedValue; value uniform ({u0} 0 0);", "type zeroGradient;", "type noSlip;", True)
    field("p", "[0 2 -2 0 0 0 0]", "0", "type zeroGradient;", "type fixedValue; value uniform 0;", "type zeroGradient;")
    field("k", "[0 2 -2 0 0 0 0]", k0, f"type fixedValue; value uniform {k0};", "type zeroGradient;", f"type kqRWallFunction; value uniform {k0};")
    field("epsilon", "[0 2 -3 0 0 0 0]", eps, f"type fixedValue; value uniform {eps};", "type zeroGradient;", f"type epsilonWallFunction; value uniform {eps};")
    field("nut", "[0 2 -1 0 0 0 0]", "0", "type calculated; value uniform 0;", "type calculated; value uniform 0;", "type nutkWallFunction; value uniform 0;")
    put("system/controlDict", "application simpleFoam; startFrom startTime; startTime 0; stopAt endTime; endTime 15000; deltaT 1; writeControl timeStep; writeInterval 15000; purgeWrite 1; writeFormat ascii; writePrecision 12; runTimeModifiable false;\n")
    put("system/fvSchemes", """ddtSchemes { default steadyState; }
gradSchemes { default Gauss linear; }
divSchemes { default none; div(phi,U) bounded Gauss linearUpwind grad(U); div(phi,k) bounded Gauss upwind; div(phi,epsilon) bounded Gauss upwind; div((nuEff*dev2(T(grad(U))))) Gauss linear; }
laplacianSchemes { default Gauss linear corrected; }
interpolationSchemes { default linear; }
snGradSchemes { default corrected; }
wallDist { method meshWave; }
fluxRequired { default no; p; }
""")
    put("system/fvSolution", """solvers
{
 p { solver GAMG; tolerance 1e-8; relTol 0.01; smoother GaussSeidel; }
 "(U|k|epsilon)" { solver smoothSolver; smoother symGaussSeidel; tolerance 1e-8; relTol 0.1; }
}
SIMPLE { nNonOrthogonalCorrectors 0; consistent yes; residualControl { p 1e-5; U 1e-6; k 1e-6; epsilon 1e-6; } }
relaxationFactors { fields { p 0.3; } equations { U 0.7; k 0.7; epsilon 0.7; } }
""")
    (path / "case.json").write_text(json.dumps({"image":IMAGE,"speed_factor":speed,"refinement":refinement,"u0":u0,"k0":k0,"epsilon0":eps,"depth":DEPTH}, indent=2))


def run_case(path: Path):
    command = ["docker","run","--rm","--cpus","2","--memory","2g","--network","none","--mount",f"type=bind,src={path.resolve()},dst=/case","-w","/case",IMAGE,"bash","-lc","cd /case && blockMesh > log.blockMesh 2>&1 && checkMesh > log.checkMesh 2>&1 && simpleFoam > log.simpleFoam 2>&1"]
    subprocess.run(command, check=True)


def clean(text):
    return re.sub(r"//[^\n]*|/\*.*?\*/", "", text, flags=re.S)


def body(path):
    text = clean(path.read_text())
    return text[text.index("}")+1:]


def list_data(text, vector=False):
    start = re.search(r"\b(\d+)\s*\(", text)
    if not start: raise ValueError("Missing OpenFOAM list")
    count = int(start.group(1))
    tail = text[start.end():]
    if vector:
        rows = re.findall(r"\(([^()]*)\)", tail)[:count]
        result = np.array([list(map(float,row.split())) for row in rows])
    else:
        result = np.fromstring(tail.split(")",1)[0], sep=" ")
    if len(result) != count: raise ValueError(f"Expected {count} values, got {len(result)}")
    return result


def values(text, count, vector=False):
    nonuniform = re.search(r"\bnonuniform\s+List<\w+>", text)
    if nonuniform: return list_data(text[nonuniform.end():], vector)
    uniform = re.search(r"\buniform\s+(\([^)]*\)|[^;]+);", text)
    if not uniform: raise ValueError("Missing field values")
    val = np.fromstring(uniform.group(1).strip("()"), sep=" ")
    return np.tile(val, (count,1)) if vector else np.full(count, val[0])


def solved_time(path: Path):
    log = (path/"log.simpleFoam").read_text()
    if "SIMPLE solution converged" not in log:
        raise ValueError(f"CFD did not converge; inspect {path/'log.simpleFoam'}")
    times = re.findall(r"^Time = (\S+)\s*$", log, flags=re.M)
    if not times or not (path/times[-1]).is_dir():
        raise ValueError("Converged solver output is missing")
    # A rebuild can converge earlier than a previous run. The current log,
    # not the largest directory name, identifies this run's solution.
    return path/times[-1]


def export_case(path: Path, destination: Path):
    latest = solved_time(path)
    mesh = path / "constant/polyMesh"
    points = list_data(body(mesh/"points"), True)
    faces = [np.array(list(map(int,row.split()))) for row in re.findall(r"\d+\(([^()]*)\)", body(mesh/"faces"))]
    owners = list_data(body(mesh/"owner")).astype(int)
    neighbours = list_data(body(mesh/"neighbour")).astype(int)
    n = int(owners.max()+1)
    vertices = [set() for _ in range(n)]
    for i, face in enumerate(faces):
        vertices[owners[i]].update(face)
        if i < len(neighbours): vertices[neighbours[i]].update(face)
    corners = [points[sorted(v)] for v in vertices]
    centres = np.array([p.mean(axis=0) for p in corners])
    volumes = np.array([np.prod(np.ptp(p,axis=0)) for p in corners])
    face_centres = np.array([points[f].mean(axis=0) for f in faces])
    areas = np.array([np.linalg.norm(np.cross(points[f[1]]-points[f[0]],points[f[-1]]-points[f[0]])) for f in faces])
    velocity = values(clean((latest/"U").read_text()).split("internalField",1)[1], n, True)
    nut = values(clean((latest/"nut").read_text()).split("internalField",1)[1], n)
    phi_text = clean((latest/"phi").read_text())
    flux = np.zeros(len(faces))
    flux[:len(neighbours)] = values(phi_text.split("internalField",1)[1],len(neighbours))
    patch_id = np.full(len(faces),-1)
    patches = {}
    for name, data in re.findall(r"(\w+)\s*\{([^{}]*)\}",body(mesh/"boundary")):
        count = int(re.search(r"nFaces\s+(\d+)",data).group(1))
        start = int(re.search(r"startFace\s+(\d+)",data).group(1))
        patches[name] = (start,count)
        patch_id[start:start+count] = {"inlet":0,"outlet":1,"walls":2,"frontBack":3}[name]
        match = re.search(r"\b"+name+r"\s*\{([^{}]*)\}", phi_text)
        if match and "value" in match.group(1): flux[start:start+count] = values(match.group(1),count)
    destination.parent.mkdir(parents=True,exist_ok=True)
    np.savez_compressed(destination, centres=centres,volumes=volumes,face_centres=face_centres,areas=areas,owners=owners,neighbours=neighbours,flux=flux,patch_id=patch_id,velocity=velocity,nut=nut)
    inflow = sum(flux[patch_id==0])
    outflow = sum(flux[patch_id==1])
    report = {"cells":n,"last_iteration":float(latest.name),"simple_converged":True,"inlet_flux_m3_s":float(inflow),"outlet_flux_m3_s":float(outflow),"relative_flux_imbalance":float(abs(inflow+outflow)/abs(inflow)),"image":IMAGE}
    return report


def validate(data_path: Path):
    data = np.load(data_path)
    coords = data["centres"]
    xs, ys = np.unique(coords[:,0]), np.unique(coords[:,1])
    grid = np.empty((len(ys),len(xs)))
    grid[np.searchsorted(ys,coords[:,1]),np.searchsorted(xs,coords[:,0])] = data["velocity"][:,0]
    # One measured point is between the inlet and the first cell centre.
    # Include the prescribed inlet/no-slip and zero-gradient outlet values;
    # do not silently omit that point or extrapolate a cell-centre gradient.
    extended = np.zeros((len(ys)+2,len(xs)+2))
    extended[1:-1,1:-1] = grid
    extended[1:-1,0] = np.where(ys < .168,.455,0)
    extended[1:-1,-1] = np.where(ys >= 2.52,grid[:,-1],0)
    interpolate = RegularGridInterpolator((np.r_[0,ys,3],np.r_[0,xs,9]),extended,bounds_error=False,fill_value=np.nan)
    measurements = json.loads((ROOT/"data/annex20/measurements.json").read_text())
    result, all_errors = [], []
    for profile in measurements["profiles"]:
        samples = profile["samples"]
        observed = np.array([s["u_mean_m_s"] for s in samples])
        predicted = interpolate([(s["y_m"],s["x_m"]) for s in samples])
        valid = np.isfinite(predicted)
        errors = predicted[valid]-observed[valid]
        all_errors.extend(errors)
        result.append({"id":profile["id"],"label":profile["label"],"n":int(valid.sum()),"rmse_m_s":float(np.sqrt(np.mean(errors**2))),"samples":[{"x":s["x_m"],"y":s["y_m"],"observed":float(o),"predicted":float(p) if np.isfinite(p) else None} for s,o,p in zip(samples,observed,predicted)]})
    rmse = float(np.sqrt(np.mean(np.square(all_errors))))
    return {"scope":"2D steady isothermal signed streamwise velocity; NOT CO2 validation", "interpolation":"cell centres plus prescribed inlet/wall and zero-gradient outlet values", "n":len(all_errors),"rmse_m_s":rmse,"nrmse_u0":rmse/0.455,"profiles":result}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--speed",type=float,default=1)
    parser.add_argument("--refinement",type=int,default=1,choices=[1,2])
    parser.add_argument("--export-only",action="store_true")
    args = parser.parse_args()
    name = f"annex20-q{args.speed:g}-r{args.refinement}"
    path = ROOT/"runs"/name
    if not args.export_only:
        build_case(path,args.speed,args.refinement)
        print(f"Solving {name} with {IMAGE}",flush=True)
        run_case(path)
    destination = ROOT/"artifacts"/(name+".npz")
    report = export_case(path,destination)
    if args.speed == 1: report["measurement_comparison"] = validate(destination)
    (destination.with_suffix(".json")).write_text(json.dumps(report,indent=2))
    print(json.dumps({k:v for k,v in report.items() if k != "measurement_comparison"},indent=2))
    if "measurement_comparison" in report: print("NRMSE / U0:",report["measurement_comparison"]["nrmse_u0"])


if __name__ == "__main__": main()
