"""A 3-D, explicitly approximate MINIBAT isothermal RANS baseline.

Measured velocities are used only for evaluation, never inlet fitting. Missing
apparatus dimensions and inlet turbulence are recorded in case.json and reports.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import subprocess

import gmsh
import numpy as np

from .cfd import ROOT, IMAGE, header, solved_time, clean, values

DATA = ROOT/'data/minibat/measurements.json'
ASSUMPTIONS = [
    'Outlet position is not dimensioned in the sources: assume x=1.55 m, y=3.10 m at floor, following the drawing (the paper wall name is inconsistent).',
    'Extraction box is 0.20 x 0.25 x 0.10 m; pressure boundary on its rectangular end. The 0.08 m outlet duct is omitted.',
    'Nozzle exterior: 0.24 m diameter cylinder, 0.10 m cone, 0.12 m diameter tip; upstream elbow and internal conditioning device omitted.',
    'Localized rear shield: published height 1 m; assumed width 0.60 m, thickness 0.01 m, y=0.18..0.19 m. Width is not dimensioned.',
    'Uniform inlet 1.67 m/s; turbulence intensity 10% (published bound <10%, not a measured exact value), length scale 0.07D is a modelling choice.',
    'Steady isothermal standard k-epsilon with wall functions and first-order upwind convection (numerically diffusive); no heat, CO2, or transient validation. No measurements fitted.',
]


def measurements():
    data=json.loads(DATA.read_text())
    samples=[{**s,'plane':p['id']} for p in data['planes'] for s in p['samples'] if s['eligible']]
    return data,samples


def mesh(path,level):
    """CAD-conforming tetrahedra with three active spatial directions."""
    scale={'coarse':1.,'fine':.75}[level]
    gmsh.initialize()
    try:
        gmsh.option.setNumber('General.NumThreads',2)
        gmsh.model.add('minibat')
        o=gmsh.model.occ
        room=o.addBox(0,0,0,3.1,3.1,2.5)
        plenum=o.addBox(1.45,3.1,0,.2,.25,.1)
        volume=o.fuse([(3,room)],[(3,plenum)])[0]
        shield=o.addBox(1.25,.18,1.5,.6,.01,1.)
        barrel=o.addCylinder(1.55,.19,2.32,0,.2,0,.12)
        cone=o.addCone(1.55,.39,2.32,0,.1,0,.12,.06)
        tip=o.addCylinder(1.55,.49,2.32,0,.08,0,.06)
        solids=o.fuse([(3,shield)],[(3,barrel),(3,cone),(3,tip)])[0]
        fluid=o.cut(volume,solids)[0]
        o.synchronize()
        if len(fluid)!=1: raise ValueError('Expected one connected fluid volume')
        inlet,outlet,walls=[],[],[]
        for dim,tag in gmsh.model.getBoundary(fluid,oriented=False):
            x,y,z=o.getCenterOfMass(dim,tag)
            if abs(y-.57)<1e-7 and abs(x-1.55)<1e-7 and abs(z-2.32)<1e-7: inlet.append(tag)
            elif abs(y-3.35)<1e-7: outlet.append(tag)
            else: walls.append(tag)
        if len(inlet)!=1 or len(outlet)!=1: raise ValueError('Inlet/outlet surface identification failed')
        for name,tags in [('inlet',inlet),('outlet',outlet),('walls',walls)]:
            gmsh.model.addPhysicalGroup(2,tags,name=name)
        gmsh.model.addPhysicalGroup(3,[fluid[0][1]],name='air')
        f=gmsh.model.mesh.field
        jet=f.add('Box')
        for key,value in dict(VIn=.045*scale,VOut=.19*scale,XMin=1.1,XMax=2.,YMin=.48,YMax=2.75,ZMin=1.95,ZMax=2.5,Thickness=.15).items():
            f.setNumber(jet,key,value)
        distance=f.add('Distance'); f.setNumbers(distance,'SurfacesList',inlet);f.setNumber(distance,'Sampling',50)
        near=f.add('Threshold');f.setNumber(near,'InField',distance)
        for key,value in dict(SizeMin=.012*scale,SizeMax=.19*scale,DistMin=.06,DistMax=.40).items(): f.setNumber(near,key,value)
        # Resolve the thin shield edges: otherwise coarse adjacent tetrahedra
        # create severely non-orthogonal/poor-gradient cells at that obstacle.
        edges=[tag for dim,tag in gmsh.model.getEntities(1)
               if .175 <= o.getCenterOfMass(dim,tag)[1] <= .195]
        shield_distance=f.add('Distance');f.setNumbers(shield_distance,'CurvesList',edges);f.setNumber(shield_distance,'Sampling',100)
        shield_size=f.add('Threshold');f.setNumber(shield_size,'InField',shield_distance)
        for key,value in dict(SizeMin=.01*scale,SizeMax=.19*scale,DistMin=.02,DistMax=.18).items(): f.setNumber(shield_size,key,value)
        combined=f.add('Min');f.setNumbers(combined,'FieldsList',[jet,near,shield_size]);f.setAsBackgroundMesh(combined)
        for key,value in [('Mesh.MeshSizeFromPoints',0),('Mesh.MeshSizeFromCurvature',0),('Mesh.MeshSizeExtendFromBoundary',0),('Mesh.MshFileVersion',2.2),('Mesh.Binary',0),('Mesh.Optimize',1)]:
            gmsh.option.setNumber(key,value)
        gmsh.model.mesh.generate(3)
        gmsh.model.mesh.optimize('Netgen')
        gmsh.write(str(path/'mesh.msh'))
        types,tags,_=gmsh.model.mesh.getElements(3)
        count=sum(map(len,tags))
        return {'cells':count,'mesh_scale':scale,'inlet_cad_area_m2':o.getMass(2,inlet[0]),'fluid_volume_m3':o.getMass(3,fluid[0][1])}
    finally: gmsh.finalize()


def setup(path,level):
    path.mkdir(parents=True,exist_ok=True)
    for name in ('0','constant','system'): (path/name).mkdir(exist_ok=True)
    geometry=mesh(path,level)
    data,samples=measurements()
    k=1.5*(.1*1.67)**2
    epsilon=.09**.75*k**1.5/(.07*.12)
    def put(name,text,kind='dictionary'): (path/name).write_text(header(Path(name).name,kind)+text)
    put('constant/transportProperties',f'transportModel Newtonian;\nnu [0 2 -1 0 0 0 0] {data["kinematic_viscosity_m2_s"]};\n')
    put('constant/turbulenceProperties','simulationType RAS;\nRAS { RASModel kEpsilon; turbulence on; printCoeffs on; }\n')
    for name,dimensions,initial,ib,ob,wb,kind in [
        ('U','[0 1 -1 0 0 0 0]','(0 0 0)','type fixedValue; value uniform (0 1.67 0);','type pressureInletOutletVelocity; value uniform (0 0 0);','type noSlip;','volVectorField'),
        ('p','[0 2 -2 0 0 0 0]','0','type zeroGradient;','type fixedValue; value uniform 0;','type zeroGradient;','volScalarField'),
        ('k','[0 2 -2 0 0 0 0]',str(k),f'type fixedValue; value uniform {k};',f'type inletOutlet; inletValue uniform {k}; value uniform {k};',f'type kqRWallFunction; value uniform {k};','volScalarField'),
        ('epsilon','[0 2 -3 0 0 0 0]',str(epsilon),f'type fixedValue; value uniform {epsilon};',f'type inletOutlet; inletValue uniform {epsilon}; value uniform {epsilon};',f'type epsilonWallFunction; value uniform {epsilon};','volScalarField'),
        ('nut','[0 2 -1 0 0 0 0]','0','type calculated; value uniform 0;','type calculated; value uniform 0;','type nutkWallFunction; value uniform 0;','volScalarField'),
    ]:
        put('0/'+name,f'dimensions {dimensions};\ninternalField uniform {initial};\nboundaryField {{ inlet {{ {ib} }} outlet {{ {ob} }} walls {{ {wb} }} }}\n',kind)
    put('system/controlDict','application simpleFoam; startFrom startTime; startTime 0; stopAt endTime; endTime 6000; deltaT 1; writeControl timeStep; writeInterval 1000; purgeWrite 1; writeFormat ascii; writePrecision 12; runTimeModifiable false;\n')
    put('system/decomposeParDict','numberOfSubdomains 2; method scotch;\n')
    put('system/fvSchemes','''ddtSchemes { default steadyState; }
gradSchemes { default cellLimited Gauss linear 1; }
divSchemes { default none; div(phi,U) bounded Gauss upwind; div(phi,k) bounded Gauss upwind; div(phi,epsilon) bounded Gauss upwind; div((nuEff*dev2(T(grad(U))))) Gauss linear; }
laplacianSchemes { default Gauss linear limited 0.5; }
interpolationSchemes { default linear; }
snGradSchemes { default limited 0.5; }
wallDist { method meshWave; }
fluxRequired { default no; p; }
''')
    put('system/fvSolution','''solvers
{
 p { solver GAMG; tolerance 1e-8; relTol 0; smoother GaussSeidel; }
 "(U|k|epsilon)" { solver smoothSolver; smoother symGaussSeidel; tolerance 1e-8; relTol 0; }
}
SIMPLE { nNonOrthogonalCorrectors 1; consistent no; residualControl { p 1e-5; U 1e-6; k 1e-6; epsilon 1e-6; } }
relaxationFactors { fields { p 0.3; } equations { U 0.4; k 0.4; epsilon 0.4; } }
''')
    points='\n'.join('('+ ' '.join(map(str,s['position'])) +')' for s in samples)
    put('system/sample',f'''type sets;
libs (sampling);
interpolationScheme cellPoint;
setFormat raw;
fields (U);
sets {{ measurements {{ type cloud; axis xyz; points (\n{points}\n); }} }}
''')
    record={'mesh':level,'image':IMAGE,'geometry':geometry,'dimensions':3,
            'inlet_center_m':[1.55,.57,2.32],'inlet_diameter_m':.12,'inlet_velocity_m_s':1.67,
            'turbulence_intensity_assumed':.1,'length_scale_assumed_m':.0084,'assumptions':ASSUMPTIONS,
            'measurement_dataset':data['doi'],'fit_measurements':False}
    (path/'case.json').write_text(json.dumps(record,indent=2)+'\n')
    return record


def docker(path,command):
    subprocess.run(['docker','run','--rm','--cpus','2','--memory','2g','--network','none',
                    '--mount',f'type=bind,src={path.resolve()},dst=/case','-w','/case',IMAGE,'bash','-lc',
                    'cd /case && '+command],check=True)


def solve(path):
    docker(path,'gmshToFoam mesh.msh > log.gmshToFoam 2>&1')
    boundary=path/'constant/polyMesh/boundary'
    text=boundary.read_text()
    text,n=re.subn(r'(\bwalls\s*\{\s*type\s+)patch;',r'\1wall;',text)
    if n!=1: raise ValueError('Expected walls patch')
    boundary.write_text(text)
    docker(path,'checkMesh > log.checkMesh 2>&1 && checkMesh -allTopology -allGeometry > log.checkMesh.extended 2>&1')
    for log in ('log.checkMesh','log.checkMesh.extended'):
        if 'Mesh OK.' not in (path/log).read_text(): raise ValueError(f'Mesh failed {log}')
    run_solver(path)


def run_solver(path):
    docker(path,'decomposePar -force > log.decomposePar 2>&1 && mpirun --allow-run-as-root -np 2 simpleFoam -parallel > log.simpleFoam 2>&1')
    log=(path/'log.simpleFoam').read_text()
    if 'SIMPLE solution converged' not in log: raise ValueError('3D CFD did not converge; inspect log.simpleFoam')
    iteration=int(re.findall(r'^Time = (\d+)\s*$',log,re.M)[-1])
    docker(path,f'reconstructPar -time {iteration} > log.reconstructPar 2>&1')


def metrics(observed,predicted):
    difference=predicted-observed
    return {'n':len(observed),'vector_rmse_m_s':float(np.sqrt(np.mean(np.sum(difference**2,axis=1)))),
            'component_rmse_m_s':np.sqrt(np.mean(difference**2,axis=0)).tolist(),
            'speed_rmse_m_s':float(np.sqrt(np.mean((np.linalg.norm(predicted,axis=1)-np.linalg.norm(observed,axis=1))**2))),
            'vector_nrmse_inlet':float(np.sqrt(np.mean(np.sum(difference**2,axis=1)))/1.67)}


def compare(path,checkpoint=None):
    if checkpoint is None:
        latest=solved_time(path)
    else:
        # Diagnostic export is explicit and never upgrades an unconverged run.
        logged=re.findall(r'^Time = (\d+)\s*$',(path/'log.simpleFoam').read_text(),re.M)
        if str(checkpoint) not in logged: raise ValueError('Checkpoint is not from the current solver log')
        if any(not (path/processor/str(checkpoint)/'U').is_file() for processor in ('processor0','processor1')):
            raise ValueError('Incomplete parallel checkpoint')
        docker(path,f'reconstructPar -time {int(checkpoint)} > log.reconstruct-diagnostic 2>&1')
        latest=path/str(checkpoint)
    docker(path,f"postProcess -func sample -fields '(U)' -time {latest.name} > log.sample 2>&1 && postProcess -func writeCellCentres -time {latest.name} > log.centres 2>&1")
    samplefile=path/'postProcessing/sample'/latest.name/'measurements_U.xy'
    sampled=np.loadtxt(samplefile)
    data,samples=measurements()
    positions=np.array([s['position'] for s in samples])
    if sampled.shape!=(len(samples),6) or not np.allclose(sampled[:,:3],positions,atol=1e-7):
        raise ValueError('Sampling dropped, reordered, or changed measurement coordinates')
    predicted=sampled[:,3:6]
    observed=np.array([s['velocity'] for s in samples])
    if not np.isfinite(predicted).all(): raise ValueError('Nonfinite sampled velocity')
    record=json.loads((path/'case.json').read_text())
    field=clean((latest/'phi').read_text())
    boundary=clean((path/'constant/polyMesh/boundary').read_text())
    flux={}
    for patch in ('inlet','outlet'):
        count=int(re.search(r'\b'+patch+r'\s*\{[^}]*nFaces\s+(\d+)',boundary).group(1))
        block=re.search(r'\b'+patch+r'\s*\{([^}]*)\}',field).group(1)
        flux[patch]=float(values(block,count).sum())
    imbalance=abs(flux['inlet']+flux['outlet'])/abs(flux['inlet'])
    if imbalance>1e-4: raise ValueError(f'Unbalanced flow: {imbalance}')
    result={'title':'MINIBAT 3D isothermal baseline vs measurements',
            'status':'approximate_geometry_baseline' if checkpoint is None else 'unconverged_diagnostic',
            'case':record,'iteration':int(latest.name),'converged':checkpoint is None,'flux_m3_s':flux,'relative_flux_imbalance':imbalance,
            'metrics':metrics(observed,predicted),'source_rows':sum(p['rows'] for p in data['planes']),
            'excluded_rows':sum(p['rows'] for p in data['planes'])-len(samples),
            'measurement_uncertainty_m_s':.05,'eligibility':data['eligibility'],
            'planes':[],'dataset':data['dataset'],'license':data['license'],
            'validation_claim':('Numerical convergence and quantitative comparison, NOT established physical accuracy or grid independence.' if checkpoint is None else 'UNCONVERGED diagnostic checkpoint. All comparison metrics are provisional. NOT validated.')}
    extended=(path/'log.checkMesh.extended').read_text()
    result['mesh_diagnostics']={'standard_check_passed':True,
                              'extended_messages':[line.strip() for line in extended.splitlines() if '***' in line or 'Failed ' in line],
                              'max_nonorthogonality_deg':float(re.search(r'non-orthogonality Max:\s*(\S+)',extended).group(1))}
    for plane in data['planes']:
        mask=np.array([s['plane']==plane['id'] for s in samples])
        result['planes'].append({'id':plane['id'],'metrics':metrics(observed[mask],predicted[mask]),
                                'source_rows':plane['rows'],'excluded_rows':plane['rows']-int(mask.sum())})
    result['samples']=[{'plane':s['plane'],'row':s['row'],'position':s['position'],'observed':s['velocity'],'predicted':p.tolist()} for s,p in zip(samples,predicted)]
    velocity_text=clean((latest/'U').read_text()).split('internalField',1)[1]
    count=int(re.search(r'nonuniform\s+List<vector>\s+(\d+)',velocity_text).group(1))
    centres=values(clean((latest/'C').read_text()).split('internalField',1)[1],count,True)
    velocity=values(velocity_text,count,True)
    stride=max(1,math.ceil(count/4000))
    result['field']={'total_cells':count,'display_stride':stride,
                     'positions':centres[::stride].round(5).tolist(),
                     'velocity':velocity[::stride].round(5).tolist()}
    suffix='' if checkpoint is None else '-diagnostic'
    destination=ROOT/'artifacts'/f'minibat-{record["mesh"]}{suffix}.json'
    destination.parent.mkdir(parents=True,exist_ok=True)
    result['plot_url']=f'/minibat-{record["mesh"]}{suffix}.png'
    destination.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    plot(result,destination.with_suffix('.png'))
    print(json.dumps({k:result[k] for k in ('iteration','metrics','relative_flux_imbalance')},indent=2))
    return result


def plot(result,path):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    figure,axes=plt.subplots(1,3,figsize=(12,4.1),layout='constrained')
    for component,ax in enumerate(axes):
        for plane in result['planes']:
            samples=[s for s in result['samples'] if s['plane']==plane['id']]
            ax.scatter([s['observed'][component] for s in samples],[s['predicted'][component] for s in samples],s=7,alpha=.45,label=plane['id'])
        low,high=ax.get_xlim(); bottom,top=ax.get_ylim(); limits=(min(low,bottom),max(high,top))
        ax.plot(limits,limits,color='#444',lw=1);ax.set_xlim(limits);ax.set_ylim(limits)
        ax.set_title(f'{"xyz"[component]} velocity: RMSE {result["metrics"]["component_rmse_m_s"][component]:.3f} m/s')
        ax.set_xlabel('Measured (m/s)');ax.set_ylabel('CFD (m/s)');ax.grid(alpha=.2)
    axes[0].legend(fontsize=8)
    status='approximate geometry' if result['converged'] else 'UNCONVERGED / provisional comparison'
    figure.suptitle(f'MINIBAT 3D / {result["case"]["mesh"]} / {result["metrics"]["n"]} points / {status}',fontsize=12)
    figure.savefig(path,dpi=170);plt.close(figure)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--mesh',choices=['coarse','fine'],default='coarse')
    parser.add_argument('--compare-only',action='store_true')
    parser.add_argument('--mesh-only',action='store_true')
    parser.add_argument('--checkpoint',type=int,help='Explicit unconverged diagnostic export; requires --compare-only')
    args=parser.parse_args()
    if args.checkpoint is not None and (args.checkpoint<1 or not args.compare_only):
        parser.error('--checkpoint requires a positive iteration and --compare-only')
    path=ROOT/'runs'/f'minibat-isothermal-{args.mesh}'
    if not args.compare_only:
        setup(path,args.mesh)
        if args.mesh_only: return
        solve(path)
    compare(path,args.checkpoint)


if __name__=='__main__': main()
