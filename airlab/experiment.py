"""Conservative passive-tracer transport and partially observed reduced model.

OpenFOAM supplies steady velocity/face-flux/turbulent-viscosity fields. Flow changes
select another solved operating point instantaneously (quasi-steady airflow).
CO2 evolves continuously; it is NOT a measured or independently validated scalar.
"""
from __future__ import annotations

import itertools
import json
from pathlib import Path

import numpy as np
from scipy import sparse
from scipy.linalg import expm
from scipy.sparse.linalg import factorized

from .cfd import ROOT, DEPTH

FLOWS = (0.5, 1.0, 1.5)
OUTDOOR = 420.0
INTERVAL = 30
DURATION = 3600
WARMUP = 120
DEFAULT = dict(flow_before=1.0,flow_after=0.5,flow_minute=30,
               source_x=6.5,source_y=1.6,source_minute=15,
               rate_before=18.0,rate_after=36.0,noise=25.0,model_factor=1.0)


def operators(data):
    """Return generators with exact exported face fluxes, zero excess at inlet."""
    owner, neighbour = data["owners"], data["neighbours"]
    centres, volumes = data["centres"], data["volumes"]
    n, ni = len(volumes), len(neighbour)
    adv_r, adv_c, adv_v, diff_r, diff_c, diff_v = [], [], [], [], [], []
    def entry(r,c,v,rows,cols,vals): rows.append(r); cols.append(c); vals.append(v)
    diffusivity = 1.53e-5/0.7 + np.maximum(data["nut"],0)/0.7
    for face, a in enumerate(owner):
        q = data["flux"][face]
        if face < ni:
            b = neighbour[face]
            upstream, downstream = (a,b) if q >= 0 else (b,a)
            for r,c,v in [(upstream,upstream,-abs(q)/volumes[upstream]),(downstream,upstream,abs(q)/volumes[downstream])]:
                entry(r,c,v,adv_r,adv_c,adv_v)
            conductance = (diffusivity[a]+diffusivity[b])/2 * data["areas"][face] / np.linalg.norm(centres[a]-centres[b])
            for r,c,v in [(a,a,-conductance/volumes[a]),(a,b,conductance/volumes[a]),(b,b,-conductance/volumes[b]),(b,a,conductance/volumes[b])]:
                entry(r,c,v,diff_r,diff_c,diff_v)
        elif data["patch_id"][face] in (0,1):
            if q > 0: entry(a,a,-q/volumes[a],adv_r,adv_c,adv_v)
            # Inflow carries outdoor CO2, hence zero excess concentration.
            if data["patch_id"][face] == 0:
                conductance = diffusivity[a]*data["areas"][face]/np.linalg.norm(centres[a]-data["face_centres"][face])
                entry(a,a,-conductance/volumes[a],diff_r,diff_c,diff_v)
    return (sparse.coo_matrix((adv_v,(adv_r,adv_c)),shape=(n,n)).tocsc(),
            sparse.coo_matrix((diff_v,(diff_r,diff_c)),shape=(n,n)).tocsc())


class Laboratory:
    def __init__(self):
        self.fields = {q:dict(np.load(ROOT/"artifacts"/f"annex20-q{q:g}-r1.npz")) for q in FLOWS}
        base = self.fields[1.0]
        self.centres = base["centres"]
        self.volumes = base["volumes"] * 3.0 / DEPTH
        self.weights = self.volumes / self.volumes.sum()
        for data in self.fields.values():
            if not np.allclose(data["centres"],self.centres): raise ValueError("Operating-point meshes differ")
        self.generators = {q:operators(data) for q,data in self.fields.items()}
        self.solvers = {}
        self.candidate_cells = np.array([np.argmin(np.sum((self.centres[:,:2]-[x,y])**2,axis=1)) for y in (0.6,1.5,2.4) for x in (1.5,4.5,7.5)])
        self.source_modes = np.column_stack([self.source(x,y) for y in (1.2,2.1) for x in (1.5,4.5,7.5)])
        self.truth_cache = {}
        self.rom_cache = {}
        self.modes = None

    def source(self,x,y):
        distance2 = np.sum((self.centres[:,:2]-[x,y])**2,axis=1)
        kernel = np.exp(-distance2/(2*0.22**2)) * (distance2 < 0.65**2)
        # 1 L/h CO2 = 1000 / 3600 ppm*m3/s, distributed over the real 3m span.
        return kernel / (kernel @ self.volumes) * 1000/3600

    @staticmethod
    def flow(config,time):
        return config["flow_before"] if time < config["flow_minute"]*60 else config["flow_after"]

    def simulate(self, config, *, dt=2, duration=DURATION, initial=200, before_position=(2.0,1.5)):
        after = self.source(config["source_x"],config["source_y"])*config["rate_after"]
        before = self.source(*before_position)*config["rate_before"]
        c = np.full(len(self.centres),float(initial))
        snapshots = [c.copy()]
        for time in range(0,duration,dt):
            flow = self.flow(config,time)
            key = (flow,dt)
            if key not in self.solvers:
                adv,diff = self.generators[flow]
                self.solvers[key] = factorized(sparse.eye(len(c),format="csc")-dt*(adv+diff))
            source = before if time < config["source_minute"]*60 else after
            c = self.solvers[key](c+dt*source)
            if (time+dt) % INTERVAL == 0: snapshots.append(c.copy())
        return np.array(snapshots)

    def train(self):
        """Fixed training set; neither placement-design nor held-out UI cases enter."""
        snapshots = [np.ones((1,len(self.centres)))*200]
        for i,(x,y) in enumerate(itertools.product((1.5,4.5,7.5),(1.2,2.1))):
            config = {**DEFAULT,"flow_before":FLOWS[i%3],"flow_after":FLOWS[(i+1)%3],"flow_minute":15,"source_minute":0,"source_x":x,"source_y":y,"rate_after":18+18*(i%2)}
            snapshots.append(self.simulate(config,duration=1800,initial=0))
        X = np.concatenate(snapshots).T*np.sqrt(self.weights[:,None])
        covariance = X.T@X
        eigenvalues,eigenvectors = np.linalg.eigh(covariance)
        keep = np.argsort(eigenvalues)[::-1][:10]
        self.modes = (X@eigenvectors[:,keep]/np.sqrt(eigenvalues[keep])) / np.sqrt(self.weights[:,None])
        retained = float(eigenvalues[keep].sum()/eigenvalues.clip(0).sum())
        return {"training_scenarios":6,"rank":10,"retained_training_energy":retained,"source_basis":6,"uses_design_or_test":False}

    def reduced(self,factor):
        if factor not in self.rom_cache:
            weighted = self.modes.T*self.weights
            ns, rank = self.source_modes.shape[1], self.modes.shape[1]
            transitions = {}
            for flow,(adv,diff) in self.generators.items():
                generator = np.zeros((rank+ns,rank+ns))
                generator[:rank,:rank] = weighted @ ((factor*adv+diff)@self.modes)
                generator[:rank,rank:] = weighted@self.source_modes
                transitions[flow] = expm(INTERVAL*generator)
            self.rom_cache[factor] = transitions
        return self.rom_cache[factor]

    def prepared(self,config,seed=100):
        key = json.dumps([config,seed],sort_keys=True)
        if key not in self.truth_cache:
            truth = self.simulate(config)
            noise = np.random.default_rng(seed).normal(0,config["noise"],(len(truth),len(self.candidate_cells)))
            item = dict(config=config,truth=truth,
                        observations=truth[:,self.candidate_cells]+noise,
                        projection=(truth*self.weights)@self.modes,
                        energy=(truth**2)@self.weights)
            if len(self.truth_cache) >= 12: self.truth_cache.pop(next(iter(self.truth_cache)))
            self.truth_cache[key] = item
        return self.truth_cache[key]

    def estimate(self,case,sensors,full=False):
        """Only selected noisy observations enter the filter. Truth is scoring-only."""
        config = case["config"]
        transitions = self.reduced(config["model_factor"])
        rank = self.modes.shape[1]
        size = rank+self.source_modes.shape[1]
        state = np.zeros(size)
        covariance = np.diag([200.0**2]*rank+[25.0**2]*(size-rank))
        process = np.diag([3.0**2]*rank+[1.0**2]*(size-rank))
        measurement_variance = max(config["noise"]**2,0.01)
        H = np.zeros((len(sensors),size))
        H[:,:rank] = self.modes[self.candidate_cells[list(sensors)]]
        coefficients = []
        for frame in range(len(case["observations"])):
            if frame:
                F = transitions[self.flow(config,(frame-1)*INTERVAL)]
                state = F@state
                covariance = F@covariance@F.T+process
            for sensor,row in zip(sensors,H):
                cross = covariance@row
                variance = row@cross+measurement_variance
                state += cross/variance*(case["observations"][frame,sensor]-row@state)
                covariance -= np.outer(cross,cross)/variance
            covariance = (covariance+covariance.T)/2
            coefficients.append(state[:rank].copy())
        coefficients = np.array(coefficients)
        # Orthogonal POD permits exact weighted full-field RMSE without rebuilding
        # every cell during the combinatorial placement search.
        squared = case["energy"]-2*np.sum(coefficients*case["projection"],axis=1)+np.sum(coefficients**2,axis=1)
        errors = np.sqrt(np.maximum(squared,0))
        metrics = {"p95_rmse_ppm":float(np.percentile(errors[WARMUP//INTERVAL:],95)),
                   "mean_rmse_ppm":float(np.mean(errors[WARMUP//INTERVAL:])),
                   "max_rmse_ppm":float(np.max(errors[WARMUP//INTERVAL:]))}
        result = {"metrics":metrics,"errors":errors}
        if full: result["estimate"] = coefficients@self.modes.T
        return result

    def placement(self,noise,factor,target,max_sensors=4):
        """Exhaustive minimum ONLY over nine candidates and three design cases."""
        definitions = [
            dict(source_x=1.5,source_y=1.2,rate_after=36,flow_before=.5,flow_after=1.5,flow_minute=25),
            dict(source_x=7.5,source_y=2.1,rate_after=18,flow_before=1.5,flow_after=.5,flow_minute=20),
            dict(source_x=4.5,source_y=1.2,rate_after=54,flow_before=1.,flow_after=.5,flow_minute=35),
        ]
        cases = [self.prepared({**DEFAULT,**d,"noise":noise,"model_factor":factor},200+i) for i,d in enumerate(definitions)]
        frontier, examined, winner = [], 0, None
        for count in range(max_sensors+1):
            best = None
            for sensors in itertools.combinations(range(9),count):
                scores = [self.estimate(case,sensors)["metrics"]["p95_rmse_ppm"] for case in cases]
                record = {"sensors":list(sensors),"score_ppm":max(scores),"case_scores":scores}
                examined += 1
                if best is None or record["score_ppm"] < best["score_ppm"]: best = record
            frontier.append({"count":count,**best})
            if winner is None or best["score_ppm"] < winner["score_ppm"]: winner = best
            if best["score_ppm"] <= target:
                return {"found":True,**best,"frontier":frontier,"examined":examined,"target_ppm":target,"design_cases":3}
        return {"found":False,**winner,"frontier":frontier,"examined":examined,"target_ppm":target,"design_cases":3}

    def run(self,config,sensors):
        case = self.prepared(config)
        estimate = self.estimate(case,sensors,full=True)
        coords = self.centres
        # Quantized only for display; all scores use the unrounded solver fields.
        return {"config":config,"sensors":sensors,"times":list(range(0,DURATION+1,INTERVAL)),
                "truth":np.rint(case["truth"]+OUTDOOR).astype(int).tolist(),
                "estimate":np.rint(estimate["estimate"]+OUTDOOR).astype(int).tolist(),
                "observations":np.rint(case["observations"]+OUTDOOR).astype(int).tolist(),
                "errors":estimate["errors"].round(2).tolist(),"metrics":estimate["metrics"],
                "candidate_cells":self.candidate_cells.tolist(),
                "positions":coords[self.candidate_cells,:2].tolist(),
                "centres":coords[:,:2].round(5).tolist(),"weights":self.weights.tolist(),
                "velocity":{str(q):data["velocity"][:,:2].round(5).tolist() for q,data in self.fields.items()},
                "outside_ppm":OUTDOOR,"warmup_s":WARMUP,
                "model":"OpenFOAM steady RANS + transient passive scalar + POD/Kalman; no thermal coupling"}


def prepare():
    lab = Laboratory()
    metadata = lab.train()
    np.savez_compressed(ROOT/"artifacts/rom.npz",modes=lab.modes)
    (ROOT/"artifacts/rom.json").write_text(json.dumps(metadata,indent=2))
    print(json.dumps(metadata,indent=2),flush=True)
    result = lab.placement(25,1,25,4)
    heldout = lab.estimate(lab.prepared(DEFAULT),result["sensors"])["metrics"]
    result["heldout"] = heldout
    result["heldout_pass"] = heldout["p95_rmse_ppm"] <= result["target_ppm"]
    (ROOT/"artifacts/placement.json").write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2))


if __name__ == "__main__": prepare()
