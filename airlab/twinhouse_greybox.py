"""Room-level grey-box CO2 model with offline-learned interzone exchange.

Physics skeleton: well-mixed rooms, measured mechanical flows and the door
topology of the 3D model. Coefficients are fitted to screened earlier events
only. Not 3D CFD; no occupant sources, temperature or in-room shape.
Rules: docs/twinhouse-greybox-protocol.md. Variant 'v1' is the primary,
pre-specified model; 'kitchen_leak' is a post-hoc exploratory variant.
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

from . import twinhouse
from .cfd import ROOT
from .twinhouse import CHANNELS, aligned_data, observed, select_events
from .twinhouse3d import ROOMS, W
from .twinhouse_rom import update
from scripts.prepare_twinhouse_data import CET

ZONES = ['L', 'H', 'D', 'K', 'C1', 'U']
ZONE_LABELS = ['거실+현관', '복도+욕실', '식당', '주방', '상층 방 1', '상층 방 2+계단']
CHANNEL_ZONES = [0, 0, 2, 3, 4]  # living010, living110, dining, kitchen, Child1
ASSIMILATED = (1, 4)
HELD_OUT = (0, 2, 3)
BASE = ['k_door', 'k_kitchen_closed', 'k_trapdoor', 'k_upper', 'alpha']
VARIANTS = {
    'v1': dict(parameters=BASE, status='primary_prespecified', suffix=''),
    'kitchen_leak': dict(parameters=BASE+['k_kitchen_leak'], status='exploratory_post_hoc', suffix='-kitchen-leak'),
}
BOUNDS = dict(k_door=(.1, 2000.), k_kitchen_closed=(.1, 2000.), k_trapdoor=(.1, 2000.), k_upper=(.1, 2000.),
              alpha=(0., 1.), k_kitchen_leak=(.1, 2000.))
START = dict(k_door=100., k_kitchen_closed=10., k_trapdoor=50., k_upper=100., alpha=.5, k_kitchen_leak=5.)
KALMAN = dict(sensor_std_ppm=20., initial_zone_std_ppm=100., process_zone_std_ppm_per_interval=10.)
RISE_LIMIT_PPM = 50.
LINEAR_TOL_PPM = 1e-2
ATTIC_TABLE12_M3 = 151.72
TEMPERATURES = [['living', 'doorway'], ['corridor', 'bath'], ['dining'], ['kitchen'], ['child1'], ['child2', 'stairs']]


def start(variant='v1'):
    return {n: START[n] for n in VARIANTS[variant]['parameters']}


def room_volume(name):
    b = next(r['bounds'] for r in ROOMS if r['id'] == name)
    return float(np.prod(np.subtract(b[3:], b[:3])))


def attic_split():
    """Gable profile in y, extruded in x; wall thickness excluded; scaled to Table 12."""
    knee = 2.91-W/2*np.tan(np.pi/6)
    y = (np.arange(20000)+.5)*W/20000
    h = knee+(2.91-knee)*(1-abs(y-W/2)/(W/2))
    dy = W/20000
    child1 = np.sum(np.where(y < 4.71, 5.235, 2.115)*h)*dy
    stairs = np.sum(np.where(y > 4.92, 2.91, 0.)*h)*dy
    child2 = np.sum(3.915*h)*dy
    total = child1+stairs+child2
    return ATTIC_TABLE12_M3*child1/total, ATTIC_TABLE12_M3*(child2+stairs)/total


def volumes():
    c1, u = attic_split()
    return np.array([room_volume('living')+room_volume('doorway'), room_volume('hall')+room_volume('bath'),
                     room_volume('dining'), room_volume('kitchen'), c1, u])


def screen(events):
    """Data-quality and source-free rules only; never forecast error."""
    kept, excluded = [], Counter()
    for e in events:
        if np.all(np.abs(np.diff(observed(e), 2, axis=0)) < LINEAR_TOL_PPM):
            excluded['interpolated_linear_co2'] += 1; continue
        if np.diff(e['CO2_Child1']).max() > RISE_LIMIT_PPM:
            excluded['source_room_rise_over_50ppm'] += 1; continue
        kept.append(e)
    return kept, dict(excluded)


def boundary(e):
    """Explicit information boundary: operation/weather inputs, no indoor CO2."""
    keys = ['time', 'CO2_SupplyAir', 'Pressure_Atmosphere', 'o5_aroom_kitchen_door_pos',
            'o5_Vent_living_SUA_VFR', 'o5_Vent_bath_EHA_VFR', 'o5_Vent_dining_EHA_VFR',
            'o5_Vent_child1_SUA_VFR', 'o5_Vent_child2_SUA_VFR', 'o5_Vent_child1_EHA_VFR', 'o5_Vent_child2_EHA_VFR']
    keys += [f'o5_aroom_{n}_110_AT' for group in TEMPERATURES for n in group]
    return {k: np.asarray(e[k]).copy() for k in keys}


def capacity(b):
    """Standard-volume equivalent capacity, matching 20°C/1013.25 hPa flows."""
    temps = np.array([np.nanmean([b[f'o5_aroom_{n}_110_AT'][0] for n in group]) for group in TEMPERATURES])
    pressure = b['Pressure_Atmosphere'][0]*100
    if not 80000 < pressure < 110000 or not np.all((temps > 0) & (temps < 45)):
        raise ValueError('Invalid initial air density inputs')
    return volumes()*(pressure/(287.05*(temps+273.15)))/1.204


def generator(cap, flows, kitchen_open, p):
    """Zones 0-5 plus supply concentration at index 6. Rates in standard m3/h."""
    s, eb, ed, s1, s2, e1, e2 = flows
    M = np.zeros((7, 7))

    def inflow(source, zone, q):
        if q < 0: raise ValueError('Negative flow')
        M[zone, zone] -= q/cap[zone]; M[zone, source] += q/cap[zone]

    def exchange(a, b, q):
        inflow(a, b, q); inflow(b, a, q)
    # Ground: supply (or make-up air at supply CO2) -> L -> H -> {bath extract, D}.
    inflow(6, 0, max(s, eb+ed)); inflow(0, 1, eb+ed); inflow(1, 2, ed)
    # Upper rooms: balanced per room; imbalance exchanged with outdoor at supply CO2.
    inflow(6, 4, max(s1, e1)); inflow(6, 5, max(s2, e2))
    exchange(0, 1, p['k_door']); exchange(1, 2, p['k_door'])
    exchange(0, 3, (1-kitchen_open)*p['k_kitchen_closed']+kitchen_open*p['k_door'])
    exchange(0, 5, p['k_trapdoor']); exchange(4, 5, p['k_upper'])
    # Exploratory: kitchen envelope leak to outdoor air (supply CO2 as proxy).
    inflow(6, 3, p.get('k_kitchen_leak', 0.))
    return M


def transitions(b, p):
    cap = capacity(b); result = []
    for j in range(1, len(b['time'])):
        avg = lambda key: float(np.mean(b[key][j-1:j+1]))
        flows = [avg('o5_Vent_'+k) for k in ['living_SUA_VFR', 'bath_EHA_VFR', 'dining_EHA_VFR', 'child1_SUA_VFR',
                                              'child2_SUA_VFR', 'child1_EHA_VFR', 'child2_EHA_VFR']]
        M = generator(cap, flows, avg('o5_aroom_kitchen_door_pos'), p)
        result.append((expm(M*(b['time'][j]-b['time'][j-1])/3600), avg('CO2_SupplyAir')))
    return result


def initial_full(first, alpha):
    """Evaluation A: all five sensors at t0. Unobserved H and U by fixed rules."""
    living = (first[0]+first[1])/2; ground = first[:3].mean()
    return np.array([living, (living+first[2])/2, first[2], first[3], first[4], ground+alpha*(first[4]-ground)])


def initial_sparse(first, alpha):
    """Evaluation B: only living 1.1 m and Child1 at t0."""
    living, child = first
    return np.array([living, living, living, living, child, living+alpha*(child-living)])


def simulate(b, p, state):
    history = [state.copy()]
    for phi, supply in transitions(b, p):
        state = phi[:6, :6]@state+phi[:6, 6]*supply
        history.append(state.copy())
    return np.array(history)


def forecast(e, p):
    """Evaluation A: initial indoor CO2 + measured future operation inputs only."""
    return simulate(boundary(e), p, initial_full(observed(e)[0], p['alpha']))[:, CHANNEL_ZONES]


def assimilate(b, measurements, p, settings=KALMAN):
    """Evaluation B: causal Kalman filter on zone states. Returns prior/analysis/free run."""
    measurements = np.asarray(measurements, float)
    state = initial_sparse(measurements[0], p['alpha']); free = state.copy()
    P = np.eye(6)*settings['initial_zone_std_ppm']**2
    Q = np.eye(6)*settings['process_zone_std_ppm_per_interval']**2
    H = np.zeros((2, 6)); H[0, 0] = 1; H[1, 4] = 1
    analysis, prior, uncorrected = [state.copy()], [state.copy()], [free.copy()]
    for j, (phi, supply) in enumerate(transitions(b, p), start=1):
        F = phi[:6, :6]; g = phi[:6, 6]*supply
        state = F@state+g; free = F@free+g; P = F@P@F.T+Q
        prior.append(state.copy())
        state, P = update(state, P, H, measurements[j], settings['sensor_std_ppm']**2)
        if not np.isfinite(state).all() or np.linalg.eigvalsh(P).min() < -1e-6:
            raise ValueError('Invalid Kalman state/covariance')
        analysis.append(state.copy()); uncorrected.append(free.copy())
    pick = lambda x: np.array(x)[:, CHANNEL_ZONES]
    return dict(kalman=pick(analysis), prior=pick(prior), greybox=pick(uncorrected))


def pack(p, names):
    """Exchange coefficients in log space; alpha stays linear."""
    return np.array([p[n] if n == 'alpha' else np.log(p[n]) for n in names])


def unpack(z, names):
    return {n: float(v if n == 'alpha' else np.exp(v)) for n, v in zip(names, z)}


def fit(calibration, variant='v1'):
    if not calibration or any(e['split'] != 'calibration' for e in calibration):
        raise ValueError('Fit accepts calibration events only')
    names = VARIANTS[variant]['parameters']
    targets = [observed(e)[1:] for e in calibration]

    def residual(z):
        p = unpack(z, names)
        return np.concatenate([(forecast(e, p)[1:]-t).ravel()/100 for e, t in zip(calibration, targets)])
    lower = pack({n: BOUNDS[n][0] for n in names}, names); upper = pack({n: BOUNDS[n][1] for n in names}, names)
    result = least_squares(residual, pack(start(variant), names), bounds=(lower, upper),
                           ftol=1e-10, xtol=1e-10, gtol=1e-10, max_nfev=400)
    if not result.success: raise ValueError(f'Grey-box calibration failed: {result.message}')
    J = result.jac; singular = np.linalg.svd(J, compute_uv=False)
    dof = max(1, len(result.fun)-len(result.x)); sigma2 = 2*result.cost/dof
    try: std = np.sqrt(np.diag(np.linalg.inv(J.T@J))*sigma2)
    except np.linalg.LinAlgError: std = np.full(len(result.x), np.inf)
    low, high = result.x-1.96*std, result.x+1.96*std
    interval = {n: ([low[i], high[i]] if n == 'alpha' else [float(np.exp(low[i])), float(np.exp(high[i]))])
                for i, n in enumerate(names)}
    info = dict(success=bool(result.success), evaluations=int(result.nfev), residuals=len(result.fun),
                calibration_rmse_ppm=float(np.sqrt(np.mean((result.fun*100)**2))),
                jacobian_condition_number=float(singular[0]/singular[-1]),
                near_bound=dict(zip(names, (np.minimum(result.x-lower, upper-result.x) < .02).tolist())),
                approx_95_interval={k: [float(a), float(b)] for k, (a, b) in interval.items()},
                interval_note='Linearized least-squares intervals (log space for k). Assumes independent residuals; '
                              'residuals within an event are correlated, so these understate uncertainty.')
    return unpack(result.x, names), info


def metrics(prediction, target):
    error = np.asarray(prediction)-np.asarray(target)
    return dict(rmse_ppm=float(np.sqrt(np.mean(error**2))), mae_ppm=float(np.mean(abs(error))),
                bias_ppm=float(error.mean()), samples=int(error.size),
                channel_rmse_ppm=np.sqrt(np.mean(error**2, axis=0)).tolist())


def event_id(e):
    return datetime.fromtimestamp(int(e['time'][0]), CET).isoformat()


def rom_predictions():
    path = ROOT/'artifacts/twinhouse-rom.json'
    if not path.exists(): return {}
    report = json.loads(path.read_text())
    return {e['id']: e['predictions_ppm'] for e in report['events']}


def evaluation_b(events, p, rom):
    rows, pooled = [], {}
    for e in events:
        target = observed(e)
        result = assimilate(boundary(e), target[:, ASSIMILATED], p)  # held-out never passed
        predictions = {**result, 'copy_living110': np.repeat(target[:, [1]], 5, axis=1)}
        if event_id(e) in rom:
            for name in ['cfd', 'pod', 'kalman']:
                predictions['rom_'+name] = np.array(rom[event_id(e)][name])
        rows.append(dict(id=event_id(e), predictions_ppm={k: v.tolist() for k, v in predictions.items()},
                         metrics={k: metrics(v[1:, HELD_OUT], target[1:, HELD_OUT]) for k, v in predictions.items()}))
        for k, v in predictions.items():
            pooled.setdefault(k, ([], []))
            pooled[k][0].append(v[1:, HELD_OUT]); pooled[k][1].append(target[1:, HELD_OUT])
    scores = {k: metrics(np.concatenate(a), np.concatenate(b)) for k, (a, b) in pooled.items() if len(a) == len(events)}
    return dict(events=[r['id'] for r in rows], scores=scores, per_event=rows)


def pooled_scores(rows, split):
    selected = [r for r in rows if r['split'] == split]
    target = np.concatenate([np.array(r['observations_ppm'])[1:] for r in selected])
    return {k: metrics(np.concatenate([np.array(r['predictions_ppm'][k])[1:] for r in selected]), target)
            for k in selected[0]['predictions_ppm']}


def build(variant='v1'):
    spec = VARIANTS[variant]
    events, base_excluded = select_events(aligned_data())
    kept, screened = screen(events)
    calibration = [e for e in kept if e['split'] == 'calibration']
    holdout = [e for e in kept if e['split'] == 'holdout']
    p, fit_info = fit(calibration, variant)
    old_rates, old_info = twinhouse.fit(calibration)
    rows = []
    for e in holdout+calibration:
        target = observed(e)
        predictions = dict(greybox=forecast(e, p), persistence=np.repeat(target[:1], len(target), axis=0),
                           four_zone=twinhouse.forecast(e, old_rates)[:, twinhouse.CHANNEL_ZONES])
        rows.append(dict(id=event_id(e), split=e['split'], kitchen_open=e['o5_aroom_kitchen_door_pos'].tolist(),
                         times=[datetime.fromtimestamp(int(t), CET).isoformat() for t in e['time']],
                         gas_rows=e['gas_row'].tolist(), observations_ppm=target.tolist(),
                         predictions_ppm={k: v.tolist() for k, v in predictions.items()},
                         metrics={k: metrics(v[1:], target[1:]) for k, v in predictions.items()}))
    rom = rom_predictions()
    rom_events = [e for e in holdout if np.all(e['o5_aroom_kitchen_door_pos'] == 0) and event_id(e) in rom]
    report = dict(
        method='Room-level grey-box: well-mixed zones, measured mechanical flows, offline-fitted exchange coefficients',
        variant=variant, status=spec['status'],
        protocol='docs/twinhouse-greybox-protocol.md', dataset='https://doi.org/10.24406/fordatis/76.2', license='CC BY-SA 4.0',
        zones=[dict(id=z, label=l, volume_m3=float(v)) for z, l, v in zip(ZONES, ZONE_LABELS, volumes())],
        channels=CHANNELS, channel_zones=CHANNEL_ZONES,
        selection=dict(base_excluded=base_excluded, screen_excluded=screened, rise_limit_ppm=RISE_LIMIT_PPM,
                       linear_tolerance_ppm=LINEAR_TOL_PPM, calibration_events=len(calibration), holdout_events=len(holdout),
                       calibration_ids=[event_id(e) for e in calibration], holdout_ids=[event_id(e) for e in holdout]),
        parameters_standard_m3_h=p, parameter_bounds={n: list(BOUNDS[n]) for n in spec['parameters']},
        fit=fit_info, four_zone_refit=dict(rates_standard_m3_h=old_rates.tolist(), fit=old_info),
        evaluation_a=dict(description='60-min conditional forecast from all five sensors at t0; scored 10-60 min, all five sensors',
                          scores=pooled_scores(rows, 'holdout'), calibration_scores=pooled_scores(rows, 'calibration')),
        evaluation_b=dict(description='ROM protocol: assimilate living 1.1 m + Child1; score living 0.1 m, dining, kitchen',
                          kalman_settings=KALMAN,
                          information_note='Grey-box coefficients were fitted on calibration-period data from all five sensors, '
                                           'including held-out locations. The CFD-ROM used no measured CO2 for training.',
                          rom_matched=evaluation_b(rom_events, p, rom), all_screened_holdout=evaluation_b(holdout, p, rom)),
        events=rows, physical_accuracy_validated=False,
        limitations=['Tracer decay after injection in a test house: no occupant sources, no air conditioning, no temperature dynamics.',
                     'Effective exchange coefficients, not measured door flows. Four calibration events only.',
                     'Living 0.1 m and 1.1 m share one well-mixed zone: in-room stratification is not modelled.',
                     'Sleeping room isolated and unscored. Unobserved hall/bath and child2/stairs initial states use fixed rules or alpha.',
                     'Mechanical flow imbalances are exchanged with outdoor air at supply CO2; no envelope infiltration model '
                     'except the exploratory kitchen leak.',
                     '10-minute published means treated as samples at their labels; no timing correction.'])
    if variant != 'v1':
        report['limitations'].insert(0, 'POST-HOC EXPLORATORY: structure added after inspecting v1 holdout residuals. '
                                        'Holdout scores are not an independent test.')
    output = ROOT/'artifacts'
    report['source_sha256'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    report['aligned_dataset_sha256'] = hashlib.sha256((output/'twinhouse-data.npz').read_bytes()).hexdigest()
    name = 'twinhouse-greybox'+spec['suffix']
    (output/f'{name}.json').write_text(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2)+'\n')
    plot(report, output/f'{name}.png')
    return report


def plot(report, path):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    hold = [e for e in report['events'] if e['split'] == 'holdout']
    fig, axes = plt.subplots(len(hold), 5, figsize=(17, 2.4*len(hold)), layout='constrained', squeeze=False)
    styles = [('greybox', 'Grey-box', '#15947c', '-'), ('four_zone', '4-zone (refit)', '#bf834b', '--'),
              ('persistence', 'Hold t0 value', '#8a8a8a', ':')]
    for row, e in enumerate(hold):
        t = np.arange(len(e['times']))*10
        for col in range(5):
            ax = axes[row, col]
            ax.plot(t, np.array(e['observations_ppm'])[:, col], 'o-', ms=3, color='#183f48', label='Measured')
            for key, label, color, style in styles:
                ax.plot(t, np.array(e['predictions_ppm'][key])[:, col], style, color=color, label=label)
            door = 'open' if np.mean(e['kitchen_open']) == 1 else 'closed' if np.mean(e['kitchen_open']) == 0 else 'opens'
            ax.set_title(f"{CHANNELS[col].replace('CO2_', '')} | {e['id'][5:16]} | kitchen {door}", fontsize=9)
            ax.grid(alpha=.2)
            if row == len(hold)-1: ax.set_xlabel('Minutes')
            if col == 0: ax.set_ylabel('CO2 (ppm)')
    axes[0, 0].legend(fontsize=7, frameon=False)
    s = report['evaluation_a']['scores']
    tag = '' if report['variant'] == 'v1' else ' | +kitchen leak, POST-HOC EXPLORATORY'
    fig.suptitle(f"Twin House | room-level grey-box{tag} | 60-min forecast on temporal holdout | RMSE grey-box "
                 f"{s['greybox']['rmse_ppm']:.1f}, 4-zone {s['four_zone']['rmse_ppm']:.1f}, hold-t0 {s['persistence']['rmse_ppm']:.1f} ppm",
                 fontsize=12)
    fig.savefig(path, dpi=130); plt.close(fig)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--variant', choices=list(VARIANTS), default='v1')
    result = build(parser.parse_args().variant)
    print(json.dumps(dict(variant=result['variant'], parameters=result['parameters_standard_m3_h'], fit=result['fit'],
                          evaluation_a={k: v['rmse_ppm'] for k, v in result['evaluation_a']['scores'].items()},
                          evaluation_a_calibration={k: v['rmse_ppm'] for k, v in result['evaluation_a']['calibration_scores'].items()},
                          evaluation_b={s: {k: v['rmse_ppm'] for k, v in result['evaluation_b'][s]['scores'].items()}
                                        for s in ['rom_matched', 'all_screened_holdout']}), ensure_ascii=False, indent=2))
