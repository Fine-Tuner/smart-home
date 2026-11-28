"""Extract the version-pinned CC BY 4.0 MINIBAT measurements without filling gaps."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import urllib.request
import zipfile

import numpy as np
import openpyxl

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / 'data/minibat/raw'
DATASET = 'https://data.mendeley.com/datasets/hp2cx64vw6/3'
ARCHIVE_URL = 'https://data.mendeley.com/public-api/zip/hp2cx64vw6/download/3'
COLUMNS = ['X','Y','Z','Vx','Vy','Vz','txx','tyy','tzz','txy','txz','tyz']
PLANES = {'M1': ('Median plan M1',880), **{f'T{i}': (f'Transversal plan T{i}',396) for i in range(1,5)}}


def eligible(position, velocity):
    """Paper section 2.2 limits velocity measurement to speeds above 0.1 m/s."""
    if any(v is None or not np.isfinite(v) for v in position): return 'missing_position'
    if any(v is None or not np.isfinite(v) for v in velocity): return 'missing_velocity'
    if np.linalg.norm(velocity) <= .1: return 'below_measurement_threshold'
    return None


def prepare(download=False):
    provenance = json.loads((RAW/'provenance.json').read_text())
    if download:
        request = urllib.request.Request(ARCHIVE_URL,headers={'User-Agent':'Mozilla/5.0'})
        content = urllib.request.urlopen(request,timeout=60).read()
        with zipfile.ZipFile(io.BytesIO(content)) as downloaded:
            if downloaded.testzip(): raise ValueError('Corrupt archive')
        # ZIP timestamps may change; file-level publisher hashes below are authoritative.
        archive = zipfile.ZipFile(io.BytesIO(content))
    else:
        content = (RAW/'minibat-v3.zip').read_bytes()
        expected = next(f['sha256'] for f in provenance['files'] if f['file']=='minibat-v3.zip')
        if hashlib.sha256(content).hexdigest() != expected: raise ValueError('Archive SHA256 mismatch')
        archive = zipfile.ZipFile(io.BytesIO(content))
    metadata = json.loads((RAW/'metadata-v3.json').read_text())
    metadata_expected = next(f['sha256'] for f in provenance['files'] if f['file']=='metadata-v3.json')
    if hashlib.sha256((RAW/'metadata-v3.json').read_bytes()).hexdigest() != metadata_expected:
        raise ValueError('Metadata SHA256 mismatch')
    if metadata['version'] != 3: raise ValueError('Expected MINIBAT v3')
    hashes = {f['content_details']['sha256_hash'] for f in metadata['files']}
    for member in archive.namelist():
        if member.endswith('.xlsx') and hashlib.sha256(archive.read(member)).hexdigest() not in hashes:
            raise ValueError(f'Publisher SHA256 mismatch: {member}')
    planes = []
    for name,(folder,count) in PLANES.items():
        member = f'Isothermal case/{folder}/Airflow_dynamics.xlsx'
        binary = archive.read(member)
        workbook = openpyxl.load_workbook(io.BytesIO(binary),read_only=True,data_only=True)
        rows = list(workbook.active.values)
        if list(rows[2][:12]) != COLUMNS or len(rows)-4 != count:
            raise ValueError(f'Unexpected layout: {member}')
        records=[]
        for excel_row,row in enumerate(rows[4:],5):
            vals=[float(v) if isinstance(v,(float,int)) and np.isfinite(v) else None for v in row[:12]]
            position, velocity = vals[:3],vals[3:6]
            reason=eligible(position,velocity)
            records.append({'row':excel_row,'position':position,'velocity':velocity,
                            'reynolds_stress':vals[6:12],'eligible':reason is None,'excluded_reason':reason})
        if any(any(v<0 or v>limit for v,limit in zip(r['position'],(3.1,3.1,2.5))) for r in records if r['eligible']):
            raise ValueError('Measurement outside room')
        planes.append({'id':name,'file':member,'sha256':hashlib.sha256(binary).hexdigest(),
                       'rows':len(records),'eligible_rows':sum(r['eligible'] for r in records),'samples':records})
        workbook.close()
    result={'dataset':DATASET,'doi':'10.17632/hp2cx64vw6.3','license':'CC BY 4.0',
            'attribution':'Gresse, Teddy (2020), Detailed airflow dynamics and temperature data of axisymmetric and anisothermal jets developing in a room, Mendeley Data, V3.',
            'paper':'https://doi.org/10.1016/j.dib.2020.105382','condition':'isothermal',
            'room_m':[3.1,3.1,2.5],'inlet_velocity_m_s':1.67,'inlet_diameter_m':.12,
            'reynolds_number':13360,'kinematic_viscosity_m2_s':1.67*.12/13360,
            'inlet_temperature_c':21.8,'mean_velocity_uncertainty_m_s':.05,
            'eligibility':'Finite position and mean velocity; measured speed > 0.1 m/s (paper section 2.2). Other rows preserved, never replaced with zero.',
            'changes':'XLSX converted to JSON; original row numbers retained; no interpolation, mirroring, smoothing, or fitting.',
            'planes':planes}
    target=ROOT/'data/minibat/measurements.json'
    target.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    print(json.dumps({'planes':[{k:p[k] for k in ('id','rows','eligible_rows')} for p in planes],
                      'total':sum(p['rows'] for p in planes),'eligible':sum(p['eligible_rows'] for p in planes)},indent=2))
    return result


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--download',action='store_true',help='Fetch pinned version and verify publisher file hashes')
    prepare(parser.parse_args().download)
