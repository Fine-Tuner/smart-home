"""3D CFD transport -> volume-weighted POD -> causal Kalman CO2 reconstruction.

The three evaluation channels never enter training, initialization or filtering.
Velocity/temperature are CFD backgrounds, not inferred from CO2 observations.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path

import numpy as np
from scipy import sparse
from scipy.sparse.linalg import factorized
from scipy.spatial import cKDTree

from .cfd import ROOT
from .twinhouse import CHANNELS, aligned_data, observed, select_events
from .twinhouse3d import SENSORS, ROOMS, room_ids, transport_operator, doorway_airspeed
from scripts.prepare_twinhouse_data import CET

ASSIMILATED = (1, 4)
HELD_OUT = (0, 2, 3)
DT = 20
STEP = 600
RANK = 24
SETTINGS = dict(rank=RANK, dt_seconds=DT, observation_interval_seconds=STEP,
                sensor_std_ppm=20., initial_room_std_ppm=100.,
                process_room_std_ppm_per_interval=10.)
BANK = ROOT/'artifacts/twinhouse-flow-bank'


def eligible_events():
    events, excluded = select_events(aligned_data())
    selected = [e for e in events if np.all(e['o5_aroom_kitchen_door_pos'] == 0)]
    return selected, {**excluded, 'kitchen_not_always_closed':len(events)-len(selected)}


def inputs(e, reference_living_standard_m3_h):
    """Explicit information boundary. No evaluation-channel values returned."""
    return dict(times=e['time'].copy(), supply=e['CO2_SupplyAir'].copy(),
                measurements=np.column_stack([e[CHANNELS[i]] for i in ASSIMILATED]),
                flow=float(np.mean(e['o5_Vent_living_SUA_VFR']))/reference_living_standard_m3_h)


def initial_field(m, allowed):
    ids=room_ids(m['centres'])
    result=np.full(len(ids), allowed['measurements'][0,0])
    result[ids>=7]=allowed['measurements'][0,1]
    result[ids==3]=allowed['supply'][0]
    return result


def load_bank(directory=BANK):
    manifest=json.loads((directory/'manifest.json').read_text())
    if not manifest['accepted']:
        raise ValueError('CFD bank has not passed its numerical acceptance criteria')
    fields=[]
    for entry in manifest['cases']:
        file=directory/entry['file']
        if hashlib.sha256(file.read_bytes()).hexdigest()!=entry['sha256']:
            raise ValueError('CFD bank field hash mismatch')
        with np.load(file) as z:
            m={k:z[k] for k in z.files if k!='patches_json'}
            m['patches']={k:tuple(v) for k,v in json.loads(str(z['patches_json'])).items()}
        if fields and (not np.array_equal(m['owners'], fields[0]['owners']) or
                       not np.allclose(m['centres'], fields[0]['centres'])):
            raise ValueError('POD scenarios must use the same CFD mesh')
        fields.append(m)
    return manifest, fields


def pod(snapshots, volumes, rank):
    """Uncentred basis includes concentration offsets; no measured target needed."""
    weights=volumes/volumes.sum()
    X=np.asarray(snapshots)*np.sqrt(weights[:,None])
    eigenvalues,eigenvectors=np.linalg.eigh(X.T@X)
    order=np.argsort(eigenvalues)[::-1]
    order=order[eigenvalues[order]>max(eigenvalues.max()*1e-12,1e-14)]
    keep=order[:rank]
    modes=(X@eigenvectors[:,keep]/np.sqrt(eigenvalues[keep]))/np.sqrt(weights[:,None])
    return modes, float(eigenvalues[keep].sum()/eigenvalues[order].sum())


def training(fields, rank=RANK):
    """Synthetic, physically transported initial patterns, with no real CO2 data."""
    base=fields[0]; ids=room_ids(base['centres']); n=len(ids)
    # Independent ground, two upper rooms, stairs, sealed kitchen and bedroom.
    groups=[np.isin(ids,[0,2,4,5,6]),ids==7,ids==8,ids==9,ids==1,ids==3]
    seeds=np.column_stack(groups).astype(float)*1000.
    snapshots=[np.ones((n,1))*1000, seeds]
    for m in fields:
        loss,source=transport_operator(m)
        mass=m['volumes']/DT
        advance=factorized(sparse.diags(mass)+loss)
        states=seeds.copy()
        for t in range(DT,3601,DT):
            states=advance(mass[:,None]*states)
            if t%120==0:snapshots.append(states.copy())
    modes,energy=pod(np.concatenate(snapshots,axis=1),base['volumes'],rank)
    metadata=dict(scenarios=len(fields), initial_patterns=len(groups),
                  snapshot_columns=sum(x.shape[1] for x in snapshots),
                  retained_training_energy=energy, rank=modes.shape[1],
                  training_uses_measured_co2=False, snapshot_interval_seconds=120,
                  duration_seconds=3600)
    return modes, metadata


def update(state, covariance, H, measurement, variance):
    """Joseph-form Kalman analysis; missing sensor values are not assimilated."""
    valid=np.isfinite(measurement)
    if not np.any(valid):return state,covariance
    h=H[valid]; y=measurement[valid]
    R=np.eye(len(y))*variance
    cross=covariance@h.T
    gain=np.linalg.solve(h@cross+R,cross.T).T
    state=state+gain@(y-h@state)
    I=np.eye(len(state))-gain@h
    covariance=I@covariance@I.T+gain@R@gain.T
    return state,(covariance+covariance.T)/2


class ReducedTransport:
    def __init__(self, fields, factors, modes, settings=None):
        self.fields=fields;self.factors=np.asarray(factors)
        self.modes=modes;self.settings={**SETTINGS,**(settings or {})}
        self.weights=fields[0]['volumes']/fields[0]['volumes'].sum()
        self.project=modes.T*self.weights
        self.distance,self.cells=cKDTree(fields[0]['centres']).query(SENSORS)
        self.H=modes[self.cells[list(ASSIMILATED)]]
        ids=room_ids(fields[0]['centres'])
        self.room_map=self.project@np.column_stack([ids==i for i in range(len(ROOMS))])
        self.operators=[];self.full_operators=[]
        for m in fields:
            loss,source=transport_operator(m)
            self.full_operators.append((loss,source))
            A=-(modes.T@(loss@modes))/m['volumes'].sum()
            b=modes.T@source/m['volumes'].sum()
            self.operators.append((A,b))

    def operating_point(self, factor):
        if not self.factors[0]<=factor<=self.factors[-1]:
            raise ValueError('Operating point outside the CFD training range')
        right=min(np.searchsorted(self.factors,factor,side='right'),len(self.factors)-1)
        left=max(0,right-1)
        w=(factor-self.factors[left])/(self.factors[right]-self.factors[left]) if right!=left else 0
        return left,right,w

    def reconstruct(self, allowed):
        if not np.all(np.diff(allowed['times'])==STEP):
            raise ValueError('Observations must have the declared 600-second interval')
        rank=self.modes.shape[1]; left,right,w=self.operating_point(allowed['flow'])
        A=(1-w)*self.operators[left][0]+w*self.operators[right][0]
        b=(1-w)*self.operators[left][1]+w*self.operators[right][1]
        F=np.linalg.solve(np.eye(rank)-DT*A,np.eye(rank));g=F@(DT*b)
        F_interval=np.linalg.matrix_power(F,STEP//DT)
        state=self.project@initial_field(self.fields[0],allowed)
        baseline=state.copy()
        P=self.room_map@self.room_map.T*self.settings['initial_room_std_ppm']**2
        Q=self.room_map@self.room_map.T*self.settings['process_room_std_ppm_per_interval']**2
        histories=[state.copy()];free=[baseline.copy()];priors=[state.copy()]
        covariances=[P.copy()]
        # Both models start from the same allowed first observations. Do not
        # count or assimilate this initialization a second time.
        for j in range(1,len(allowed['times'])):
            for sub in range(1,STEP//DT+1):
                fraction=sub*DT/STEP
                boundary=(1-fraction)*allowed['supply'][j-1]+fraction*allowed['supply'][j]
                baseline=F@baseline+g*boundary
                state=F@state+g*boundary
            P=F_interval@P@F_interval.T+Q
            priors.append(state.copy())
            state,P=update(state,P,self.H,allowed['measurements'][j],self.settings['sensor_std_ppm']**2)
            if not np.isfinite(state).all() or np.linalg.eigvalsh(P).min()<-1e-6:
                raise ValueError('Invalid Kalman state/covariance')
            histories.append(state.copy());free.append(baseline.copy());covariances.append(P.copy())
        return dict(coefficients=np.array(histories), uncorrected=np.array(free),
                    prior=np.array(priors), covariance=np.array(covariances))

    def full_forecast(self, allowed,dt=DT):
        """Same interpolated endpoint operators as the ROM, before projection."""
        left,right,w=self.operating_point(allowed['flow'])
        m=self.fields[left]
        loss=(1-w)*self.full_operators[left][0]+w*self.full_operators[right][0]
        source=(1-w)*self.full_operators[left][1]+w*self.full_operators[right][1]
        if dt<=0 or STEP%dt:raise ValueError('Scalar time step must divide the observation interval')
        mass=m['volumes']/dt
        advance=factorized(sparse.diags(mass)+loss)
        state=initial_field(m,allowed);history=[state.copy()];balance=[]
        for j in range(1,len(allowed['times'])):
            for sub in range(1,STEP//dt+1):
                f=sub*dt/STEP;boundary=(1-f)*allowed['supply'][j-1]+f*allowed['supply'][j]
                next_state=advance(mass*state+source*boundary)
                balance.append(abs(float(mass@(next_state-state)+np.sum(loss@next_state)-source.sum()*boundary)))
                state=next_state
            history.append(state.copy())
        return np.array(history), max(balance)


def metrics(prediction, target):
    error=np.asarray(prediction)-np.asarray(target)
    return dict(rmse_ppm=float(np.sqrt(np.mean(error**2))),mae_ppm=float(np.mean(abs(error))),
                bias_ppm=float(error.mean()),samples=error.size,
                channel_rmse_ppm=np.sqrt(np.mean(error**2,axis=0)).tolist())


def build(directory=BANK):
    manifest,fields=load_bank(directory)
    modes,training_info=training(fields)
    model=ReducedTransport(fields,[c['flow_factor'] for c in manifest['cases']],modes)
    events,excluded=eligible_events();records=[];arrays={}
    display=np.arange(0,len(model.weights),max(1,int(np.ceil(len(model.weights)/3000))))
    for number,e in enumerate(events):
        allowed=inputs(e,manifest['reference_living_standard_m3_h'])
        result=model.reconstruct(allowed)
        full,balance=model.full_forecast(allowed)
        fine,_=model.full_forecast(allowed,dt=DT//2)
        analysed=result['coefficients']@modes.T
        if not np.isfinite(full).all() or not np.isfinite(fine).all() or full.min()<0 or fine.min()<0 or analysed.min()<0:
            raise ValueError('Nonphysical concentration field; refusing to publish scores')
        target=observed(e)  # Read only AFTER producing the forecasts.
        local=model.modes[model.cells]
        predictions={name:result[key]@local.T for name,key in
                     [('pod','uncorrected'),('kalman','coefficients'),('prior','prior')]}
        predictions['cfd']=full[:,model.cells]
        left,right,w=model.operating_point(allowed['flow'])
        velocity=(1-w)*fields[left]['velocity'][display]+w*fields[right]['velocity'][display]
        temperature=(1-w)*fields[left]['temperature'][display]+w*fields[right]['temperature'][display]
        record=dict(id=datetime.fromtimestamp(int(e['time'][0]),CET).isoformat(),split=e['split'],
                    times=[datetime.fromtimestamp(int(t),CET).isoformat() for t in e['time']],
                    gas_rows=e['gas_row'].tolist(), flow_factor=allowed['flow'],
                    observations_ppm=target.tolist(),
                    predictions_ppm={k:v.tolist() for k,v in predictions.items()},
                    metrics={k:metrics(v[1:,HELD_OUT],target[1:,HELD_OUT]) for k,v in predictions.items()},
                    full_order_mass_balance_residual_ppm_m3_s=balance,
                    scalar_time_refinement=dict(coarse_dt_seconds=DT,fine_dt_seconds=DT//2,
                        sensor_rmse_ppm=float(np.sqrt(np.mean((full[1:,model.cells]-fine[1:,model.cells])**2))),
                        volume_weighted_rmse_ppm=float(np.sqrt(np.mean((full[1:]-fine[1:])**2@model.weights)))),
                    analysed_field_range_ppm=[float(analysed.min()),float(analysed.max())],
                    field=dict(before_ppm=(result['uncorrected']@modes[display].T).round(1).tolist(),
                        after_ppm=analysed[:,display].round(1).tolist(),velocity_m_s=velocity.round(5).tolist(),
                        temperature_C=(temperature-273.15).round(3).tolist()),
                    pod_vs_full_sensor_rmse_ppm=float(np.sqrt(np.mean((predictions['pod']-predictions['cfd'])**2))))
        records.append(record)
        arrays[f'event_{number}_coefficients']=result['coefficients']
        arrays[f'event_{number}_uncorrected']=result['uncorrected']
        if e['split']=='holdout' and not any(k.startswith('display_') for k in arrays):
            arrays['display_positions']=fields[0]['centres'][display]
            arrays['display_co2_before']=result['uncorrected']@modes[display].T
            arrays['display_co2_after']=result['coefficients']@modes[display].T
        print(json.dumps(dict(event=record['id'],split=e['split'],metrics=record['metrics']),ensure_ascii=False),flush=True)
    scores={}
    for split in ['calibration','holdout']:
        selected=[e for e in records if e['split']==split]
        target=np.concatenate([np.array(e['observations_ppm'])[1:,HELD_OUT] for e in selected])
        scores[split]={name:metrics(np.concatenate([np.array(e['predictions_ppm'][name])[1:,HELD_OUT] for e in selected]),target)
                       for name in ['cfd','pod','prior','kalman']}
        a=scores[split]['pod']['rmse_ppm'];b=scores[split]['kalman']['rmse_ppm']
        scores[split]['improvement_percent']=100*(a-b)/a
        scores[split]['events']=len(selected)
    first_holdout=next(e for e in events if e['split']=='holdout')
    left,right,w=model.operating_point(inputs(first_holdout,manifest['reference_living_standard_m3_h'])['flow'])
    flow={**fields[left],'velocity':(1-w)*fields[left]['velocity']+w*fields[right]['velocity']}
    airspeed=doorway_airspeed(flow,first_holdout)
    airspeed['event']=datetime.fromtimestamp(int(first_holdout['time'][0]),CET).isoformat()
    report=dict(method='3D finite-volume CFD transport + volume-weighted POD + causal Kalman filter',
                reference='https://doi.org/10.1016/j.buildenv.2025.113858',
                dataset='https://doi.org/10.24406/fordatis/76.2',license='CC BY-SA 4.0',
                settings=SETTINGS,training=training_info,flow_bank=manifest,
                assimilated_channels=[CHANNELS[i] for i in ASSIMILATED],
                held_out_channels=[CHANNELS[i] for i in HELD_OUT],channels=CHANNELS,
                held_out_initial_observations_used=False,uses_future_indoor_observations=False,
                sample_cell_distance_m=model.distance.tolist(),scores=scores,events=records,
                field_geometry=dict(positions=fields[0]['centres'][display].round(5).tolist(),rooms=ROOMS,
                    sensors=SENSORS,total_cells=len(model.weights),display_cells=len(display)),
                doorway_airspeed=airspeed,
                excluded_events=excluded,physical_accuracy_validated=False,
                limitations=['CO2-only assimilation. CFD velocity and temperature are not corrected by these measurements.',
                    'Standard k-epsilon baseline retains momentum buoyancy but omits the optional turbulence buoyancy-production correction that destabilized the earlier runs.',
                    'Transport on a mean CFD background omits correlations between transient velocity and concentration fluctuations.',
                    'First-order upwind transport and positive two-point diffusion omit explicit non-orthogonal diffusion corrections. Spatial discretization error and mesh independence remain unvalidated.',
                    'The sealed kitchen/bedroom omit measured door gaps and envelope leakage.',
                    'Supply CO2 and operating conditions are known boundary inputs: conditional reconstruction, not an autonomous forecast.',
                    'Operating-point interpolation scales reference terminal flows together using the living supply. Reference density, wall and supply temperatures and relative terminal flow ratios stay fixed.',
                    'Sensor locations, wall temperatures, diffuser geometry and tracer timing retain documented assumptions.',
                    '10-minute published means are treated as timestamp samples; original fixed CET labels are unchanged.',
                    'Kalman analysis uses simultaneous observations at other locations. Prior is the causal 10-minute prediction.',
                    'Earlier work already examined some test events; the new filter settings are not tuned on their errors.'])
    output=ROOT/'artifacts'
    np.savez_compressed(output/'twinhouse-rom.npz',modes=modes,weights=model.weights,
                        centres=fields[0]['centres'],room_ids=room_ids(fields[0]['centres']),
                        sensor_cells=model.cells,settings_json=json.dumps(SETTINGS),
                        generators=np.stack([a for a,b in model.operators]),
                        boundary_sources=np.stack([b for a,b in model.operators]),
                        flow_factors=model.factors,observation_matrix=model.H,room_map=model.room_map,**arrays)
    report['model_sha256']=hashlib.sha256((output/'twinhouse-rom.npz').read_bytes()).hexdigest()
    report['source_sha256']=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    report['aligned_dataset_sha256']=hashlib.sha256((ROOT/'artifacts/twinhouse-data.npz').read_bytes()).hexdigest()
    (output/'twinhouse-rom.json').write_text(json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2)+'\n')
    plot(report,output/'twinhouse-rom-comparison.png')
    return report


def plot(report,path):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    hold=[e for e in report['events'] if e['split']=='holdout']
    fig,axes=plt.subplots(len(hold),3,figsize=(13,2.5*len(hold)),layout='constrained',squeeze=False)
    for row,e in enumerate(hold):
        for col,i in enumerate(HELD_OUT):
            ax=axes[row,col];t=np.arange(7)*10
            ax.plot(t,np.array(e['observations_ppm'])[:,i],'o-',color='#183f48',label='Held-out measured')
            for name,label,color,style in [('pod','POD before','#bf834b','--'),('kalman','POD + Kalman','#15947c','-')]:
                ax.plot(t,np.array(e['predictions_ppm'][name])[:,i],style,color=color,label=label)
            ax.set(title=f"{CHANNELS[i].replace('CO2_','')} | {e['id'][5:16]}",xlabel='Minutes',ylabel='CO2 (ppm)')
            ax.grid(alpha=.2)
    axes[0,0].legend(fontsize=8,frameon=False)
    s=report['scores']['holdout']
    fig.suptitle(f"Twin House | spatial + temporal holdout | RMSE {s['pod']['rmse_ppm']:.1f} -> {s['kalman']['rmse_ppm']:.1f} ppm\n"
                 'Living low, dining, kitchen NEVER assimilated or used for initialization; scored at 10–60 min',fontsize=13)
    fig.savefig(path,dpi=150);plt.close(fig)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--bank',type=Path,default=BANK)
    args=parser.parse_args();result=build(args.bank)
    print(json.dumps(result['scores'],indent=2))
