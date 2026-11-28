"""Converged operating-point CFD bank on the existing Twin House geometry.

Sealed cavities have an analytic zero-flow solution and a separate pressure
gauge. Solve the connected ventilated region with one pressure reference, then
map it back to the original full mesh without adding artificial door leakage.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil

import numpy as np
from scipy.spatial import cKDTree

from .cfd import ROOT, header, clean, values
from .twinhouse3d import CASE, docker, flow_data, mesh_arrays, room_ids, setup, initialize_mesh

LIMITS={'Ux':1e-6,'Uy':1e-6,'Uz':1e-6,'p_rgh':1e-5,'T':1e-6,'k':1e-6,'epsilon':1e-6}


def convergence(log):
    blocks=re.findall(r'^Time = (\d+)\s*$(.*?)(?=^Time = |\Z)',log,re.M|re.S)
    if not blocks:raise ValueError('CFD solver has no iteration records')
    iteration,block=blocks[-1]
    residuals={}
    for key,value in re.findall(r'Solving for (\w+), Initial residual = ([^,]+)',block):
        # SIMPLE checks the first solve, not the smaller final pressure correction.
        residuals.setdefault(key,float(value))
    passed='SIMPLE solution converged' in log and all(np.isfinite(residuals.get(k,np.inf)) and residuals.get(k,np.inf)<v for k,v in LIMITS.items())
    return dict(accepted=passed,iteration=int(iteration),residuals=residuals,limits=LIMITS)


def rescale_field(text,factor):
    number=r'[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?'
    scale=lambda s:re.sub(number,lambda m:f'{float(m.group())*factor:.12g}',s)
    text=re.sub(r'((?:internalField|value)\s+uniform\s+)([^;]+)(;)',lambda m:m[1]+scale(m[2])+m[3],text)
    return re.sub(r'((?:internalField|value)\s+nonuniform\s+List<\w+>\s+\d+\s*\n\(\n)(.*?)(\n\)\s*;)',
                  lambda m:m[1]+scale(m[2])+m[3],text,flags=re.S)


def prepare(source,checkpoint,target,*,subset,flow_factor=1.,momentum_relaxation=.15):
    if target.exists():raise ValueError(f'Case already exists: {target}; use resume instead of overwriting')
    target.mkdir(parents=True)
    for sub in ['constant','system']:shutil.copytree(source/sub,target/sub)
    # Standard k-epsilon baseline: retain Boussinesq momentum buoyancy, but do
    # not add the optional stiff buoyancyTurbSource production correction.
    (target/'constant/fvOptions').write_text(header('fvOptions')+'buoyancyProduction { type buoyancyTurbSource; active no; selectionMode all; beta 0.0034; }\n')
    shutil.copytree(source/str(checkpoint),target/'0')
    # A copied checkpoint is only an initial guess, not the new case's clock.
    shutil.rmtree(target/'0/uniform',ignore_errors=True)
    for name in ['case.json','surface.json','mesh.msh']:
        if (source/name).exists():shutil.copy2(source/name,target/name)
    (target/'system/controlDict').write_text(header('controlDict')+'''application buoyantBoussinesqSimpleFoam;
startFrom startTime; startTime 0; stopAt endTime; endTime 8000; deltaT 1;
writeControl timeStep; writeInterval 250; purgeWrite 0; writeFormat ascii;
writePrecision 12; runTimeModifiable true;
''')
    (target/'system/fvSolution').write_text(header('fvSolution')+f'''solvers {{
p_rgh {{ solver GAMG; tolerance 1e-8; relTol 0; maxIter 1000; smoother DICGaussSeidel; nCellsInCoarsestLevel 40; nPreSweeps 1; nPostSweeps 2; }}
"(U|T|k|epsilon)" {{ solver smoothSolver; smoother symGaussSeidel; tolerance 1e-8; relTol 0; }}
}}
SIMPLE {{ nNonOrthogonalCorrectors 0; pRefPoint (1 1 1); pRefValue 0;
residualControl {{ p_rgh 1e-5; U 1e-6; T 1e-6; k 1e-6; epsilon 1e-6; }} }}
relaxationFactors {{ fields {{ p_rgh 1; }} equations {{ U {momentum_relaxation}; T 0.3; k 0.3; epsilon 0.3; }} }}
''')
    (target/'system/fvSchemes').write_text(header('fvSchemes')+'''ddtSchemes { default steadyState; }
gradSchemes { default Gauss linear; }
divSchemes { default none; div(phi,U) bounded Gauss upwind; div(phi,k) bounded Gauss upwind; div(phi,epsilon) bounded Gauss upwind; div(phi,T) bounded Gauss upwind; div((nuEff*dev2(T(grad(U))))) Gauss linear; }
laplacianSchemes { default Gauss linear uncorrected; }
interpolationSchemes { default linear; } snGradSchemes { default uncorrected; }
wallDist { method meshWave; } fluxRequired { default no; p_rgh; }
''')
    if subset:
        (target/'system/topoSetDict').write_text(header('topoSetDict')+'actions ( { name connected; type cellSet; action new; source regionToCell; insidePoints ((1 1 1)); } );\n')
        docker(target,'topoSet > log.topoSet 2>&1 && subsetMesh connected -overwrite -patch walls > log.subsetMesh 2>&1')
    for name,power in [('U',1),('phi',1),('k',2),('epsilon',3),('nut',1)]:
        f=target/'0'/name
        if f.exists():f.write_text(rescale_field(f.read_text(),flow_factor**power))
    (target/'operating-point.json').write_text(json.dumps(dict(source=str(source),checkpoint=str(checkpoint),
        source_is_initial_guess_only=True,flow_factor=flow_factor,momentum_relaxation=momentum_relaxation,
        momentum_buoyancy=True,optional_turbulence_buoyancy_production=False,
        connected_subset=subset),indent=2)+'\n')
    docker(target,'checkMesh -allTopology -allGeometry > log.checkMesh 2>&1')
    if 'Mesh OK.' not in (target/'log.checkMesh').read_text():raise ValueError('Connected mesh failed quality check')


def solve(path,resume=False):
    if resume:
        f=path/'system/controlDict';s=f.read_text().replace('startFrom startTime;','startFrom latestTime;');f.write_text(s)
        previous=path/'log.simpleFoam'
        if previous.exists():shutil.copy2(previous,path/'log.previous')
        command='mpirun --allow-run-as-root --bind-to core -np 2 buoyantBoussinesqSimpleFoam -parallel > log.simpleFoam 2>&1'
    else:
        command='decomposePar -force -time 0 > log.decomposePar 2>&1 && mpirun --allow-run-as-root --bind-to core -np 2 buoyantBoussinesqSimpleFoam -parallel > log.simpleFoam 2>&1'
    docker(path,command)
    proof=convergence((path/'log.simpleFoam').read_text())
    if not proof['accepted']:raise ValueError(f'CFD not converged: {proof}')
    reconstruct(path,proof['iteration'])
    return proof


def reconstruct(path,iteration):
    docker(path,f'reconstructPar -time {iteration} > log.reconstructPar 2>&1 && postProcess -func writeCellCentres -time {iteration} > log.centres 2>&1 && postProcess -func writeCellVolumes -time {iteration} > log.volumes 2>&1')


def restore(full,active):
    """Exact geometric remapping: no pointwise velocity interpolation."""
    dc,cell=cKDTree(full['centres']).query(active['centres'])
    df,face=cKDTree(full['face_centres']).query(active['face_centres'])
    if max(dc.max(),df.max())>1e-7 or len(np.unique(cell))!=len(cell) or len(np.unique(face))!=len(face):
        raise ValueError('Connected mesh does not map exactly to the full mesh')
    m={**full,'velocity':np.zeros_like(full['velocity']),'nut':np.zeros_like(full['nut']),
       'flux':np.zeros_like(full['flux']),'temperature':full['temperature'].copy()}
    for name in ['velocity','nut','temperature']:m[name][cell]=active[name]
    dot=np.sum(full['area_vectors'][face]*active['area_vectors'],axis=1)
    m['flux'][face]=active['flux']*np.sign(dot)
    omitted=np.ones(len(full['volumes']),dtype=bool);omitted[cell]=False
    if not np.isin(room_ids(full['centres'][omitted]),[1,3]).all():
        raise ValueError('Only the documented sealed kitchen and bedroom may be omitted from the flow solve')
    return m,int(omitted.sum())


def reference_geometry(source):
    """Full mesh and prescribed boundaries; no failed CFD checkpoint required."""
    docker(source,'postProcess -func writeCellCentres -time 0 > log.centres0 2>&1 && postProcess -func writeCellVolumes -time 0 > log.volumes0 2>&1')
    m=mesh_arrays(source);n=int(m['owners'].max())+1
    for key,name,vector in [('centres','C',True),('volumes','V',False),('temperature','T',False)]:
        m[key]=values(clean((source/'0'/name).read_text()).split('internalField',1)[1],n,vector)
    m.update(velocity=np.zeros((n,3)),nut=np.zeros(n),flux=np.zeros(len(m['owners'])))
    record=json.loads((source/'case.json').read_text())
    for vent,q in zip(record['vents'],record['flows_actual_m3_s']):
        start,count=m['patches'][vent['name']]
        area=np.linalg.norm(m['area_vectors'][start:start+count],axis=1)
        m['flux'][start:start+count]=q*area/area.sum()*(-1 if vent['supply'] else 1)
    return m


def export(cases,source=CASE,output=ROOT/'artifacts/twinhouse-flow-bank',*,unsteady=False):
    full=reference_geometry(source);output.mkdir(parents=True,exist_ok=True)
    original=json.loads((source/'case.json').read_text())
    start,count=full['patches']['supply_living']
    living_standard=-float(full['flux'][start:start+count].sum())*original['density_kg_m3']/1.204*3600
    base_inflow=sum(-float(full['flux'][start:start+count].sum()) for name,(start,count) in full['patches'].items() if name.startswith('supply'))
    records=[]
    for factor,path in sorted(cases):
        if unsteady:
            from .twinhouse_unsteady import validate
            previous=json.loads((path/'mean-validation.json').read_text())
            proof,active=validate(Path(previous['coarse_path']),path)
            log_name='log.pimpleFoam'
        else:
            proof=convergence((path/'log.simpleFoam').read_text())
            if not proof['accepted']:raise ValueError(f'Refusing unconverged CFD: {path}')
            reconstruct(path,proof['iteration']);active=flow_data(path,proof['iteration'])
            log_name='log.simpleFoam'
        m,closed=restore(full,active)
        n=len(m['volumes']);ni=len(m['neighbours'])
        divergence=np.bincount(m['owners'],weights=m['flux'],minlength=n)-np.bincount(m['neighbours'],weights=m['flux'][:ni],minlength=n)
        boundary={k:float(m['flux'][start:start+count].sum()) for k,(start,count) in m['patches'].items()}
        inflow=sum(-v for v in boundary.values() if v<0)
        if not np.isclose(inflow/base_inflow,factor,rtol=1e-6):
            raise ValueError('Declared operating factor does not match the actual CFD boundary flow')
        imbalance=abs(sum(boundary.values()))/inflow
        if imbalance>1e-6 or abs(divergence).sum()>1e-6:
            raise ValueError('CFD mass balance does not meet bank acceptance criteria')
        name=f'flow-{factor:g}.npz'
        np.savez_compressed(output/name,**{k:v for k,v in m.items() if k!='patches'},patches_json=json.dumps(m['patches']))
        records.append(dict(flow_factor=factor,file=name,sha256=hashlib.sha256((output/name).read_bytes()).hexdigest(),
            path=str(path),**proof,connected_cells=len(active['volumes']),analytic_closed_cells=closed,
            relative_global_imbalance=imbalance,sum_absolute_cell_divergence_m3_s=float(abs(divergence).sum()),
            boundary_flux_m3_s=boundary,configuration=(path/'system/fvSolution').read_text(),
            physical_configuration={name:(path/'constant'/name).read_text() for name in ['transportProperties','turbulenceProperties','fvOptions','g']},
            log_sha256=hashlib.sha256((path/log_name).read_bytes()).hexdigest()))
    manifest=dict(accepted=True,kind='time-checked finite-window mean buoyant URANS' if unsteady else 'steady buoyant RANS operating points',cases=records,
                  reference_living_standard_m3_h=living_standard,
                  full_cells=len(full['volumes']),geometry=json.loads((source/'case.json').read_text())['geometry'],
                  original_case=original,
                  method='Connected region with one pressure gauge; analytically stationary sealed cavities mapped back to the original mesh.',
                  spatial_mesh_independence_established=False,
                  momentum_buoyancy=True,optional_turbulence_buoyancy_production=False,
                  source_mesh_sha256=hashlib.sha256((source/'mesh.msh').read_bytes()).hexdigest())
    (output/'manifest.json').write_text(json.dumps(manifest,indent=2,ensure_ascii=False)+'\n')
    return manifest


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    sub=parser.add_subparsers(dest='action',required=True)
    p=sub.add_parser('init');p.add_argument('case',type=Path);p.add_argument('--scale',type=float,default=1.)
    p=sub.add_parser('prepare');p.add_argument('source',type=Path);p.add_argument('checkpoint');p.add_argument('target',type=Path)
    p.add_argument('--subset',action='store_true');p.add_argument('--factor',type=float,default=1.)
    p.add_argument('--relaxation',type=float,default=.15)
    p=sub.add_parser('solve');p.add_argument('case',type=Path);p.add_argument('--resume',action='store_true')
    p=sub.add_parser('export');p.add_argument('--case',action='append',nargs=2,metavar=('FACTOR','PATH'),required=True)
    p.add_argument('--source',type=Path,default=CASE)
    p.add_argument('--unsteady',action='store_true',help='Validate coarse/fine mean pairs; case path is the fine calculation')
    args=parser.parse_args()
    if args.action=='init':
        if args.case.exists():raise ValueError('Refusing to overwrite an existing CFD case')
        setup(args.case,args.scale);initialize_mesh(args.case)
    elif args.action=='prepare':prepare(args.source,args.checkpoint,args.target,subset=args.subset,flow_factor=args.factor,momentum_relaxation=args.relaxation)
    elif args.action=='solve':print(json.dumps(solve(args.case,args.resume),indent=2))
    else:print(json.dumps(export([(float(q),Path(p)) for q,p in args.case],args.source,unsteady=args.unsteady),indent=2))
