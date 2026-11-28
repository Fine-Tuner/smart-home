const $ = selector => document.querySelector(selector);
const canvas = $('#view'), context = canvas.getContext('2d');
let data, yaw = -.65, pitch = .32, zoom = 1, dragging;
const magnitude = vector => Math.hypot(...vector);
const difference = (a, b) => a.map((v, i) => v - b[i]);
function project(point, width, height) {
  const focus = $('#focus').checked;
  const center = focus ? [1.55,1.55,2.25] : [1.55,1.55,1.25];
  const [x,y,z] = difference(point,center);
  const horizontal = x*Math.cos(yaw) - y*Math.sin(yaw);
  const depth = x*Math.sin(yaw) + y*Math.cos(yaw);
  const scale = Math.min(width/(focus ? 2.9 : 5.3),height/(focus ? 2.3 : 4.8))*zoom;
  return [width/2 + horizontal*scale,height/2 - (z*Math.cos(pitch)-depth*Math.sin(pitch))*scale,depth*Math.cos(pitch)+z*Math.sin(pitch)];
}
function color(value,max) {
  const t=Math.max(0,Math.min(1,value/max));
  return `hsl(${165+35*t} ${30+30*t}% ${90-70*t}%)`;
}
function draw() {
  if(!data) return;
  const width=canvas.clientWidth,height=canvas.clientHeight,dpr=window.devicePixelRatio||1;
  canvas.width=width*dpr;canvas.height=height*dpr;context.setTransform(dpr,0,0,dpr,0,0);
  context.clearRect(0,0,width,height);
  const line=(a,b,color='#c2d0c8',thickness=1)=>{const p=project(a,width,height),q=project(b,width,height);context.strokeStyle=color;context.lineWidth=thickness;context.beginPath();context.moveTo(p[0],p[1]);context.lineTo(q[0],q[1]);context.stroke();};
  for(let axis=0;axis<3;axis++)for(let b=0;b<2;b++)for(let c=0;c<2;c++){
    const a=[0,0,0],q=[0,0,0],dimensions=[3.1,3.1,2.5],others=[0,1,2].filter(i=>i!==axis);
    a[others[0]]=q[others[0]]=b*dimensions[others[0]];a[others[1]]=q[others[1]]=c*dimensions[others[1]];q[axis]=dimensions[axis];line(a,q);
  }
  // Draw the modelled nozzle, shield, and extraction plenum as wireframes.
  const rings=[[.19,.12],[.39,.12],[.49,.06],[.57,.06]];
  for(const [y,r] of rings)for(let i=0;i<32;i++){const a=i*Math.PI/16,b=(i+1)*Math.PI/16;line([1.55+r*Math.cos(a),y,2.32+r*Math.sin(a)],[1.55+r*Math.cos(b),y,2.32+r*Math.sin(b)],'#af7845',1.2);}
  for(let j=1;j<rings.length;j++)for(let i=0;i<4;i++){const a=i*Math.PI/2,[y0,r0]=rings[j-1],[y1,r1]=rings[j];line([1.55+r0*Math.cos(a),y0,2.32+r0*Math.sin(a)],[1.55+r1*Math.cos(a),y1,2.32+r1*Math.sin(a)],'#af7845');}
  for(const corners of [[[1.25,.19,1.5],[1.85,.19,1.5],[1.85,.19,2.5],[1.25,.19,2.5]],[[1.45,3.35,0],[1.65,3.35,0],[1.65,3.35,.1],[1.45,3.35,.1]]])for(let i=0;i<4;i++)line(corners[i],corners[(i+1)%4],'#af7845');
  const mode=$('#mode').value,plane=$('#plane').value;
  const points=mode==='field' ? data.field.positions.map((p,i)=>({position:p,velocity:data.field.velocity[i]})) : data.samples.filter(s=>plane==='all'||s.plane===plane).map(s=>({position:s.position,velocity:mode==='error'?difference(s.predicted,s.observed):s[mode]}));
  const max=mode==='error'?Math.max(.1,...data.samples.map(s=>magnitude(difference(s.predicted,s.observed)))):Math.max(1.67,...data.samples.flatMap(s=>[magnitude(s.observed),magnitude(s.predicted)]),...(mode==='field'?data.field.velocity.map(magnitude):[]));
  points.map(p=>({...p,screen:project(p.position,width,height)})).sort((a,b)=>b.screen[2]-a.screen[2]).forEach(p=>{
    context.fillStyle=color(magnitude(p.velocity),max);context.beginPath();context.arc(p.screen[0],p.screen[1],mode==='field'?1.8:3,0,2*Math.PI);context.fill();
    if(mode==='field'&&magnitude(p.velocity)>.06) line(p.position,p.position.map((v,i)=>v+p.velocity[i]*.13),color(magnitude(p.velocity),max),1);
  });
  const axisOrigin=$('#focus').checked?[1.05,.65,1.98]:[0,0,0];
  for(let axis=0;axis<3;axis++){const endpoint=axisOrigin.map((v,i)=>v+(i===axis?.25:0));line(axisOrigin,endpoint,['#b85e52','#51835e','#487bb1'][axis],2);const p=project(endpoint,width,height);context.fillStyle=['#b85e52','#51835e','#487bb1'][axis];context.font='12px system-ui';context.fillText('xyz'[axis],p[0]+5,p[1]);}
  context.fillStyle='#45656c';context.font='12px system-ui';context.fillText(mode==='field'?'CFD 계산 셀 일부 표시':`${plane==='all'?'전체 측정면':plane} · ${points.length.toLocaleString()}개 비교점`,18,24);
  $('#color-label').textContent=mode==='error'?'벡터 오차':'속력';$('#color-range').textContent=`0 — ${max.toFixed(2)} m/s`;
}
canvas.addEventListener('pointerdown',e=>{dragging=[e.clientX,e.clientY];canvas.setPointerCapture(e.pointerId);});
canvas.addEventListener('pointermove',e=>{if(!dragging)return;yaw+=(e.clientX-dragging[0])*.008;pitch=Math.max(-1.3,Math.min(1.3,pitch+(e.clientY-dragging[1])*.008));dragging=[e.clientX,e.clientY];draw();});
canvas.addEventListener('pointerup',()=>dragging=null);
canvas.addEventListener('pointercancel',()=>dragging=null);
canvas.addEventListener('wheel',e=>{e.preventDefault();zoom=Math.max(.5,Math.min(4,zoom*Math.exp(-e.deltaY*.001)));draw();},{passive:false});
$('#reset').addEventListener('click',()=>{yaw=-.65;pitch=.32;zoom=1;draw();});
for(const id of ['#plane','#mode','#focus'])$(id).addEventListener('change',()=>{if(id==='#mode'&&$('#mode').value==='field')$('#focus').checked=false;draw();});
window.addEventListener('resize',draw);
async function start(){
  try{
    const response=await fetch('/api/minibat');if(!response.ok)throw Error('3D 계산 결과가 아직 없습니다. 계산 완료 후 새로고침하세요.');data=await response.json();
    $('#comparison').src=data.plot_url;
    if(!data.converged){$('#result-state').textContent='미수렴 진단 결과 · 검증 미완료';$('#result-note').textContent='이 저장점은 수렴 기준을 충족한 결과가 아닙니다. 표시된 유속과 오차는 잠정값이며, 정확도 검증에 사용할 수 없습니다.';$('.note').style.borderLeftColor='#b34836';}
    $('#cells').textContent=data.field.total_cells.toLocaleString();$('#points').textContent=`${data.metrics.n.toLocaleString()} / ${data.source_rows.toLocaleString()}`;$('#rmse').textContent=`${data.metrics.vector_rmse_m_s.toFixed(3)} m/s`;$('#relative').textContent=`${(100*data.metrics.vector_nrmse_inlet).toFixed(1)}%`;
    for(const p of data.planes){const row=document.createElement('tr');for(const value of [p.id,`${p.metrics.n} / ${p.source_rows}`,...p.metrics.component_rmse_m_s.map(v=>v.toFixed(3)),p.metrics.vector_rmse_m_s.toFixed(3)]){const cell=document.createElement('td');cell.textContent=value;row.append(cell);}$('#metrics').append(row);}
    const assumptions=['배기 중심은 x=1.55m, 반대쪽 벽 y=3.10m 하부로 가정했습니다. 원문에 정확한 좌표가 없습니다.','배기 박스 뒤 사각면에 압력 경계를 적용했습니다. 지름 0.08m 배기 덕트는 생략했습니다.','노즐 외형을 포함하고, 상류 엘보와 내부 정류장치는 생략했습니다.','차폐판 높이는 1m, 폭 0.60m·두께 0.01m·위치는 구현 가정입니다.','급기는 균일 속도 1.67m/s, 난류 강도 10%, 길이척도 0.07D를 가정했습니다. 실측에 맞춘 값이 아닙니다.','3방향 유동을 푸는 정상 k–ε 모델입니다. 측정면은 전체 체적을 대표하지 않습니다.'];
    assumptions.push('안정화를 위한 1차 대류 기법을 사용했습니다. 수치 확산이 있으므로 격자·계산 기법 민감도 확인이 필요합니다.');
    for(const value of assumptions){const item=document.createElement('li');item.textContent=value;$('#assumptions').append(item);}
    const warnings=data.mesh_diagnostics.extended_messages;$('#mesh-warning').textContent=warnings.length?`기본 격자 검사 통과. 추가 품질 검사 경고: ${warnings.join(' / ')}`:'기본 및 추가 격자 검사 통과.';
    $('#excluded').textContent=`원본 ${data.source_rows}행 중 ${data.excluded_rows}행은 좌표·속도 누락 또는 논문상 측정 범위(속력 > 0.1m/s) 미만으로 비교에서 제외했습니다. 원본 값은 보존했습니다.`;
    $('#status').textContent=`${data.converged?'계산 수렴':'미수렴 저장점'} ${data.iteration.toLocaleString()}회 · 입출구 유량 불일치 ${(data.relative_flux_imbalance*100).toExponential(2)}% · 등온 조건 1개`;
    draw();
  }catch(error){$('#status').textContent=error.message;}
}
start();
