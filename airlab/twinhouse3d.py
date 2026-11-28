"""Whole occupied-house buoyant 3D RANS and passive CO2: a diagnostic baseline.

Plan dimensions define the rooms; schematic vent/sensor coordinates and an
wall-temperature proxies are assumptions, not measured 3D ground truth.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import subprocess

import gmsh
import numpy as np
from scipy import sparse
from scipy.sparse.linalg import factorized
from scipy.spatial import cKDTree

from .cfd import ROOT, IMAGE, header, clean, values, body, list_data
from .twinhouse import aligned_data, select_events, CHANNELS, observed
from scripts.prepare_twinhouse_data import CET, RAW, read_sheet

CASE = ROOT/'runs/twinhouse3d'
W = 9.36
FLOOR = 2.91
ROOMS = [
    dict(id='living',label='거실',bounds=[0,0,0,5.205,6.465,2.6]),
    dict(id='kitchen',label='주방',bounds=[0,6.735,0,2.835,9.36,2.6]),
    dict(id='doorway',label='현관',bounds=[2.98,6.735,0,5.205,9.36,2.6]),
    dict(id='sleeping',label='침실',bounds=[5.475,6.48,0,9.36,9.36,2.6]),
    dict(id='hall',label='복도',bounds=[5.475,3.025,0,7.125,6.335,2.6]),
    dict(id='bath',label='욕실',bounds=[7.27,3.025,0,9.36,6.335,2.6]),
    dict(id='dining',label='식당',bounds=[5.475,0,0,9.36,2.88,2.6]),
    dict(id='child1',label='상층 방 1',bounds=[0,0,FLOOR,5.235,9.36,5.82]),
    dict(id='child2',label='상층 방 2',bounds=[5.445,0,FLOOR,9.36,9.36,5.82]),
    dict(id='stairs',label='계단실',bounds=[2.325,4.92,FLOOR,5.235,9.36,5.82]),
]
# Figure 37 locations digitized approximately; outlet size/direction assumed.
# Vent faces are 0.20 m squares; attic terminals are below its sloped roof.
VENTS = [
    dict(name='supply_living',point=[0,6.05,2.20],axis=0,side=-1,key='o5_Vent_living_SUA_VFR',supply=True),
    dict(name='extract_bath',point=[W,3.55,2.20],axis=0,side=1,key='o5_Vent_bath_EHA_VFR',supply=False),
    dict(name='extract_dining',point=[W,.65,2.20],axis=0,side=1,key='o5_Vent_dining_EHA_VFR',supply=False),
    dict(name='supply_child1',point=[5.235,3.25,FLOOR+1.80],axis=0,side=1,key='o5_Vent_child1_SUA_VFR',supply=True),
    dict(name='supply_child2',point=[5.445,3.25,FLOOR+1.80],axis=0,side=-1,key='o5_Vent_child2_SUA_VFR',supply=True),
    dict(name='extract_child1',point=[2.115,7.0,FLOOR+1.4],axis=0,side=1,key='o5_Vent_child1_EHA_VFR',supply=False),
    dict(name='extract_child2',point=[W,7.0,FLOOR+1.4],axis=0,side=1,key='o5_Vent_child2_EHA_VFR',supply=False),
]
SENSORS = [[1.3,4.65,.1],[1.3,4.65,1.1],[6.0,1.15,1.1],[.65,7.3,1.1],[3.15,3.5,FLOOR+1.1]]
ASSUMPTIONS = [
    'Occupied ground floor and attic only; the thermally separated basement is outside the air domain.',
    'Plan room/wall dimensions and 2.60 m ground height; attic floor at 2.91 m, ridge 2.91 m above it and 30-degree slopes. Geometric volume is reported, not fitted to Table 12.',
    'Stair treads/handrails, furniture, ducts, columns and door leaves omitted. Open trapdoor 0.57 x 1.39 m connects floors through the slab.',
    'Sleeping door and the selected closed kitchen door treated as sealed: the documented approximately 2 mm bottom gaps are not resolved. Their air volumes are retained as closed cavities.',
    'Vent centres and sensor horizontal locations digitized approximately from schematic Figure 37; 0.20 m square vent faces and uniform wall-normal jets are assumed. These are not surveyed coordinates.',
    'Steady Boussinesq buoyant k-epsilon RANS with measured cold supply temperatures. Wall temperatures are held at initial room air temperatures as a proxy: full surface temperatures/heat transfer are not measured. Outdoor wind, envelope infiltration and explicit heaters omitted.',
    'Time-mean measured mechanical flows prescribed. The small total imbalance is removed by proportional exhaust scaling and disclosed; this is not a prediction of ventilation rate.',
    'Initial CO2 is piecewise uniform from only the first measured samples; unmeasured connected rooms use living mean, Child2/stairs use Child1, sleeping uses supply. Initial 3D field is not measured.',
    'No tracer injection is reconstructed. Dosing-off plus 30 minute wait is a proxy, not a verified source history. The first existing holdout event is fixed before 3D error evaluation.',
    'Passive scalar uses conservative 3D finite volumes on the RANS mesh, upwind advection and positive two-point diffusion, turbulent Schmidt number 0.7 and assumed molecular diffusivity 1.6e-5 m2/s.',
    '10-minute published observations treated as timestamp samples. No unsupported timing correction or fitted interzone coefficients are used.',
]


def event():
    events,_=select_events(aligned_data())
    return next(e for e in events if e['split']=='holdout')


def mesh(path,scale=1.):
    gmsh.initialize()
    try:
        gmsh.option.setNumber('General.NumThreads',2)
        gmsh.model.add('twinhouse');o=gmsh.model.occ
        def box(x,y,z,dx,dy,dz): return (3,o.addBox(x,y,z,dx,dy,dz))
        ground=box(0,0,0,W,W,2.6)
        # Triangular roof section with positive eave height, extruded in x.
        knee=2.91-W/2*np.tan(np.pi/6)
        yz=[(0,FLOOR),(W,FLOOR),(W,FLOOR+knee),(W/2,FLOOR+2.91),(0,FLOOR+knee)]
        pts=[o.addPoint(0,y,z) for y,z in yz]
        lines=[o.addLine(pts[i],pts[(i+1)%5]) for i in range(5)]
        face=o.addPlaneSurface([o.addCurveLoop(lines)])
        attic=[x for x in o.extrude([(2,face)],W,0,0) if x[0]==3][0]
        trap=box(2.4,5.0,2.6,.57,1.39,FLOOR-2.6)
        fluid=o.fuse([ground],[attic,trap])[0]
        walls=[box(2.835,6.735,0,.145,2.625,2.6),box(5.205,0,0,.27,W,2.6),
               box(0,6.465,0,5.205,.27,2.6),box(5.475,2.88,0,3.885,.145,2.6),
               box(5.475,6.335,0,3.885,.145,2.6),box(7.125,3.025,0,.145,3.31,2.6),
               box(5.235,0,FLOOR,.21,W,3.),box(2.115,4.71,FLOOR,.21,4.65,3.),
               box(2.325,4.71,FLOOR,2.91,.21,3.)]
        # Published 0.935 x 1.95 clear door openings; positions from the plan.
        holes=[box(3.6,6.45,0,.935,.30,1.95),box(5.19,3.25,0,.30,.935,1.95),
               box(6.02,2.87,0,.935,.17,1.95),box(7.11,3.25,0,.18,.935,1.95),
               box(4.0,4.70,FLOOR,.935,.24,1.95),box(5.22,5.1,FLOOR,.24,.935,1.95)]
        if np.all(event()['o5_aroom_kitchen_door_pos']==1): holes.append(box(1.3,6.45,0,.935,.30,1.95))
        cutwalls=o.cut(walls,holes)[0]
        fluid=o.cut(fluid,cutwalls)[0]
        o.synchronize()
        # Partition wall faces with coplanar rectangles for each terminal.
        rectangles=[]
        for v in VENTS:
            x,y,z=v['point'];pts=[o.addPoint(x,yy,zz) for yy,zz in [(y-.1,z-.1),(y+.1,z-.1),(y+.1,z+.1),(y-.1,z+.1)]]
            lines=[o.addLine(pts[i],pts[(i+1)%4]) for i in range(4)]
            rectangles.append((2,o.addPlaneSurface([o.addCurveLoop(lines)])))
        fragment=o.fragment(fluid,rectangles)[0];o.synchronize()
        volumes=[t for d,t in fragment if d==3]
        boundary=gmsh.model.getBoundary([(3,t) for t in volumes],combined=True,oriented=False)
        assigned={v['name']:[] for v in VENTS};walls=[]
        for dim,tag in boundary:
            center=np.array(o.getCenterOfMass(dim,tag))
            matches=[v for v in VENTS if np.linalg.norm(center-v['point'])<1e-6 and abs(o.getMass(dim,tag)-.04)<1e-6]
            if len(matches)==1: assigned[matches[0]['name']].append(tag)
            else: walls.append(tag)
        for name,tags in assigned.items():
            if len(tags)!=1: raise ValueError(f'Expected one terminal face: {name}: {tags}')
            gmsh.model.addPhysicalGroup(2,tags,name=name)
        gmsh.model.addPhysicalGroup(2,walls,name='walls')
        gmsh.model.addPhysicalGroup(3,volumes,name='air')
        f=gmsh.model.mesh.field;distance=f.add('Distance')
        f.setNumbers(distance,'SurfacesList',[a[0] for a in assigned.values()]);f.setNumber(distance,'Sampling',40)
        size=f.add('Threshold');f.setNumber(size,'InField',distance)
        for key,value in dict(SizeMin=.065*scale,SizeMax=.48*scale,DistMin=.18,DistMax=1.1).items(): f.setNumber(size,key,value)
        refinements=[size]
        for bounds,spacing in [([2.05,5.5,4.55,4.98,5.5,5.83],.035),([2.2,3.2,4.8,6.6,2.5,3.1],.08)]:
            local=f.add('Box');refinements.append(local)
            for key,value in zip(['XMin','XMax','YMin','YMax','ZMin','ZMax'],bounds):f.setNumber(local,key,value)
            for key,value in dict(VIn=spacing*scale,VOut=.48*scale,Thickness=.2).items():f.setNumber(local,key,value)
        combined=f.add('Min');f.setNumbers(combined,'FieldsList',refinements);f.setAsBackgroundMesh(combined)
        for k,v in [('Mesh.MeshSizeFromPoints',0),('Mesh.MeshSizeExtendFromBoundary',0),('Mesh.MeshSizeFromCurvature',0),('Mesh.MshFileVersion',2.2),('Mesh.Binary',0)]:gmsh.option.setNumber(k,v)
        gmsh.model.mesh.generate(3);gmsh.model.mesh.optimize('Netgen')
        gmsh.write(str(path/'mesh.msh'))
        # Triangulated boundary is also the actual simulation geometry for the viewer.
        node_tags,coords,_=gmsh.model.mesh.getNodes();lookup={int(t):p.tolist() for t,p in zip(node_tags,np.array(coords).reshape(-1,3))}
        surface=[]
        for dim,tag in boundary:
            for typ,tags,nodes in zip(*gmsh.model.mesh.getElements(dim,tag)):
                if typ==2:
                    for tri in np.array(nodes).reshape(-1,3):surface.append([lookup[int(i)] for i in tri])
        (path/'surface.json').write_text(json.dumps(surface,separators=(',',':')))
        return dict(cells=sum(len(t) for t in gmsh.model.mesh.getElements(3)[1]),cad_volume_m3=sum(o.getMass(3,t) for t in volumes),fluid_components=len(volumes),scale=scale,knee_height_m=knee)
    finally:gmsh.finalize()


def docker(path,command):
    subprocess.run(['docker','run','--rm','--cpus','2','--memory','3g','--network','none','--mount',f'type=bind,src={path.resolve()},dst=/case','-w','/case',IMAGE,'bash','-lc','cd /case && '+command],check=True)


def setup(path=CASE,scale=1.):
    for name in ['0','constant','system']: (path/name).mkdir(parents=True,exist_ok=True)
    geometry=mesh(path,scale);e=event()
    temp=np.mean([e[k][0] for k in ['o5_aroom_living_110_AT','o5_aroom_child1_110_AT']])+273.15
    rho=float(e['Pressure_Atmosphere'][0]*100/(287.05*temp))
    flows=np.array([np.mean(e[v['key']])*1.204/rho/3600 for v in VENTS])
    supply=np.array([v['supply'] for v in VENTS]);factor=float(flows[supply].sum()/flows[~supply].sum());flows[~supply]*=factor
    def put(name,text,kind='dictionary'):(path/name).write_text(header(Path(name).name,kind)+text)
    put('constant/transportProperties','transportModel Newtonian;\nnu [0 2 -1 0 0 0 0] 1.5e-5;\nbeta [0 0 0 -1 0 0 0] 0.0034;\nTRef [0 0 0 1 0 0 0] 294.15;\nPr [0 0 0 0 0 0 0] 0.71;\nPrt [0 0 0 0 0 0 0] 0.85;\n')
    put('constant/g','dimensions [0 1 -2 0 0 0 0]; value (0 0 -9.81);','uniformDimensionedVectorField')
    put('constant/turbulenceProperties','simulationType RAS;\nRAS { RASModel kEpsilon; turbulence on; printCoeffs on; }\n')
    put('constant/fvOptions','buoyancyProduction { type buoyancyTurbSource; active yes; selectionMode all; beta 0.0034; }\n')
    props={'U':('[0 1 -1 0 0 0 0]','(0 0 0)','volVectorField'),'p_rgh':('[0 2 -2 0 0 0 0]','0','volScalarField'),
           'k':('[0 2 -2 0 0 0 0]','0.001','volScalarField'),'epsilon':('[0 2 -3 0 0 0 0]','0.001','volScalarField'),'nut':('[0 2 -1 0 0 0 0]','0','volScalarField'),
           'alphat':('[0 2 -1 0 0 0 0]','0','volScalarField')}
    for name,(dimension,initial,kind) in props.items():
        boundaries=[]
        for v,q in zip(VENTS,flows):
            speed=q/.04;vec=[-v['side']*speed if v['supply'] else v['side']*speed,0,0]
            k=1.5*(.1*speed)**2;eps=.09**.75*k**1.5/.014
            if name=='U':bc='type fixedValue; value uniform ('+' '.join(map(str,vec))+');'
            elif name=='p_rgh':bc='type fixedFluxPressure; value uniform 0;'
            elif name in ('k','epsilon'):
                value=k if name=='k' else eps
                bc=f'type fixedValue; value uniform {value};' if v['supply'] else 'type zeroGradient;'
            else:bc='type calculated; value uniform 0;'
            boundaries.append(f"{v['name']} {{ {bc} }}")
        wb={'U':'type noSlip;','p_rgh':'type fixedFluxPressure; value uniform 0;','k':'type kqRWallFunction; value uniform 0.001;','epsilon':'type epsilonWallFunction; value uniform 0.001;','nut':'type nutkWallFunction; value uniform 0;','alphat':'type alphatJayatillekeWallFunction; Prt 0.85; value uniform 0;'}[name]
        put('0/'+name,f'dimensions {dimension}; internalField uniform {initial}; boundaryField {{'+''.join(boundaries)+f'walls {{ {wb} }} }}\n',kind)
    put('system/controlDict','application buoyantBoussinesqSimpleFoam; startFrom startTime; startTime 0; stopAt endTime; endTime 4000; deltaT 1; writeControl timeStep; writeInterval 500; purgeWrite 2; writeFormat ascii; writePrecision 12; runTimeModifiable false;\n')
    put('system/decomposeParDict','numberOfSubdomains 2; method scotch;\n')
    put('system/fvSchemes','''ddtSchemes { default steadyState; }
gradSchemes { default cellLimited Gauss linear 1; }
divSchemes { default none; div(phi,U) bounded Gauss upwind; div(phi,k) bounded Gauss upwind; div(phi,epsilon) bounded Gauss upwind; div(phi,T) bounded Gauss upwind; div((nuEff*dev2(T(grad(U))))) Gauss linear; }
laplacianSchemes { default Gauss linear limited 0.5; }
interpolationSchemes { default linear; } snGradSchemes { default limited 0.5; }
wallDist { method meshWave; } fluxRequired { default no; p_rgh; }
''')
    put('system/fvSolution','''solvers {
p_rgh { solver PCG; preconditioner DIC; tolerance 1e-8; relTol 0; maxIter 1000; }
"(U|T|k|epsilon)" { solver smoothSolver; smoother symGaussSeidel; tolerance 1e-8; relTol 0; }
}
SIMPLE { nNonOrthogonalCorrectors 1; consistent no; pRefPoint (1 1 1); pRefValue 0; residualControl { p_rgh 1e-5; U 1e-6; T 1e-6; k 1e-6; epsilon 1e-6; } }
relaxationFactors { fields { p_rgh 0.2; } equations { U 0.15; T 0.3; k 0.3; epsilon 0.3; } }
''')
    record=dict(geometry=geometry,image=IMAGE,event=datetime.fromtimestamp(int(e['time'][0]),CET).isoformat(),assumptions=ASSUMPTIONS,density_kg_m3=rho,exhaust_scale=factor,flows_actual_m3_s=flows.tolist(),vents=VENTS,sensors=SENSORS,rooms=ROOMS)
    (path/'case.json').write_text(json.dumps(record,indent=2,ensure_ascii=False)+'\n')
    return record


def initialize_mesh(path=CASE):
    """Convert and validate the geometry, then set measured thermal boundaries."""
    docker(path,'gmshToFoam mesh.msh > log.gmshToFoam 2>&1')
    p=path/'constant/polyMesh/boundary';s=p.read_text();s,n=re.subn(r'(\bwalls\s*\{\s*type\s+)patch;',r'\1wall;',s)
    if n!=1:raise ValueError('walls patch missing')
    p.write_text(s)
    docker(path,'checkMesh > log.checkMesh 2>&1 && checkMesh -allTopology -allGeometry > log.checkMesh.extended 2>&1')
    for name in ['log.checkMesh','log.checkMesh.extended']:
        if 'Mesh OK.' not in (path/name).read_text():raise ValueError(f'Mesh failed: {name}')
    thermal_fields(path)


def solve(path=CASE):
    initialize_mesh(path)
    docker(path,'decomposePar -force > log.decomposePar 2>&1 && mpirun --allow-run-as-root -np 2 buoyantBoussinesqSimpleFoam -parallel > log.simpleFoam 2>&1')
    log=(path/'log.simpleFoam').read_text()
    iteration=int(re.findall(r'^Time = (\d+)\s*$',log,re.M)[-1])
    docker(path,f'reconstructPar -time {iteration} > log.reconstructPar 2>&1 && postProcess -func writeCellCentres -time {iteration} > log.centres 2>&1 && postProcess -func writeCellVolumes -time {iteration} > log.volumes 2>&1')
    return iteration


def room_ids(points):
    """Geometric room assignment; gaps use the nearest room bounding box."""
    p=np.asarray(points);dist=[]
    for room in ROOMS:
        low=np.array(room['bounds'][:3]);high=np.array(room['bounds'][3:])
        dist.append(np.sum(np.maximum(np.maximum(low-p,p-high),0)**2,axis=1))
    result=np.argmin(dist,axis=0)
    result[(p[:,2]>=FLOOR)&(p[:,0]>=2.325)&(p[:,0]<=5.235)&(p[:,1]>=4.92)]=9
    return result


def mesh_arrays(path):
    pm=path/'constant/polyMesh';points=list_data(body(pm/'points'),True)
    faces=[np.array(list(map(int,s.split()))) for s in re.findall(r'\d+\(([^()]*)\)',body(pm/'faces'))]
    owners=list_data(body(pm/'owner')).astype(int);neighbours=list_data(body(pm/'neighbour')).astype(int)
    centres=np.array([points[f].mean(axis=0) for f in faces])
    area_vectors=np.array([np.sum(np.cross(points[f],np.roll(points[f],-1,axis=0)),axis=0)/2 for f in faces])
    patches={name:(int(re.search(r'startFace\s+(\d+)',s).group(1)),int(re.search(r'nFaces\s+(\d+)',s).group(1)))
             for name,s in re.findall(r'(\w+)\s*\{([^{}]*)\}',body(pm/'boundary'))}
    return dict(owners=owners,neighbours=neighbours,face_centres=centres,area_vectors=area_vectors,patches=patches)


def thermal_fields(path):
    docker(path,'postProcess -func writeCellCentres -time 0 > log.centres0 2>&1')
    m=mesh_arrays(path);n=int(m['owners'].max())+1
    centres=values(clean((path/'0/C').read_text()).split('internalField',1)[1],n,True)
    ids=room_ids(centres);e=event()
    names=['living','kitchen','doorway','bed','corridor','bath','dining','child1','child2','stairs']
    temps=np.array([e['o5_aroom_'+name+'_110_AT'][0]+273.15 for name in names])
    if not np.isfinite(temps).all():raise ValueError('Missing room temperature')
    def field(a):return 'nonuniform List<scalar>\n'+str(len(a))+'\n(\n'+'\n'.join(f'{x:.10g}' for x in a)+'\n)'
    boundaries=[]
    for v in VENTS:
        if v['supply']:
            key=v['key'].replace('VFR','AT');temp=float(np.mean(e[key]))+273.15
            if not np.isfinite(temp):raise ValueError('Missing inlet temperature')
            bc=f'type fixedValue; value uniform {temp};'
        else:bc='type zeroGradient;'
        boundaries.append(v['name']+' { '+bc+' }')
    start,count=m['patches']['walls'];walltemps=temps[ids[m['owners'][start:start+count]]]
    text='dimensions [0 0 0 1 0 0 0];\ninternalField '+field(temps[ids])+';\nboundaryField {\n'+'\n'.join(boundaries)+'\nwalls { type fixedValue; value '+field(walltemps)+'; }\n}\n'
    (path/'0/T').write_text(header('T','volScalarField')+text)
    record=json.loads((path/'case.json').read_text());record['thermal']={'room_wall_proxy_initial_C':dict(zip(names,(temps-273.15).tolist())),'supply_mean_C':{v['name']:float(np.mean(e[v['key'].replace('VFR','AT')])) for v in VENTS if v['supply']},'wall_temperature_measured':False}
    (path/'case.json').write_text(json.dumps(record,indent=2,ensure_ascii=False)+'\n')


def flow_data(path,iteration,*,suffix=''):
    m=mesh_arrays(path);n=int(m['owners'].max())+1;ni=len(m['neighbours']);time=path/str(iteration)
    for key,file,vector in [('centres','C',True),('volumes','V',False),('velocity','U',True),('nut','nut',False),('temperature','T',False)]:
        if key not in ('centres','volumes'):file+=suffix
        field=time/file
        if key in ('centres','volumes') and not field.exists():field=path/'0'/file
        m[key]=values(clean(field.read_text()).split('internalField',1)[1],n,vector)
    phi=clean((time/('phi'+suffix)).read_text());flux=np.zeros(len(m['owners']))
    flux[:ni]=values(phi.split('internalField',1)[1],ni)
    for name,(start,count) in m['patches'].items():
        match=re.search(r'\b'+name+r'\s*\{([^{}]*)\}',phi)
        if match and 'value' in match.group(1):flux[start:start+count]=values(match.group(1),count)
    m['flux']=flux
    if not all(np.isfinite(m[k]).all() for k in ['centres','volumes','velocity','nut','temperature','flux']):raise ValueError('Non-finite CFD field')
    if np.any(m['volumes']<=0) or np.min(m['nut'])<-1e-12:raise ValueError('Invalid volume or turbulent viscosity')
    return m


def transport_operator(m,schmidt=.7):
    """Conservative positive finite-volume loss matrix, boundary source per ppm.

    Internal face contributions cancel exactly in the global mass balance.
    No volumetric source and no indoor observations enter this operator.
    """
    owner=m['owners'];neighbour=m['neighbours'];ni=len(neighbour);n=len(m['volumes'])
    a=owner[:ni];b=neighbour;q=m['flux'][:ni]
    up=np.where(q>=0,a,b);down=np.where(q>=0,b,a)
    rows=[up,down];cols=[up,up];vals=[abs(q),-abs(q)]
    areas=np.linalg.norm(m['area_vectors'],axis=1)
    normals=m['area_vectors'][:ni]/areas[:ni,None]
    delta=np.sum((m['centres'][b]-m['centres'][a])*normals,axis=1)
    if np.any(delta<=0):raise ValueError('Nonpositive owner-neighbour projected distance')
    D=1.6e-5+m['nut']/schmidt
    # Harmonic cell diffusivity and normal projected separation. No negative
    # non-orthogonal correction; its approximation is disclosed in the report.
    conductance=(2*D[a]*D[b]/(D[a]+D[b]))*areas[:ni]/delta
    rows.extend([a,a,b,b]);cols.extend([a,b,b,a]);vals.extend([conductance,-conductance,conductance,-conductance])
    source=np.zeros(n)
    for name,(start,count) in m['patches'].items():
        if name=='walls':continue
        ids=np.arange(start,start+count);cells=owner[ids];f=m['flux'][ids]
        rows.append(cells);cols.append(cells);vals.append(np.maximum(f,0))
        np.add.at(source,cells,np.maximum(-f,0))
        if name.startswith('supply'):
            delta_b=np.linalg.norm(m['face_centres'][ids]-m['centres'][cells],axis=1)
            g=D[cells]*areas[ids]/delta_b
            rows.append(cells);cols.append(cells);vals.append(g);np.add.at(source,cells,g)
    loss=sparse.coo_matrix((np.concatenate(vals),(np.concatenate(rows),np.concatenate(cols))),shape=(n,n)).tocsc()
    return loss,source


def initial_concentration(m,e):
    initial=observed(e)[0];room_values=np.array([initial[:2].mean(),initial[3],initial[:2].mean(),e['CO2_SupplyAir'][0],initial[:2].mean(),initial[2],initial[2],initial[4],initial[4],initial[4]])
    return room_values[room_ids(m['centres'])]


def scalar_forecast(m,e,dt=20,schmidt=.7):
    if 600%dt:raise ValueError('Time step must divide 600 seconds')
    loss,source=transport_operator(m,schmidt);V=m['volumes'];solve_step=factorized(sparse.diags(V/dt)+loss)
    state=initial_concentration(m,e);snapshots=[state.copy()];budgets=[]
    for t in range(0,3600,dt):
        background=float(np.interp(t+dt,np.arange(7)*600,e['CO2_SupplyAir']))
        next_state=solve_step(V/dt*state+source*background)
        balance=float(V@(next_state-state)/dt+np.sum(loss@next_state)-source.sum()*background)
        budgets.append(abs(balance));state=next_state
        if (t+dt)%600==0:snapshots.append(state.copy())
    if not np.isfinite(snapshots).all() or np.min(snapshots)<0:raise ValueError('Invalid scalar transport')
    return np.array(snapshots),{'dt_seconds':dt,'max_mass_balance_residual_ppm_m3_s':max(budgets),'min_ppm':float(np.min(snapshots)),'max_ppm':float(np.max(snapshots))}


def doorway_airspeed(m,e):
    vt,v,_=read_sheet(RAW/'Twin_house_O5_exp2_full2_10min.xlsx',1,['o5_door_airSpeed_10','o5_door_airSpeed_110','o5_door_airSpeed_170'])
    index={int(t):i for i,t in enumerate(vt)};vobs=v[[index[int(t)] for t in e['time']]]
    # Door lateral centre is assumed; the measured sensor axes are undocumented.
    probes=np.array([[5.34,3.7175,z] for z in [.1,1.1,1.7]])
    vd,vi=cKDTree(m['centres']).query(probes);vmodel=np.linalg.norm(m['velocity'][vi],axis=1)
    return {'positions_m':probes.tolist(),'cell_distance_m':vd.tolist(),'heights_m':[.1,1.1,1.7],
        'observed_m_s':vobs.tolist(),'observed_mean_m_s':vobs.mean(axis=0).tolist(),'predicted_speed_m_s':vmodel.tolist(),
        'predicted_vector_m_s':m['velocity'][vi].tolist(),'source_file':'Twin_house_O5_exp2_full2_10min.xlsx','source_rows':[index[int(t)]+2 for t in e['time']],
        'published_instrument_uncertainty_m_s':.05,'interpretation':'Limited diagnostic: compare CFD speed magnitude with published unidirectional-anemometer signal; exact lateral position and sensor axis are unknown. Not a signed-vector validation.'}


def compare(path=CASE,diagnostic=False,checkpoint=None):
    log=(path/'log.simpleFoam').read_text();converged='SIMPLE solution converged' in log
    last=int(re.findall(r'^Time = (\d+)\s*$',log,re.M)[-1])
    if checkpoint is not None and checkpoint!=last:converged=False
    if not converged and not diagnostic:raise ValueError('Flow did not converge; only explicit --diagnostic export is allowed')
    iteration=last if checkpoint is None else checkpoint
    if iteration>last:raise ValueError('Checkpoint exceeds the current solver log')
    block=re.search(r'^Time = '+str(iteration)+r'\s*$(.*?)(?=^Time = |\Z)',log,re.M|re.S)
    if not block:raise ValueError('Checkpoint is not recorded in the current solver run; do not mix run conditions')
    m=flow_data(path,iteration);e=event()
    snapshots,balance=scalar_forecast(m,e);fine,fine_balance=scalar_forecast(m,e,dt=10)
    distance,cell=cKDTree(m['centres']).query(SENSORS);pred=snapshots[:,cell];obs=observed(e)
    error=pred[1:]-obs[1:];record=json.loads((path/'case.json').read_text())
    stride=max(1,int(np.ceil(len(m['volumes'])/7000)));display=np.arange(0,len(m['volumes']),stride)
    divergence=np.bincount(m['owners'],weights=m['flux'],minlength=len(m['volumes']))
    divergence-=np.bincount(m['neighbours'],weights=m['flux'][:len(m['neighbours'])],minlength=len(m['volumes']))
    boundary_flux={name:float(m['flux'][start:start+count].sum()) for name,(start,count) in m['patches'].items()}
    inflow=sum(-q for q in boundary_flux.values() if q<0)
    # For an earlier checkpoint, use its matching iteration block when present.
    residual_log=block.group(1)
    residuals={name:float(matches[-1]) for name in ['Ux','Uy','Uz','p_rgh','T','k','epsilon']
               if (matches:=re.findall(r'Solving for '+name+r', Initial residual = (\S+),',residual_log))}
    report={**record,'status':'converged_conditional_3d_comparison' if converged else 'unconverged_3d_diagnostic',
        'flow_converged':converged,'physical_accuracy_validated':False,'dimensions':3,'solver':'OpenFOAM v2412 buoyantBoussinesqSimpleFoam + conservative 3D passive scalar',
        'iteration':iteration,'residuals':residuals,'dataset':'https://fordatis.fraunhofer.de/handle/fordatis/161.2','license':'CC BY-SA 4.0',
        'model_fitted_to_future_indoor_measurements':False,'timing_correction_applied':False,
        'mesh_sha256':hashlib.sha256((path/'mesh.msh').read_bytes()).hexdigest(),
        'source_code_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        'flow_diagnostics':{'boundary_flux_m3_s':boundary_flux,'relative_global_imbalance':abs(sum(boundary_flux.values()))/inflow,'sum_absolute_cell_divergence_m3_s':float(abs(divergence).sum()),'max_speed_m_s':float(np.max(np.linalg.norm(m['velocity'],axis=1))),'temperature_range_C':(np.array([m['temperature'].min(),m['temperature'].max()])-273.15).tolist()},
        'transport':balance,'time_step_check':{'comparison_dt_seconds':10,'max_sensor_difference_ppm':float(abs(fine[:,cell]-pred).max()),'balance':fine_balance},
        'metrics':{'points':int(error.size),'rmse_ppm':float(np.sqrt(np.mean(error**2))),'mae_ppm':float(np.mean(abs(error))),'channel_rmse_ppm':np.sqrt(np.mean(error**2,axis=0)).tolist()},
        'channels':CHANNELS,'times':[datetime.fromtimestamp(int(t),CET).isoformat() for t in e['time']],
        'observed_ppm':obs.tolist(),'predicted_ppm':pred.tolist(),'sample_cell_distance_m':distance.tolist(),'sample_cells':cell.tolist(),
        'source_rows':{'gas':e['gas_row'].tolist(),'boundary':e['boundary_row'].tolist()},
        'field':{'total_cells':len(m['volumes']),'positions':m['centres'][display].round(5).tolist(),'volume_m3':m['volumes'][display].round(9).tolist(),'velocity':m['velocity'][display].round(6).tolist(),'temperature_C':(m['temperature'][display]-273.15).round(3).tolist(),'room_ids':room_ids(m['centres'][display]).tolist(),'co2_ppm':snapshots[:,display].round(3).tolist()},
        'warnings':['This is a single conditional 3D comparison, not validation of the whole-house spatial field.','Initial CO2, future ventilation/background, approximate geometry and temperature boundary conditions are prescribed.','Pre-April timing anomaly remains unresolved; original timestamps are unchanged.','Closed kitchen/sleeping gaps and envelope leakage are omitted; kitchen decay cannot be reproduced by this sealed-cavity model.'],
    }
    report['doorway_airspeed']=doorway_airspeed(m,e)
    if not converged:report['warnings'].insert(0,'UNCONVERGED flow checkpoint. Provisional fields and errors only.')
    output=ROOT/'artifacts';(output/'twinhouse3d.json').write_text(json.dumps(report,ensure_ascii=False,allow_nan=False,separators=(',',':'))+'\n')
    (output/'twinhouse3d-surface.json').write_text((path/'surface.json').read_text())
    np.savez_compressed(output/'twinhouse3d-fields.npz',centres=m['centres'],volumes=m['volumes'],velocity=m['velocity'],temperature=m['temperature'],co2=snapshots,flux=m['flux'],owners=m['owners'],neighbours=m['neighbours'])
    plot(report,output/'twinhouse3d-comparison.png')
    print(json.dumps({k:report[k] for k in ['status','iteration','metrics','flow_diagnostics','transport','time_step_check']},indent=2))
    return report


def plot(report,path):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,axes=plt.subplots(2,3,figsize=(13,6.4),layout='constrained');minutes=np.arange(7)*10
    for i,ax in enumerate(axes.flat):
        if i==5:ax.axis('off');continue
        ax.plot(minutes,np.array(report['observed_ppm'])[:,i],'o-',color='#133e48',label='Measured')
        ax.plot(minutes,np.array(report['predicted_ppm'])[:,i],'--',color='#b26737',label='3D simulation')
        ax.set(title=CHANNELS[i].replace('CO2_',''),xlabel='Minutes from initial observation',ylabel='CO2 (ppm)');ax.grid(alpha=.2)
    axes[0,0].legend(frameon=False)
    axes.flat[-1].text(0,.85,f"3D buoyant RANS + tracer\nFlow converged: {report['flow_converged']}\nRMSE: {report['metrics']['rmse_ppm']:.1f} ppm\n30 future point comparisons\nInitial observations excluded\n\nConditional diagnostic only\nPhysical accuracy NOT validated",va='top',fontsize=11)
    fig.suptitle('Twin House O5 · '+report['event']+' · approximate boundary conditions',fontsize=13)
    fig.savefig(path,dpi=170);plt.close(fig)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--setup-only',action='store_true');parser.add_argument('--scale',type=float,default=1.)
    parser.add_argument('--compare-only',action='store_true');parser.add_argument('--diagnostic',action='store_true');parser.add_argument('--checkpoint',type=int)
    args=parser.parse_args()
    if not args.compare_only:
        print(json.dumps(setup(scale=args.scale),ensure_ascii=False,indent=2))
        if not args.setup_only:solve()
    if not args.setup_only:compare(diagnostic=args.diagnostic,checkpoint=args.checkpoint)
