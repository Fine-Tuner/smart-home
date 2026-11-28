"""Room-level two-node RC grey-box for indoor air temperature, learned offline.

Ten rooms, each with air and thermal-mass temperatures. Known inputs: weather,
measured convector power, supply air, door/trapdoor states. Interroom airflow
is reused from the CO2 grey-box (v1). Rules: docs/twinhouse-thermal-protocol.md.
Train: free PRBS phase. Test: free-float phase. Not CFD.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path

import numpy as np
from scipy.linalg import expm
from scipy.optimize import least_squares

from .cfd import ROOT
from .twinhouse3d import ROOMS, W
from .twinhouse_rom import update
from scripts.prepare_twinhouse_data import CET, RAW, read_sheet, timestamp

ROOM_NAMES = ['living', 'dining', 'kitchen', 'bed', 'bath', 'corridor', 'doorway', 'child1', 'child2', 'stairs']
LABELS = ['거실', '식당', '주방', '침실', '욕실', '복도', '현관', '상층 방 1', '상층 방 2', '계단']
GROUND = list(range(7))
GEOMETRY_ID = dict(living='living', dining='dining', kitchen='kitchen', bed='sleeping', bath='bath',
                   corridor='hall', doorway='doorway')
UPPER_RECTS = dict(child1=[(0, 0, 5.235, 4.71), (0, 4.71, 2.115, W)], stairs=[(2.325, 4.92, 5.235, W)],
                   child2=[(5.445, 0, W, W)])
FLOOR_AREA = np.array([33.65, 11.19, 7.44, 11.19, 6.92, 5.46, 5.84, 34.60, 36.50, 12.90])  # spec plan
SOLAR = dict(living='Radiation_South', dining='Radiation_South', kitchen='Radiation_West', bed='Radiation_North',
             bath='Radiation_East', child1='Radiation_West', child2='Radiation_East')
SOLAR_ROOMS = [ROOM_NAMES.index(r) for r in SOLAR]
U_FLOOR = .29  # spec Table 3, ground floor to unheated cellar
RHO_C = 1.204*1005/3600  # Wh/(m3 K), standard air
DT_H = 1/6
ATTIC_M3 = 151.72
TRAIN = (datetime(2019, 4, 25, 10, 30), datetime(2019, 5, 26, 22, 20))
TEST = (datetime(2019, 5, 26, 22, 20), datetime(2019, 6, 18, 7, 0))
BURN_IN_STEPS = 288
KALMAN = dict(sensor_std_K=.1, process_air_std_K=.05, process_mass_std_K=.02, initial_air_std_K=.2, initial_mass_std_K=1.)
FLOW_KEYS = ['living_SUA_VFR', 'bath_EHA_VFR', 'dining_EHA_VFR', 'child1_SUA_VFR', 'child2_SUA_VFR',
             'child1_EHA_VFR', 'child2_EHA_VFR']
INPUTS = ['AmbientAirTemperature', 'o5_cellar_285_AT', 'o5_Vent_living_SUA_AT', 'o5_Vent_child1_SUA_AT',
          'o5_Vent_child2_SUA_AT'] + [f'power_{r}' for r in ROOM_NAMES] + \
         ['Radiation_South', 'Radiation_East', 'Radiation_West', 'Radiation_North']
BOUNDARY = ([f'o5_aroom_{r}_110_AT' for r in ROOM_NAMES] + [f'o5_aroom_{r}_heat_elP' for r in ROOM_NAMES] +
            [f'o5_aroom_{r}_IHS_elP' for r in ['living', 'kitchen', 'bed', 'bath', 'corridor', 'child1', 'child2']] +
            ['o5_cellar_285_AT', 'o5_Vent_living_SUA_AT', 'o5_Vent_child1_SUA_AT', 'o5_Vent_child2_SUA_AT',
             'o5_aroom_kitchen_door_pos', 'o5_aroom_child1_win_pos', 'o5_attic_door_pos'] +
            ['o5_Vent_'+k for k in FLOW_KEYS])
WEATHER = ['AmbientAirTemperature', 'Radiation_South', 'Radiation_East', 'Radiation_West', 'Radiation_North', 'WindSpeed']
CACHE = ROOT/'artifacts/twinhouse-thermal-data.npz'


# ---------------------------------------------------------------- data
def load(cache=CACHE):
    """Published rows, unique common timestamps only, no interpolation."""
    files = ['Twin_house_O5_exp2_full1_10min.xlsx', 'Twin_house_weather_exp2_10min_compensated.xlsm']
    hashes = [hashlib.sha256((RAW/f).read_bytes()).hexdigest() for f in files]
    if cache.exists():
        with np.load(cache) as z:
            if [str(h) for h in z['source_sha256']] == hashes and [str(c) for c in z['columns']] == BOUNDARY+WEATHER:
                return {k: z[k] for k in z.files if k not in ('source_sha256', 'columns')} | {'columns': list(z['columns'])}
    bt, bv, _ = read_sheet(RAW/files[0], 1, BOUNDARY)
    wt, wv, _ = read_sheet(RAW/files[1], 1, WEATHER)
    def unique(t):
        counts = Counter(t.tolist())
        return {int(x): i for i, x in enumerate(t) if counts[int(x)] == 1}
    bi, wi = unique(bt), unique(wt)
    times = np.array(sorted(set(bi) & set(wi)), dtype=np.int64)
    values = np.column_stack([bv[[bi[t] for t in times]], wv[[wi[t] for t in times]]])
    columns = BOUNDARY+WEATHER
    np.savez_compressed(cache, time=times, values=values, columns=np.array(columns), source_sha256=np.array(hashes),
                        boundary_row=np.array([bi[t]+2 for t in times]), weather_row=np.array([wi[t]+2 for t in times]))
    return dict(time=times, values=values, columns=columns,
                boundary_row=np.array([bi[t]+2 for t in times]), weather_row=np.array([wi[t]+2 for t in times]))


def segment(data, start, end, allow_window=False):
    """Columns needed by the model for [start, end). Rejects gaps and missing values."""
    t = data['time']; m = (t >= timestamp(start)) & (t < timestamp(end))
    if not np.all(np.diff(t[m]) == 600): raise ValueError('Time gap inside segment')
    col = lambda name: data['values'][m, data['columns'].index(name)]
    power = lambda r: col(f'o5_aroom_{r}_heat_elP')+(col(f'o5_aroom_{r}_IHS_elP') if f'o5_aroom_{r}_IHS_elP' in data['columns'] else 0)
    s = dict(time=t[m], temperature=np.column_stack([col(f'o5_aroom_{r}_110_AT') for r in ROOM_NAMES]),
             inputs=np.column_stack([col(k) for k in INPUTS[:5]]+[power(r) for r in ROOM_NAMES]+[col(k) for k in INPUTS[-4:]]),
             flows=np.column_stack([col('o5_Vent_'+k) for k in FLOW_KEYS]),
             kitchen_door=col('o5_aroom_kitchen_door_pos'), attic=col('o5_attic_door_pos'),
             window=col('o5_aroom_child1_win_pos'), wind=col('WindSpeed'), boundary_row=data['boundary_row'][m])
    for k in ['temperature', 'inputs', 'flows', 'kitchen_door', 'attic', 'window', 'wind']:
        if not np.all(np.isfinite(s[k])): raise ValueError(f'Missing values in {k}')
    if not allow_window and np.any(s['window'] != 0):
        raise ValueError('Child1 window opens: outside this model (no window coefficient)')
    return s


def boundary(s):
    """Information boundary: everything except indoor air temperatures."""
    return {k: v for k, v in s.items() if k != 'temperature'}


def window(s, a, b):
    return {k: v[a:b] for k, v in s.items()}


# ---------------------------------------------------------------- geometry
def rects(name):
    if name in GEOMETRY_ID:
        b = next(r['bounds'] for r in ROOMS if r['id'] == GEOMETRY_ID[name])
        return [(b[0], b[1], b[3], b[4])]
    return UPPER_RECTS[name]


def area(r): return (r[2]-r[0])*(r[3]-r[1])


def volumes():
    knee = 2.91-W/2*np.tan(np.pi/6); n = 20000
    y = (np.arange(n)+.5)*W/n; h = knee+(2.91-knee)*(1-abs(y-W/2)/(W/2))
    upper = {}
    for name, rs in UPPER_RECTS.items():
        upper[name] = sum(np.sum(np.where((y >= r[1]) & (y < r[3]), r[2]-r[0], 0)*h)*W/n for r in rs)
    total = sum(upper.values())
    return np.array([sum(area(r) for r in rects(n))*2.6 if n in GEOMETRY_ID else ATTIC_M3*upper[n]/total
                     for n in ROOM_NAMES])


def shared_wall_areas(max_gap=.35):
    """Same-floor adjacency: overlap length x room height (ground 2.6 m, upper mean height)."""
    v = volumes(); height = np.array([2.6 if i in GROUND else v[i]/sum(area(r) for r in rects(n))
                                      for i, n in enumerate(ROOM_NAMES)])
    A = np.zeros((10, 10))
    for i, a in enumerate(ROOM_NAMES):
        for j, b in enumerate(ROOM_NAMES):
            if j <= i or (i in GROUND) != (j in GROUND): continue
            for p in rects(a):
                for q in rects(b):
                    gx = max(p[0], q[0])-min(p[2], q[2]); gy = max(p[1], q[1])-min(p[3], q[3])
                    oy = min(p[3], q[3])-max(p[1], q[1]); ox = min(p[2], q[2])-max(p[0], q[0])
                    if 0 <= gx <= max_gap and oy > 0: A[i, j] += oy*min(height[i], height[j])
                    if 0 <= gy <= max_gap and ox > 0: A[i, j] += ox*min(height[i], height[j])
    return A+A.T


def ceiling_areas():
    A = np.zeros((10, 10))
    for i in GROUND:
        for j in range(7, 10):
            for p in rects(ROOM_NAMES[i]):
                for q in rects(ROOM_NAMES[j]):
                    ox = min(p[2], q[2])-max(p[0], q[0]); oy = min(p[3], q[3])-max(p[1], q[1])
                    if ox > 0 and oy > 0: A[i, j] += ox*oy
    return A+A.T


# ---------------------------------------------------------------- parameters
def names(coupled=True):
    base = ([f'UA_{r}' for r in ROOM_NAMES]+[f'Cm_{r}' for r in ROOM_NAMES]+[f'Hm_{r}' for r in ROOM_NAMES] +
            [f'solar_{r}' for r in SOLAR]+['kappa_air', 'f_conv'])
    return base+(['U_wall', 'U_ceil'] if coupled else [])


BOUNDS = dict(UA=(.1, 200.), Cm=(10., 1e5), Hm=(1., 5000.), solar=(.001, 20.), kappa_air=(1., 50.),
              f_conv=(.05, .99), U_wall=(.01, 10.), U_ceil=(.01, 10.))


def bound(name): return BOUNDS[name.split('_')[0]] if name.split('_')[0] in ('UA', 'Cm', 'Hm', 'solar') else BOUNDS[name]


def start(coupled=True):
    p = {}
    for i, r in enumerate(ROOM_NAMES):
        p[f'UA_{r}'] = 10.; p[f'Cm_{r}'] = 150*FLOOR_AREA[i]; p[f'Hm_{r}'] = 15*FLOOR_AREA[i]
    p |= {f'solar_{r}': .5 for r in SOLAR} | dict(kappa_air=3., f_conv=.7)
    if coupled: p |= dict(U_wall=1., U_ceil=.51)
    return p


def pack(p, keys): return np.array([p[k] if k == 'f_conv' else np.log(p[k]) for k in keys])


def unpack(z, keys): return {k: float(v if k == 'f_conv' else np.exp(v)) for k, v in zip(keys, z)}


def airflow_coefficients(path=ROOT/'artifacts/twinhouse-greybox.json'):
    report = json.loads(path.read_text())
    if report.get('variant') != 'v1': raise ValueError('Use the primary CO2 grey-box (v1) airflow coefficients')
    return report['parameters_standard_m3_h']


# ---------------------------------------------------------------- model
class Thermal:
    def __init__(self, p, airflow, coupled=True):
        self.p = p; self.airflow = airflow; self.coupled = coupled
        self.Ca = p['kappa_air']*RHO_C*volumes()
        self.Cm = np.array([p[f'Cm_{r}'] for r in ROOM_NAMES])
        self.conduction = (p['U_wall']*shared_wall_areas()+p['U_ceil']*ceiling_areas()) if coupled else np.zeros((10, 10))
        self.cache = {}

    def continuous(self, flows, kitchen_door, attic):
        p, k = self.p, self.airflow; n = 20; A = np.zeros((n, n)); B = np.zeros((n, len(INPUTS)))
        C = np.concatenate([self.Ca, self.Cm])
        uin = {name: i for i, name in enumerate(INPUTS)}

        def link(i, j, g):  # symmetric conductance between nodes
            A[i, i] -= g/C[i]; A[i, j] += g/C[i]; A[j, j] -= g/C[j]; A[j, i] += g/C[j]

        def inflow_room(src, dst, q):
            A[dst, dst] -= RHO_C*q/C[dst]; A[dst, src] += RHO_C*q/C[dst]

        def inflow_input(name, dst, g):
            A[dst, dst] -= g/C[dst]; B[dst, uin[name]] += g/C[dst]
        for i, r in enumerate(ROOM_NAMES):
            link(i, 10+i, p[f'Hm_{r}'])
            inflow_input('AmbientAirTemperature', i, p[f'UA_{r}'])
            B[i, uin[f'power_{r}']] += p['f_conv']/C[i]; B[10+i, uin[f'power_{r}']] += (1-p['f_conv'])/C[10+i]
            if r in SOLAR: B[10+i, uin[SOLAR[r]]] += p[f'solar_{r}']/C[10+i]
            if i in GROUND: inflow_input('o5_cellar_285_AT', 10+i, U_FLOOR*FLOOR_AREA[i])
        s, eb, ed, s1, s2, e1, e2 = flows
        L, D, K, BED, BATH, COR, DOOR, C1, C2, ST = range(10)
        inflow_input('o5_Vent_living_SUA_AT', L, RHO_C*s); inflow_input('AmbientAirTemperature', L, RHO_C*max(eb+ed-s, 0))
        inflow_room(L, COR, eb+ed); inflow_room(COR, D, ed); inflow_room(COR, BATH, eb)
        inflow_input('o5_Vent_child1_SUA_AT', C1, RHO_C*s1); inflow_input('AmbientAirTemperature', C1, RHO_C*max(e1-s1, 0))
        inflow_input('o5_Vent_child2_SUA_AT', C2, RHO_C*s2); inflow_input('AmbientAirTemperature', C2, RHO_C*max(e2-s2, 0))
        if self.coupled:
            exchange = [(L, DOOR, k['k_door']), (L, COR, k['k_door']), (COR, D, k['k_door']), (COR, BATH, k['k_door']),
                        (L, K, kitchen_door*k['k_door']+(1-kitchen_door)*k['k_kitchen_closed']),
                        (COR, BED, k['k_kitchen_closed']), (L, ST, attic*k['k_trapdoor']),
                        (ST, C1, k['k_upper']), (ST, C2, k['k_upper'])]
            for a, b, q in exchange: link(a, b, RHO_C*q)
            for i in range(10):
                for j in range(i+1, 10):
                    if self.conduction[i, j] > 0: link(i, j, self.conduction[i, j])
        return A, B

    def discrete(self, key):
        if key not in self.cache:
            A, B = self.continuous(np.array(key[2:]), key[0], key[1])
            M = np.zeros((20+B.shape[1],)*2); M[:20, :20] = A; M[:20, 20:] = B
            E = expm(M*DT_H); self.cache[key] = (E[:20, :20], E[:20, 20:])
        return self.cache[key]

    def steps(self, b):
        """Per-interval (Phi, Gamma, u) using endpoint averages of inputs and conditions."""
        mid = lambda x: (x[:-1]+x[1:])/2
        flows = np.round(mid(b['flows'])/5)*5; door = mid(b['kitchen_door']); attic = mid(b['attic']); u = mid(b['inputs'])
        return [(*self.discrete((float(door[k]), float(attic[k]), *map(float, flows[k]))), u[k]) for k in range(len(u))]

    def simulate(self, b, x0):
        x = np.asarray(x0, float).copy(); out = [x[:10].copy()]
        for Phi, Gam, u in self.steps(b):
            x = Phi@x+Gam@u; out.append(x[:10].copy())
        return np.array(out)

    def filter(self, b, measured, settings=KALMAN):
        """Causal Kalman filter on all ten room air temperatures; returns states after each update."""
        x = np.concatenate([measured[0], measured[0]])
        P = np.diag([settings['initial_air_std_K']**2]*10+[settings['initial_mass_std_K']**2]*10)
        Q = np.diag([settings['process_air_std_K']**2]*10+[settings['process_mass_std_K']**2]*10)
        H = np.hstack([np.eye(10), np.zeros((10, 10))]); R = settings['sensor_std_K']**2
        states = [x.copy()]
        for k, (Phi, Gam, u) in enumerate(self.steps(b), start=1):
            x = Phi@x+Gam@u; P = Phi@P@Phi.T+Q
            x, P = update(x, P, H, measured[k], R); states.append(x.copy())
        return np.array(states)


# ---------------------------------------------------------------- fit and evaluation
def fit(train, airflow, coupled=True):
    if train['time'][-1] >= timestamp(TEST[0]): raise ValueError('Fit accepts training-phase data only')
    keys = names(coupled); b = boundary(train); y = train['temperature']
    x0 = np.concatenate([y[0], y[0]])

    def residual(z):
        sim = Thermal(unpack(z, keys), airflow, coupled).simulate(b, x0)
        return (sim[BURN_IN_STEPS:]-y[BURN_IN_STEPS:]).ravel()
    lower = pack({k: bound(k)[0] for k in keys}, keys); upper = pack({k: bound(k)[1] for k in keys}, keys)
    result = least_squares(residual, pack(start(coupled), keys), bounds=(lower, upper), x_scale='jac', max_nfev=200)
    J = result.jac; s = np.linalg.svd(J, compute_uv=False)
    p = unpack(result.x, keys)
    return p, dict(success=bool(result.success), status=int(result.status), message=result.message,
                   evaluations=int(result.nfev), residuals=len(result.fun),
                   train_rmse_K=float(np.sqrt(np.mean(result.fun**2))),
                   jacobian_condition_number=float(s[0]/s[-1]),
                   near_bound=[k for k, z, lo, hi in zip(keys, result.x, lower, upper) if min(z-lo, hi-z) < .02])


def metrics(prediction, target):
    e = np.asarray(prediction)-np.asarray(target)
    return dict(rmse_K=float(np.sqrt(np.mean(e**2))), mae_K=float(np.mean(abs(e))), bias_K=float(e.mean()),
                samples=int(e.size), room_rmse_K=np.sqrt(np.mean(e**2, axis=0)).tolist())


def evaluate(model, warm, test):
    """A: Kalman on the last 48 h of training only, then open loop over the test phase.
    B: daily 00:00 24-h forecasts from a causal Kalman state; baselines persistence and yesterday."""
    joined = {k: np.concatenate([warm[k], test[k]]) for k in warm}
    if not np.all(np.diff(joined['time']) == 600): raise ValueError('Warm-up and test are not contiguous')
    n0 = len(warm['time'])
    states = model.filter(boundary(joined), joined['temperature'])  # causal: state k uses measurements <= k
    # A: filtered state at the last warm-up sample (training data only), then open loop over the test phase.
    bridge = window(joined, n0-1, len(joined['time']))
    open_loop = model.simulate(boundary(bridge), states[n0-1])[1:]
    a = metrics(open_loop, test['temperature'])
    forecasts, persistence, yesterday, targets, starts = [], [], [], [], []
    for k in range(n0, len(joined['time'])-144):
        t = datetime.fromtimestamp(int(joined['time'][k]), CET)
        if (t.hour, t.minute) != (0, 0) or k-144 < 0: continue
        seg = window(joined, k, k+145)
        x = states[k]  # filtered with measurements up to and including k
        forecasts.append(model.simulate(boundary(seg), x)[1:])
        persistence.append(np.repeat(joined['temperature'][k:k+1], 144, axis=0))
        yesterday.append(joined['temperature'][k-143:k+1])
        targets.append(joined['temperature'][k+1:k+145]); starts.append(t.isoformat())
    F, Pz, Yz, T = map(np.array, (forecasts, persistence, yesterday, targets))
    horizon = {f'{h}h': {name: float(np.sqrt(np.mean((X[:, 6*h-1]-T[:, 6*h-1])**2))) for name, X in
                         [('model', F), ('persistence', Pz), ('yesterday', Yz)]} for h in (1, 6, 12, 24)}
    b = dict(starts=starts, model=metrics(F.reshape(-1, 10), T.reshape(-1, 10)),
             persistence=metrics(Pz.reshape(-1, 10), T.reshape(-1, 10)),
             yesterday=metrics(Yz.reshape(-1, 10), T.reshape(-1, 10)), by_horizon=horizon)
    return dict(open_loop=open_loop, a=a, b=b, forecasts=F, targets=T)


def build():
    data = load()
    train = segment(data, *TRAIN); test = segment(data, *TEST)
    warm = window(train, len(train['time'])-BURN_IN_STEPS-1, len(train['time']))
    airflow = airflow_coefficients()
    report = dict(method='Room-level two-node RC grey-box (air + mass per room), offline output-error fit',
                  protocol='docs/twinhouse-thermal-protocol.md', dataset='https://doi.org/10.24406/fordatis/76.2',
                  license='CC BY-SA 4.0', rooms=ROOM_NAMES, labels=LABELS,
                  train=[x.isoformat() for x in TRAIN], test=[x.isoformat() for x in TEST],
                  airflow_from_co2_greybox_v1=airflow, kalman=KALMAN,
                  volumes_m3=volumes().tolist(), floor_area_m2=FLOOR_AREA.tolist(),
                  wall_area_m2=shared_wall_areas().round(3).tolist(), ceiling_area_m2=ceiling_areas().round(3).tolist(),
                  variants={}, physical_accuracy_validated=False)
    series = {}
    for label, coupled in [('coupled', True), ('uncoupled', False)]:
        p, info = fit(train, airflow, coupled)
        result = evaluate(Thermal(p, airflow, coupled), warm, test)
        report['variants'][label] = dict(parameters=p, fit=info, evaluation_a=result['a'], evaluation_b=result['b'])
        series[label] = result
        print(json.dumps({label: dict(fit=info, A=result['a']['rmse_K'], B=result['b']['model']['rmse_K'],
                                      horizon=result['b']['by_horizon'])}, ensure_ascii=False), flush=True)
    hourly = slice(5, None, 6)
    report['test_hourly'] = dict(time=[datetime.fromtimestamp(int(t), CET).isoformat() for t in test['time'][hourly]],
                                 measured=test['temperature'][hourly].round(3).tolist(),
                                 coupled=series['coupled']['open_loop'][hourly].round(3).tolist(),
                                 uncoupled=series['uncoupled']['open_loop'][hourly].round(3).tolist(),
                                 boundary_rows=test['boundary_row'][hourly].tolist())
    report['source_sha256'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    report['data_cache_sha256'] = hashlib.sha256(CACHE.read_bytes()).hexdigest()
    out = ROOT/'artifacts'
    (out/'twinhouse-thermal.json').write_text(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2)+'\n')
    plot(report, series, test, out/'twinhouse-thermal.png')
    return report


def plot(report, series, test, path):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(4, 3, figsize=(16, 13), layout='constrained')
    days = (test['time']-test['time'][0])/86400
    for i, ax in enumerate(axes.flat[:10]):
        ax.plot(days, test['temperature'][:, i], color='#183f48', lw=1, label='Measured')
        ax.plot(days, series['coupled']['open_loop'][:, i], color='#15947c', lw=1, label='Grey-box')
        ax.plot(days, series['uncoupled']['open_loop'][:, i], color='#bf834b', lw=1, ls='--', label='No room coupling')
        r = report['variants']['coupled']['evaluation_a']['room_rmse_K'][i]
        ax.set_title(f'{ROOM_NAMES[i]} | open-loop RMSE {r:.2f} K', fontsize=10); ax.grid(alpha=.2)
        ax.set_xlabel('Days into free-float test'); ax.set_ylabel('°C')
    axes.flat[0].legend(fontsize=8, frameon=False)
    ax = axes.flat[10]; hz = [1, 6, 12, 24]
    for name, color, style in [('model', '#15947c', 'o-'), ('persistence', '#8a8a8a', 's--'), ('yesterday', '#bf834b', '^:')]:
        ax.plot(hz, [report['variants']['coupled']['evaluation_b']['by_horizon'][f'{h}h'][name] for h in hz], style, color=color, label=name)
    ax.set(title='Daily 24-h forecasts: RMSE by horizon', xlabel='Hours ahead', ylabel='RMSE (K)'); ax.grid(alpha=.2); ax.legend(fontsize=8, frameon=False)
    axes.flat[11].axis('off')
    a = report['variants']['coupled']['evaluation_a']; b = report['variants']['coupled']['evaluation_b']
    fig.suptitle(f"Twin House | room-level RC grey-box | train: free PRBS, test: free-float | open-loop RMSE {a['rmse_K']:.2f} K, "
                 f"24-h forecast RMSE {b['model']['rmse_K']:.2f} K", fontsize=13)
    fig.savefig(path, dpi=120); plt.close(fig)


if __name__ == '__main__':
    argparse.ArgumentParser().parse_args()
    build()
