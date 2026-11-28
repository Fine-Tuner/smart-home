"""Transient buoyant RANS backgrounds with finite-window and time-step checks.

No indoor CO2 observations enter this numerical acceptance test.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import re

import numpy as np

from .cfd import header
from .twinhouse3d import docker,flow_data
from .twinhouse_bank import prepare

LIMITS=dict(velocity_rms_m_s=.005,velocity_relative_rms=.1,temperature_rms_K=.1,nut_relative_rms=.1)


def setup(source,checkpoint,target,dt,duration):
    prepare(source,checkpoint,target,subset=False)
    docker(target,'postProcess -func writeCellCentres -time 0 > log.centres0 2>&1 && postProcess -func writeCellVolumes -time 0 > log.volumes0 2>&1')
    f=target/'system/fvSchemes';f.write_text(f.read_text().replace('steadyState','Euler'))
    (target/'system/fvSolution').write_text(header('fvSolution')+'''solvers {
p_rgh { solver GAMG; tolerance 1e-8; relTol 0.05; maxIter 1000; smoother DICGaussSeidel; nCellsInCoarsestLevel 40; nPreSweeps 1; nPostSweeps 2; }
p_rghFinal { $p_rgh; relTol 0; }
"(U|T|k|epsilon).*" { solver PBiCGStab; preconditioner DILU; tolerance 1e-8; relTol 0; }
}
PIMPLE { nOuterCorrectors 2; nCorrectors 2; nNonOrthogonalCorrectors 0; pRefPoint (1 1 1); pRefValue 0; }
relaxationFactors { equations { ".*" 1; } }
''')
    (target/'system/controlDict').write_text(header('controlDict')+f'''application buoyantBoussinesqPimpleFoam;
startFrom startTime; startTime 0; stopAt endTime; endTime {duration}; deltaT {dt}; adjustTimeStep no;
writeControl runTime; writeInterval 100; purgeWrite 0; writeFormat ascii; writePrecision 12; runTimeModifiable true;
functions {{ means {{ type fieldAverage; libs (fieldFunctionObjects);
executeControl timeStep; executeInterval 1; writeControl writeTime; restartOnOutput true;
fields ( U {{ mean on; prime2Mean off; base time; }} T {{ mean on; prime2Mean off; base time; }}
nut {{ mean on; prime2Mean off; base time; }} phi {{ mean on; prime2Mean off; base time; }} ); }} }}
''')
    (target/'transient.json').write_text(json.dumps(dict(dt_seconds=dt,duration_seconds=duration,
        source=str(source.resolve()),checkpoint=str(checkpoint),window_seconds=100),indent=2)+'\n')


def solve(path,extend_to=None):
    settings=json.loads((path/'transient.json').read_text())  # Written after setup completes.
    redirect='>'
    if extend_to is not None:
        completed_windows(path)  # Resume only a complete, finite declared run.
        if extend_to<=settings['duration_seconds'] or extend_to%100:
            raise ValueError('Extension must add complete 100-second windows')
        control=path/'system/controlDict'
        text=re.sub(r'startFrom\s+\w+;', 'startFrom latestTime;',control.read_text())
        text=re.sub(r'\bendTime\s+[^;]+;',f'endTime {extend_to};',text)
        control.write_text(text)
        settings['duration_seconds']=extend_to
        (path/'transient.json').write_text(json.dumps(settings,indent=2)+'\n')
        # restartOnOutput also resets the fieldAverage counters on restart.
        # Preserve every physical time step in the original validation log.
        redirect='>>'
    elif (path/'log.pimpleFoam').exists():
        raise ValueError('Existing run: use --extend-to; refusing to overwrite its log')
    # A small serial case avoids MPI progress-thread/core contention across cases.
    docker(path,f'buoyantBoussinesqPimpleFoam {redirect} log.pimpleFoam 2>&1')
    if 'End' not in (path/'log.pimpleFoam').read_text():raise ValueError('Incomplete transient run')


def difference(a,b):
    v=a['volumes'];weights=v/v.sum()
    def rms(x):return float(np.sqrt(weights@(np.sum(x*x,axis=1) if x.ndim==2 else x*x)))
    u=rms(a['velocity']-b['velocity'])
    d=dict(velocity_rms_m_s=u,velocity_relative_rms=u/max(rms(b['velocity']),1e-12),
           temperature_rms_K=rms(a['temperature']-b['temperature']),
           nut_relative_rms=rms(a['nut']-b['nut'])/max(rms(b['nut']),1e-12))
    return dict(accepted=all(np.isfinite(d[k]) and d[k]<=v for k,v in LIMITS.items()),**d,
                max_velocity_difference_m_s=float(np.linalg.norm(a['velocity']-b['velocity'],axis=1).max()))


def mean(a,b):
    result={**a}
    for key in ['velocity','temperature','nut','flux']:result[key]=(a[key]+b[key])/2
    return result


def completed_windows(path):
    settings=json.loads((path/'transient.json').read_text());duration=settings['duration_seconds']
    if duration<300 or duration%100:raise ValueError('Require at least three complete 100-second windows')
    log=(path/'log.pimpleFoam').read_text()
    times=re.findall(r'^Time = ([\d.e+-]+)',log,re.M)
    if 'End' not in log or not times or not np.isclose(float(times[-1]),duration):
        raise ValueError('Transient run did not reach the declared end time')
    expected=np.arange(settings['dt_seconds'],duration+settings['dt_seconds']/2,settings['dt_seconds'])
    if len(times)!=len(expected) or not np.allclose(np.array(times,dtype=float),expected):
        raise ValueError('Actual time steps do not match the declared refinement')
    if 'FOAM FATAL' in log or re.search(r'\b(?:nan|inf)\b',log,re.I):raise ValueError('Non-finite solver log')
    if re.search(r'No Iterations 1000\b',log):raise ValueError('A pressure solve reached its iteration limit')
    # Inner PIMPLE loops are fixed-count. Their acceptance comes from the
    # temporal refinement below, not a fabricated nonlinear convergence flag.
    end_res=[float(x) for x in re.findall(r'Final residual = ([^,]+)',log)]
    if not end_res or not np.isfinite(end_res).all():raise ValueError('Invalid linear solve history')
    output=[]
    for t in [duration-100,duration]:
        output.append(flow_data(path,t,suffix='Mean'))
        # Verify fieldAverage's actual accumulation interval, not just filenames.
        props=(path/str(t)/'uniform/functionObjects/functionObjectProperties').read_text()
        elapsed=[float(x) for x in re.findall(r'totalTime\s+([^;]+);',props)]
        if len(elapsed)!=4 or not np.allclose(elapsed,100):raise ValueError('Averaging window is not 100 seconds')
    return settings,output,hashlib.sha256(log.encode()).hexdigest()


def validate(coarse,fine):
    cs,c,ch=completed_windows(coarse);fs,f,fh=completed_windows(fine)
    if cs['source']!=fs['source'] or cs['checkpoint']!=fs['checkpoint'] or cs['duration_seconds']!=fs['duration_seconds']:
        raise ValueError('Temporal refinement must use the same initial state and duration')
    if not np.isclose(cs['dt_seconds']/fs['dt_seconds'],2):raise ValueError('Expected a factor-two time refinement')
    for file in ['system/fvSchemes','system/fvSolution','constant/transportProperties','constant/turbulenceProperties','constant/fvOptions','constant/g','0/U','0/T','0/k','0/epsilon','0/p_rgh','0/nut','0/alphat','0/phi']:
        # A cold start may derive phi from U; a restart may carry saved flux.
        # Both refinement runs must make the same choice.
        if file=='0/phi':
            if (coarse/file).exists()!=(fine/file).exists():raise ValueError('Only one refinement run has initial flux')
            if not (coarse/file).exists():continue
        if (coarse/file).read_bytes()!=(fine/file).read_bytes():raise ValueError('Temporal refinement changed the initial state or numerical/physical model')
    for key in ['owners','neighbours','centres','volumes']:
        if not np.array_equal(c[0][key],f[0][key]):raise ValueError('Temporal comparison uses different meshes')
    cm=mean(*c);fm=mean(*f)
    checks=dict(coarse_window_stability=difference(*c),fine_window_stability=difference(*f),time_refinement=difference(cm,fm))
    proof=dict(accepted=all(d['accepted'] for d in checks.values()),kind='finite-window mean buoyant URANS',
        limits=LIMITS,checks=checks,coarse_path=str(coarse.resolve()),fine_path=str(fine.resolve()),
        coarse=cs,fine=fs,coarse_log_sha256=ch,fine_log_sha256=fh,
        averaged_interval_seconds=[fs['duration_seconds']-200,fs['duration_seconds']],
        steady_residual_convergence_claimed=False)
    (fine/'mean-validation.json').write_text(json.dumps(proof,indent=2)+'\n')
    if not proof['accepted']:raise ValueError(f'Mean flow acceptance failed: {checks}')
    return proof,fm


if __name__=='__main__':
    p=argparse.ArgumentParser();sub=p.add_subparsers(dest='action',required=True)
    q=sub.add_parser('prepare');q.add_argument('source',type=Path);q.add_argument('checkpoint');q.add_argument('target',type=Path);q.add_argument('--dt',type=float,default=1.);q.add_argument('--duration',type=int,default=300)
    q=sub.add_parser('solve');q.add_argument('case',type=Path);q.add_argument('--extend-to',type=int)
    q=sub.add_parser('validate');q.add_argument('coarse',type=Path);q.add_argument('fine',type=Path)
    a=p.parse_args()
    if a.action=='prepare':setup(a.source,a.checkpoint,a.target,a.dt,a.duration)
    elif a.action=='solve':solve(a.case,a.extend_to)
    else:print(json.dumps(validate(a.coarse,a.fine)[0],indent=2))
