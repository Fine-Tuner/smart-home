"""Reproduce the source-flag mismatch without applying a clock correction."""
from datetime import datetime
import json

import numpy as np

from airlab.cfd import ROOT
from airlab.twinhouse import aligned_data
from scripts.prepare_twinhouse_data import RAW, CET, read_sheet, timestamp


def audit():
    d=aligned_data();t=d['time'];rise=np.diff(d['CO2_Child1'])>100;flag=d['o5_CO2_dosing_flow']
    periods=[]
    for start,end in [('2019-03-22','2019-03-30'),('2019-04-01','2019-04-10')]:
        mask=rise&(t[1:]>=timestamp(datetime.fromisoformat(start)))&(t[1:]<timestamp(datetime.fromisoformat(end)))
        scores=[]
        # Positive offset means testing a later flag against the current rise.
        for offset in range(-12,13):
            indices=np.flatnonzero(mask)+1+offset
            valid=(indices>=0)&(indices<len(flag))
            scores.append({'flag_offset_minutes':offset*10,'rise_steps_with_flag_on_fraction':float(np.mean(flag[indices[valid]]>0))})
        periods.append({'start':start,'end_exclusive':end,'rise_threshold_ppm':100,'rise_steps':int(mask.sum()),'lag_associations':scores})
    gt,gas,columns=read_sheet(RAW/'CONCENTRATION_10Min.xlsx',0)
    ht,hourly,_=read_sheet(RAW/'CONCENTRATION_60Min.xlsx',0)
    lookup={int(time):i for i,time in enumerate(gt)};differences=[]
    for time,row in zip(ht,hourly):
        times=np.arange(time-3000,time+1,600)
        if not all(int(x) in lookup for x in times):continue
        means=gas[[lookup[int(x)] for x in times]].mean(axis=0)
        good=np.isfinite(means)&np.isfinite(row);differences.extend(abs(means[good]-row[good]))
    result={'clock_correction_applied':False,'official_time_convention':'fixed CET UTC+1',
            'finding':'Relative flag/concentration alignment differs by period. This is association, not proof of DST error, injection duration, or sampling-line lag.',
            'periods':periods,'hourly_vs_preceding_six_10min':{'comparisons':len(differences),'max_absolute_difference_ppm':max(differences)},
            'interpretation':'Hourly labels align with preceding six 10-minute rows; original ten-minute averaging-bin endpoints and line delays remain unconfirmed.'}
    path=ROOT/'artifacts/twinhouse-timing-audit.json';path.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({'hourly':result['hourly_vs_preceding_six_10min'],'periods':[{'start':p['start'],'rise_steps':p['rise_steps'],'best_offset':max(p['lag_associations'],key=lambda x:x['rise_steps_with_flag_on_fraction'])} for p in periods]},indent=2))
    return result


if __name__=='__main__':audit()
