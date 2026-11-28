"""Measured multiroom-house CO2 comparison using a four-zone mass balance.

This is a calibrated, well-mixed multizone baseline, not a 3-D CFD solution.
Only earlier events fit exchange rates; later events remain a temporal holdout.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime
import json

import numpy as np
from scipy.linalg import expm
from scipy.optimize import least_squares

from .cfd import ROOT
from scripts.prepare_twinhouse_data import CET, timestamp

VOLUMES = np.array([164.,19.34,29.09,151.72])
ZONE_NAMES = ['ground','kitchen','sleeping','attic']
CHANNELS = ['CO2_living_010','CO2_living_110','CO2_dining','CO2_Kitchen','CO2_Child1']
CHANNEL_ZONES = [0,0,0,1,3]
SPLIT = timestamp(datetime(2019,4,1))
HORIZON = 6  # Six future ten-minute samples, excluding initial observations.


def aligned_data():
    with np.load(ROOT/'artifacts/twinhouse-data.npz') as archive:
        source={k:archive[k] for k in archive.files}
    maps={}
    for label in ('gas','boundary','weather'):
        counts=Counter(source[label+'_time'])
        maps[label]={int(t):i for i,t in enumerate(source[label+'_time']) if counts[t]==1}
    times=np.array(sorted(set.intersection(*(set(v) for v in maps.values()))),dtype=np.int64)
    joined={'time':times}
    for label,index in maps.items():
        indices=[index[int(t)] for t in times]
        for j,name in enumerate(source[label+'_columns']):
            joined[str(name)]=source[label+'_values'][indices,j]
        joined[label+'_row']=source[label+'_row'][indices]
    return joined


def select_events(data):
    """Rules depend on source flags/coverage/initial excitation, not forecast error."""
    t=data['time'];dose=data['o5_CO2_dosing_flow'];events=[];excluded=Counter()
    begin=timestamp(datetime(2019,3,22,10,30));finish=timestamp(datetime(2019,4,25,10,30))
    required=CHANNELS+['CO2_SupplyAir','Pressure_Atmosphere',
        'o5_aroom_living_110_AT','o5_aroom_dining_110_AT','o5_aroom_kitchen_110_AT',
        'o5_aroom_bed_110_AT','o5_aroom_child1_110_AT','o5_aroom_child2_110_AT',
        'o5_Vent_living_SUA_VFR','o5_Vent_bath_EHA_VFR','o5_Vent_dining_EHA_VFR',
        'o5_Vent_child1_SUA_VFR','o5_Vent_child2_SUA_VFR',
        'o5_Vent_child1_EHA_VFR','o5_Vent_child2_EHA_VFR',
        'o5_aroom_kitchen_door_pos','o5_aroom_child1_win_pos','o5_attic_door_pos']
    for off in np.flatnonzero((dose[1:]==0)&(dose[:-1]>0))+1:
        start=off+3;end=start+HORIZON
        if end>=len(t) or not begin<=t[start]<finish: continue
        section=slice(start,end+1)
        if t[end]>=finish or (t[start]<SPLIT<=t[end]): excluded['phase_or_split_boundary']+=1;continue
        if not np.all(np.diff(t[off-1:end+1])==600): excluded['time_gap']+=1;continue
        if not np.all(dose[off:end+1]==0): excluded['reinjection_flag']+=1;continue
        if not all(np.isfinite(data[k][section]).all() for k in required): excluded['missing_data']+=1;continue
        if not np.all(data['o5_aroom_child1_win_pos'][off:end+1]==0): excluded['window_not_closed']+=1;continue
        if not np.all(data['o5_attic_door_pos'][off:end+1]==1): excluded['different_attic_state']+=1;continue
        if not np.isin(data['o5_aroom_kitchen_door_pos'][section],[0,1]).all(): excluded['partial_door_state']+=1;continue
        if data['CO2_Child1'][start]-data['CO2_SupplyAir'][start]<100: excluded['low_initial_excitation']+=1;continue
        if np.any(data['o5_Vent_living_SUA_VFR'][section]<10): excluded['ventilation_off']+=1;continue
        event={k:v[section].copy() for k,v in data.items()}
        event['split']='calibration' if t[end]<SPLIT else 'holdout'
        event['off_time']=int(t[off]);events.append(event)
    if not events or not any(e['split']=='holdout' for e in events): raise ValueError('No eligible comparison events')
    # Reject overlapping forecasts rather than count the same observation twice.
    if any(a['time'][-1]>=b['time'][0] for a,b in zip(events,events[1:])):
        raise ValueError('Overlapping event windows')
    return events,dict(excluded)


def observed(event):
    return np.column_stack([event[k] for k in CHANNELS])


def zone_observations(event):
    c=observed(event)
    return np.column_stack([c[:,:3].mean(axis=1),c[:,3],c[:,4]])


def capacity(event):
    # Measured Q is at 20°C / 1013.25hPa. Equivalent standard-volume capacity
    # accounts for the house's altitude, using fixed initial event density.
    temp=np.array([(event['o5_aroom_living_110_AT'][0]+event['o5_aroom_dining_110_AT'][0])/2,
                   event['o5_aroom_kitchen_110_AT'][0],event['o5_aroom_bed_110_AT'][0],
                   (event['o5_aroom_child1_110_AT'][0]+event['o5_aroom_child2_110_AT'][0])/2])
    pressure=event['Pressure_Atmosphere'][0]*100
    if not 80000<pressure<110000 or not np.all((temp>0)&(temp<45)):
        raise ValueError('Invalid initial air density inputs')
    return VOLUMES*(pressure/(287.05*(temp+273.15)))/1.204


def generator(capacities,kitchen_exchange,attic_exchange,outdoor_exchange):
    """Mass-conserving symmetric interzone exchange; rates in standard m3/h."""
    matrix=np.zeros((5,5))
    for a,b,q in [(0,1,kitchen_exchange),(0,3,attic_exchange)]:
        if q<0: raise ValueError('Negative exchange')
        matrix[a,a]-=q/capacities[a];matrix[a,b]+=q/capacities[a]
        matrix[b,b]-=q/capacities[b];matrix[b,a]+=q/capacities[b]
    for i,q in enumerate(outdoor_exchange):
        if q<0: raise ValueError('Negative outdoor flow')
        matrix[i,i]-=q/capacities[i];matrix[i,4]=q/capacities[i]
    return matrix


def forecast(event,rates):
    """Uses only initial indoor CO2 and measured external/operation inputs."""
    initial=zone_observations(event)[0]
    state=np.array([initial[0],initial[1],event['CO2_SupplyAir'][0],initial[2],0.])
    capacities=capacity(event);prediction=[state[:4].copy()]
    closed,open_increment,attic=rates
    for j in range(1,len(event['time'])):
        # Treat published 10-minute means as values at their labelled times.
        # Inputs for each interval use midpoint averages; indoor targets unused.
        avg=lambda key:float(np.mean(event[key][j-1:j+1]))
        qground=max(avg('o5_Vent_living_SUA_VFR'),avg('o5_Vent_bath_EHA_VFR')+avg('o5_Vent_dining_EHA_VFR'))
        qattic=max(avg('o5_Vent_child1_SUA_VFR')+avg('o5_Vent_child2_SUA_VFR'),
                   avg('o5_Vent_child1_EHA_VFR')+avg('o5_Vent_child2_EHA_VFR'))
        qkitchen=closed+open_increment*avg('o5_aroom_kitchen_door_pos')
        matrix=generator(capacities,qkitchen,attic,[qground,0,0,qattic])
        state[4]=avg('CO2_SupplyAir')
        state=expm(matrix*((event['time'][j]-event['time'][j-1])/3600))@state
        prediction.append(state[:4].copy())
    return np.array(prediction)


def fit(calibration):
    if not calibration or any(e['split']!='calibration' for e in calibration):
        raise ValueError('Fit accepts calibration events only')
    def residual(log_rates):
        rates=np.exp(log_rates)
        return np.concatenate([(forecast(e,rates)[1:,[0,1,3]]-zone_observations(e)[1:]).ravel()/100 for e in calibration])
    lower=np.log([.001,.001,.001]);upper=np.log([100,1500,1500])
    result=least_squares(residual,np.log([2,100,100]),bounds=(lower,upper),ftol=1e-9,xtol=1e-9,gtol=1e-9,max_nfev=150)
    if not result.success: raise ValueError(f'Exchange calibration failed: {result.message}')
    singular=np.linalg.svd(result.jac,compute_uv=False)
    return np.exp(result.x),{'success':bool(result.success),'evaluations':result.nfev,
        'jacobian_condition_number':float(singular[0]/singular[-1]),
        'near_bound':(np.minimum(result.x-lower,upper-result.x)<.02).tolist(),
        'bounds_standard_m3_h':[[.001,100],[.001,1500],[.001,1500]],
        'parameter_interpretation':'Effective fitted mixing, not uniquely measured directional flow or a CFD-derived velocity.'}


def score(events,rates):
    differences=np.concatenate([forecast(e,rates)[1:,CHANNEL_ZONES]-observed(e)[1:] for e in events])
    zone_diff=np.concatenate([forecast(e,rates)[1:,[0,1,3]]-zone_observations(e)[1:] for e in events])
    return {'events':len(events),'future_times':len(differences),'channel_samples':int(differences.size),
            'rmse_ppm':float(np.sqrt(np.mean(differences**2))),
            'mae_ppm':float(np.mean(abs(differences))),
            'channel_rmse_ppm':np.sqrt(np.mean(differences**2,axis=0)).tolist(),
            'zone_rmse_ppm':np.sqrt(np.mean(zone_diff**2,axis=0)).tolist()}


def build():
    data=aligned_data();events,excluded=select_events(data)
    calibration=[e for e in events if e['split']=='calibration']
    holdout=[e for e in events if e['split']=='holdout']
    rates,fit_info=fit(calibration)
    report={'title':'Twin House O5 multiroom CO2 decay comparison',
        'dataset':'https://fordatis.fraunhofer.de/handle/fordatis/161.2','doi':'10.24406/fordatis/76.2',
        'license':'CC BY-SA 4.0','model':'four-zone well-mixed mass balance; NOT 3D CFD',
        'status':'diagnostic_multizone_comparison','physical_accuracy_validated':False,
        'zones':[{'id':n,'volume_m3':v} for n,v in zip(ZONE_NAMES,VOLUMES.tolist())],
        'channels':CHANNELS,'channel_zones':CHANNEL_ZONES,
        'split_time':datetime.fromtimestamp(SPLIT,CET).isoformat(),
        'selection':{'phase':'User-3, 2019-03-22 10:30 to 2019-04-25 10:30 fixed CET',
                     'horizon_minutes':60,'guard_after_dosing_off_minutes':30,
                     'window_state':0,'attic_raw_state':1,'min_initial_attic_excess_ppm':100,
                     'excluded_candidates':excluded},
        'rates_standard_m3_h':{'kitchen_closed':float(rates[0]),'kitchen_open':float(rates[0]+rates[1]),'ground_attic_state1':float(rates[2])},
        'fit':fit_info,'calibration':score(calibration,rates),'holdout':score(holdout,rates),
        'warnings':['Temporal holdout comparison is diagnostic, not a validated whole-house/3D model.'],
        'assumptions':[
            'Four publisher-defined air bodies. Ground combines living/corridor/bath/dining/doorway; attic combines child1/child2/stairs. Sleeping has no tracer sensor and is not scored.',
            'Initial ground concentration is the arithmetic mean of living010/living110/dining; initial attic uses Child1. These are approximations to volume means.',
            'Three effective interzone exchange parameters fit earlier events only. Kitchen opening adds nonnegative exchange. Attic raw state1 is held fixed; no global bit-to-open/closed claim.',
            'Use measured supply CO2, mechanical flows and initial air density. Supply/extract imbalance is balanced with outdoors at measured supply CO2; other infiltration ignored.',
            'Sleeping is isolated and initialized at supply concentration. No inference about its unmeasured CO2 accuracy.',
            'Published ten-minute means treated as samples at labelled times. Dosing flag0 plus30-minute guard is an operational proxy for source-free decay; no source-flow measurement or timing-lag correction.',
            'Measured future ventilation/background are prescribed boundary conditions. No future indoor CO2 is assimilated. Initial observations are excluded from scores.',
            'No fitted parameter is changed using holdout error. No pointwise 3D velocity, pressure, thermal, window-open, or arbitrary-house validation.'
        ],'events':[]}
    for e in events:
        prediction=forecast(e,rates)
        report['events'].append({'id':datetime.fromtimestamp(int(e['time'][0]),CET).isoformat(),
            'split':e['split'],'times':[datetime.fromtimestamp(int(t),CET).isoformat() for t in e['time']],
            'dosing_off':datetime.fromtimestamp(e['off_time'],CET).isoformat(),
            'gas_rows':e['gas_row'].tolist(),'boundary_rows':e['boundary_row'].tolist(),
            'observed_ppm':observed(e).tolist(),'predicted_ppm':prediction[:,CHANNEL_ZONES].tolist(),
            'zone_predicted_ppm':prediction.tolist(),'supply_ppm':e['CO2_SupplyAir'].tolist(),
            'kitchen_open':e['o5_aroom_kitchen_door_pos'].tolist(),
            'child1_rise_over_50ppm_steps':int(np.count_nonzero(np.diff(e['CO2_Child1'])>50)),
            'metrics':score([e],rates)})
    if any(fit_info['near_bound']):
        report['warnings'].append('Exchange fit reaches a parameter bound; physical exchange rates are not established.')
    if any(e['child1_rise_over_50ppm_steps'] for e in report['events']):
        report['warnings'].append('Some flag-off windows contain >50 ppm Child1 increases. Possible delayed mixing, source/timing mismatch or limitations of the well-mixed model remain unresolved. These events are retained, not filtered by error.')
    path=ROOT/'artifacts/twinhouse.json';path.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    plot(report)
    print(json.dumps({k:report[k] for k in ('rates_standard_m3_h','fit','calibration','holdout')},indent=2))
    return report


def plot(report):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    chosen=next(e for e in report['events'] if e['split']=='holdout')
    figure,axes=plt.subplots(2,3,figsize=(12,6),layout='constrained')
    for i,ax in enumerate(axes.flat):
        if i==5:
            ax.axis('off');ax.text(0,1,'Temporal holdout\nFirst held-out event, not best case\nInitial sample excluded from scores\n4-zone model; NOT 3D CFD\nCC BY-SA 4.0\nKersken & Strachan (2020)',va='top',fontsize=11);continue
        time=np.arange(len(chosen['times']))*10
        ax.plot(time,np.array(chosen['observed_ppm'])[:,i],'o-',ms=4,label='Measured',color='#257f83')
        ax.plot(time,np.array(chosen['predicted_ppm'])[:,i],'--',label='Multizone',color='#b66f3f')
        ax.set_title(CHANNELS[i]);ax.set_xlabel('Minutes after initialization');ax.set_ylabel('CO2 (ppm)');ax.grid(alpha=.2)
    axes[0,0].legend();figure.suptitle(f'Twin House O5 / {chosen["id"]} / DIAGNOSTIC, NOT VALIDATED',fontsize=12)
    figure.savefig(ROOT/'artifacts/twinhouse-comparison.png',dpi=150);plt.close(figure)


if __name__=='__main__': build()
