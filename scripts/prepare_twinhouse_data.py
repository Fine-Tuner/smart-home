"""Preserve published Twin House rows; normalize selected columns, never impute."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json

import numpy as np
import openpyxl

from airlab.cfd import ROOT

RAW = ROOT/'data/twinhouse/raw'
CET = timezone(timedelta(hours=1))
BOUNDARY_COLUMNS = [
    'o5_aroom_living_110_AT','o5_aroom_dining_110_AT','o5_aroom_kitchen_110_AT',
    'o5_aroom_bed_110_AT','o5_aroom_child1_110_AT','o5_aroom_child2_110_AT',
    'o5_Vent_living_SUA_VFR','o5_Vent_bath_EHA_VFR','o5_Vent_dining_EHA_VFR',
    'o5_Vent_child1_SUA_VFR','o5_Vent_child2_SUA_VFR',
    'o5_Vent_child1_EHA_VFR','o5_Vent_child2_EHA_VFR',
    'o5_aroom_child1_win_pos','o5_aroom_kitchen_door_pos',
    'o5_attic_door_pos','o5_CO2_dosing_flow',
    'o5_aroom_bath_110_AT','o5_aroom_corridor_110_AT','o5_aroom_doorway_110_AT',
    'o5_aroom_stairs_110_AT','o5_Vent_living_SUA_AT','o5_Vent_child1_SUA_AT','o5_Vent_child2_SUA_AT',
]


def timestamp(value):
    if not isinstance(value,datetime): raise ValueError(f'Expected Excel datetime: {value!r}')
    # Specification §3.1: winter/CET throughout, including after March 31.
    return int(value.replace(tzinfo=CET).timestamp())


def read_sheet(path,time_column,columns=None):
    book=openpyxl.load_workbook(path,read_only=True,data_only=True)
    try:
        rows=book.active.values
        header=list(next(rows))
        columns=columns or header[1:]
        indices=[header.index(name) for name in columns]
        times,values=[],[]
        for row in rows:
            times.append(timestamp(row[time_column]))
            selected=[]
            for index in indices:
                value=row[index]
                if value is None or value=='NA': selected.append(np.nan)
                elif isinstance(value,(int,float)): selected.append(float(value))
                else: raise ValueError(f'Unexpected measurement {value!r} in {path.name}')
            values.append(selected)
        return np.array(times,dtype=np.int64),np.array(values,dtype=float),columns
    finally: book.close()


def prepare():
    manifest=json.loads((RAW/'provenance.json').read_text())
    for file in manifest['files']:
        if hashlib.sha256((RAW/file['file']).read_bytes()).hexdigest()!=file['sha256']:
            raise ValueError(f'Source hash mismatch: {file["file"]}')
    sources=[('gas','CONCENTRATION_10Min.xlsx',0,None),
             ('boundary','Twin_house_O5_exp2_full1_10min.xlsx',1,BOUNDARY_COLUMNS),
             ('weather','Twin_house_weather_exp2_10min_compensated.xlsm',1,
              ['Pressure_Atmosphere','AmbientAirTemperature','WindSpeed','WindDirection'])]
    arrays={};audit={'dataset':manifest['doi'],'license':manifest['license'],
                     'timezone':'fixed CET UTC+01:00 (no DST)',
                     'changes':'Selected columns converted to float; NA/empty -> NaN. All rows retained, including duplicate timestamps. No interpolation, smoothing or concentration adjustment.',
                     'sources':{}}
    for label,file,index,columns in sources:
        time,values,columns=read_sheet(RAW/file,index,columns)
        arrays.update({f'{label}_time':time,f'{label}_values':values,
                       f'{label}_columns':np.array(columns),f'{label}_row':np.arange(2,len(time)+2)})
        counts=Counter(time)
        audit['sources'][label]={'file':file,'rows':len(time),
            'first':datetime.fromtimestamp(int(time[0]),CET).isoformat(),
            'last':datetime.fromtimestamp(int(time[-1]),CET).isoformat(),
            'missing_by_column':dict(zip(columns,np.isnan(values).sum(axis=0).tolist())),
            'duplicate_timestamps':{datetime.fromtimestamp(int(t),CET).isoformat():n for t,n in counts.items() if n>1}}
    (ROOT/'artifacts').mkdir(exist_ok=True)
    np.savez_compressed(ROOT/'artifacts/twinhouse-data.npz',**arrays)
    (ROOT/'artifacts/twinhouse-data-audit.json').write_text(json.dumps(audit,indent=2)+'\n')
    print(json.dumps({key:{k:v for k,v in value.items() if k!='missing_by_column'} for key,value in audit['sources'].items()},indent=2))
    return audit


if __name__=='__main__': prepare()
