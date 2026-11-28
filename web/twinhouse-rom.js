const $=s=>document.querySelector(s);
const labels=['거실 0.1m','거실 1.1m','식당','주방','상층 방 1'];
let report;
function change(a,b){const percent=100*(a-b)/a;if(Math.abs(percent)<.05)return '<span>변화 없음</span>';return `<span class="${percent>=0?'good':'worse'}">${Math.abs(percent).toFixed(1)}% ${percent>=0?'감소':'증가'}</span>`;}
function showEvent(){
 const e=report.events[Number($('#event').value)];$('#charts').replaceChildren();
 $('#event-note').textContent=`${e.id.replace('T',' ').slice(0,16)} CET · ${e.split==='holdout'?'시간 평가 구간':'개발 구간'} · 초기값은 공통 · 점수는 10~60분만 계산`;
 for(let i=0;i<5;i++){
  const o=e.observations_ppm.map(x=>x[i]),b=e.predictions_ppm.pod.map(x=>x[i]),a=e.predictions_ppm.kalman.map(x=>x[i]);
  const lo=Math.floor((Math.min(...o,...a,...b)-20)/50)*50,hi=Math.ceil((Math.max(...o,...a,...b)+20)/50)*50;
  const x=k=>44+40*k,y=v=>180-140*(v-lo)/(hi-lo);let svg='';
  for(let k=0;k<4;k++){const v=lo+k*(hi-lo)/3;svg+=`<line x1="44" x2="284" y1="${y(v)}" y2="${y(v)}" stroke="#e0e8e2"/><text x="38" y="${y(v)+4}" text-anchor="end" fill="#74847d" font-size="10">${v.toFixed(0)}</text>`;}
  for(let k=0;k<7;k++)svg+=`<text x="${x(k)}" y="198" text-anchor="middle" fill="#74847d" font-size="10">${k*10}</text>`;
  for(const [v,color,dash] of [[b,'#bf834b','6 4'],[a,'#15947c',''],[o,'#183f48','']])svg+=`<polyline points="${v.map((n,k)=>`${x(k)},${y(n)}`).join(' ')}" fill="none" stroke="${color}" stroke-width="2" stroke-dasharray="${dash}"/>`;
  svg+=o.map((v,k)=>`<circle cx="${x(k)}" cy="${y(v)}" r="3" fill="#183f48"/>`).join('');
  const used=[1,4].includes(i),card=document.createElement('div');card.className='chart';
  card.innerHTML=`<h3>${labels[i]} <small>ppm</small></h3><span class="badge ${used?'used':''}">${used?'보정 입력 · 독립 점수 제외':'평가 전용 · 초기값도 미사용'}</span><svg viewBox="0 0 315 220" role="img" aria-label="${labels[i]} 실측 및 보정 전후 시계열">${svg}<text x="284" y="216" text-anchor="end" font-size="10" fill="#74847d">경과 시간 (분)</text></svg>`;
  $('#charts').append(card);
 }
 drawField();
}
async function start(){try{
 const r=await fetch('/api/twinhouse-rom');if(!r.ok)throw Error('POD + Kalman 계산 결과가 아직 생성되지 않았습니다.');report=await r.json();
 const s=report.scores.holdout;$('#before').textContent=s.pod.rmse_ppm.toFixed(1)+' ppm';$('#after').textContent=s.kalman.rmse_ppm.toFixed(1)+' ppm';$('#change').innerHTML=change(s.pod.rmse_ppm,s.kalman.rmse_ppm);$('#samples').textContent=s.kalman.samples+'점';$('#events').textContent=`${s.events}개 구간 × 6개 시각 × 3개 위치`;
 $('#status').textContent=`${report.flow_bank.kind.includes('URANS')?'시간 평균 URANS':'정상 RANS'} · ${report.flow_bank.accepted?'수치 기준 통과':'수치 기준 미통과'} · POD ${report.training.rank}모드 · 실제 센서 2개 동화 / 3개 평가`;
 $('#summary').innerHTML=[0,2,3].map((i,j)=>`<tr><td>${labels[i]}</td><td>${s.cfd.channel_rmse_ppm[j].toFixed(1)}</td><td>${s.pod.channel_rmse_ppm[j].toFixed(1)}</td><td>${s.kalman.channel_rmse_ppm[j].toFixed(1)}</td><td>${change(s.pod.channel_rmse_ppm[j],s.kalman.channel_rmse_ppm[j])}</td></tr>`).join('');
 $('#prior').textContent=`평가 위치의 관측 전 10분 예측 RMSE: ${s.prior.rmse_ppm.toFixed(1)} ppm. 무보정 POD MAE ${s.pod.mae_ppm.toFixed(1)} → 보정 후 ${s.kalman.mae_ppm.toFixed(1)} ppm.`;
 report.events.forEach((e,i)=>{const option=document.createElement('option');option.value=i;option.textContent=`${e.split==='holdout'?'평가':'개발'} · ${e.id.replace('T',' ').slice(0,16)}`;$('#event').append(option);});
 $('#event').value=report.events.findIndex(e=>e.split==='holdout');$('#event').addEventListener('change',showEvent);showEvent();
 $('#event-scores').innerHTML=report.events.filter(e=>e.split==='holdout').map(e=>`<tr><td>${e.id.replace('T',' ').slice(0,16)}</td><td>${e.metrics.pod.rmse_ppm.toFixed(1)} ppm</td><td>${e.metrics.kalman.rmse_ppm.toFixed(1)} ppm</td><td>${change(e.metrics.pod.rmse_ppm,e.metrics.kalman.rmse_ppm)}</td></tr>`).join('');
 const maxReduction=Math.max(...report.events.map(e=>e.pod_vs_full_sensor_rmse_ppm)),maxTime=Math.max(...report.events.map(e=>e.scalar_time_refinement.sensor_rmse_ppm));
 $('#numerics').textContent=`CFD ${report.training.scenarios}조건, 학습 스냅샷 ${report.training.snapshot_columns}개, POD 에너지 보존 ${(100*report.training.retained_training_energy).toFixed(3)}%. CO₂ 수송 ${report.settings.dt_seconds}초, 관측 ${report.settings.observation_interval_seconds/60}분 간격. 구간별 최대 센서 RMSE: POD 축소 오차 ${maxReduction.toFixed(2)} ppm, 수송 시간 간격 20초/10초 차이 ${maxTime.toFixed(2)} ppm. 1차 수송·비직교 확산 보정 생략 근사이며 격자 독립성은 아직 검증하지 않았습니다.`;
 const v=report.doorway_airspeed;$('#airspeed-event').textContent=v.event.replace('T',' ').slice(0,16)+' CET · CO₂ 보정 전후에 이 유동장은 동일합니다.';
 $('#airspeed').innerHTML=v.heights_m.map((h,i)=>`<tr><td>${h.toFixed(1)} m</td><td>${v.observed_mean_m_s[i].toFixed(3)} m/s</td><td>${v.predicted_speed_m_s[i].toFixed(3)} m/s</td></tr>`).join('');
 $('#model').textContent=`Kalman의 가정 표준편차: 센서 ${report.settings.sensor_std_ppm} ppm, 초기 방별 상태 ${report.settings.initial_room_std_ppm} ppm, 매 관측 간격 과정 오차 ${report.settings.process_room_std_ppm_per_interval} ppm. 제조사가 보증한 측정 불확도를 뜻하지 않습니다.`;
 }catch(e){$('#status').textContent='결과를 표시하지 못했습니다.';$('#error').textContent=e.message;}}
start();

const fieldCanvas=$('#field-view'),fieldContext=fieldCanvas.getContext('2d');
let fieldYaw=-.7,fieldPitch=.58,fieldZoom=1,fieldDrag=null;
function drawField(){
 if(!report?.field_geometry)return;
 const e=report.events[Number($('#event').value)],g=report.field_geometry,f=e.field;
 const mode=$('#field-mode').value,floor=$('#field-floor').value,t=Number($('#field-minute').value);
 const width=fieldCanvas.clientWidth,height=fieldCanvas.clientHeight,dpr=devicePixelRatio||1,c=fieldContext;
 fieldCanvas.width=width*dpr;fieldCanvas.height=height*dpr;c.setTransform(dpr,0,0,dpr,0,0);c.clearRect(0,0,width,height);
 const project=p=>{const [x,y,z]=p.map((v,i)=>v-[4.68,4.68,2.7][i]),a=x*Math.cos(fieldYaw)-y*Math.sin(fieldYaw),b=x*Math.sin(fieldYaw)+y*Math.cos(fieldYaw),s=Math.min(width/15,height/12)*fieldZoom;return [width/2+a*s,height/2-(z*Math.cos(fieldPitch)-b*Math.sin(fieldPitch))*s,b*Math.cos(fieldPitch)+z*Math.sin(fieldPitch)];};
 const visible=p=>floor==='all'||(floor==='ground'?p[2]<2.8:p[2]>=2.8);
 const line=(p,q,color='#9ab0a4')=>{const a=project(p),b=project(q);c.strokeStyle=color;c.beginPath();c.moveTo(a[0],a[1]);c.lineTo(b[0],b[1]);c.stroke();};
 for(const room of g.rooms){const [x,y,z,X,Y]=room.bounds;if(!visible([x,y,z]))continue;const corners=[[x,y,z],[X,y,z],[X,Y,z],[x,Y,z]];for(let k=0;k<4;k++)line(corners[k],corners[(k+1)%4]);}
 if(floor!=='ground'){for(const x of [0,9.36]){const roof=[[x,0,3.118],[x,4.68,5.82],[x,9.36,3.118]];line(roof[0],roof[1]);line(roof[1],roof[2]);}line([0,4.68,5.82],[9.36,4.68,5.82]);}
 const speed=f.velocity_m_s.map(v=>Math.hypot(...v));
 const values=mode==='after'?f.after_ppm[t]:mode==='before'?f.before_ppm[t]:mode==='velocity'?speed:f.temperature_C;
 let lo=0,hi=Math.max(...speed),unit='m/s';
 if(mode==='after'||mode==='before'){const all=f.after_ppm.flat().concat(f.before_ppm.flat());lo=Math.floor(Math.min(...all)/100)*100;hi=Math.ceil(Math.max(...all)/100)*100;unit='ppm';}
 if(mode==='temperature'){lo=7;hi=25;unit='°C';}hi=Math.max(lo+1e-6,hi);
 const color=value=>{const a=Math.max(0,Math.min(1,(value-lo)/(hi-lo)));return `hsl(${205-195*a} 48% 49%)`;};
 const points=g.positions.map((p,i)=>({p,i,s:project(p)})).filter(v=>visible(v.p)).sort((a,b)=>b.s[2]-a.s[2]);
 c.globalAlpha=.72;
 for(const {p,i,s} of points){c.fillStyle=color(values[i]);c.beginPath();c.arc(s[0],s[1],2,0,Math.PI*2);c.fill();if(mode==='velocity'&&i%8===0&&speed[i]>.01){const q=p.map((v,j)=>v+f.velocity_m_s[i][j]*1.4),end=project(q);line(p,q,color(values[i]));const angle=Math.atan2(end[1]-s[1],end[0]-s[0]);c.beginPath();c.moveTo(end[0],end[1]);c.lineTo(end[0]-4*Math.cos(angle-.5),end[1]-4*Math.sin(angle-.5));c.moveTo(end[0],end[1]);c.lineTo(end[0]-4*Math.cos(angle+.5),end[1]-4*Math.sin(angle+.5));c.stroke();}}
 c.globalAlpha=1;c.font='12px system-ui';
 g.sensors.forEach((p,i)=>{if(!visible(p))return;const s=project(p),used=[1,4].includes(i);c.beginPath();c.arc(s[0],s[1],6,0,2*Math.PI);c.fillStyle='#fff';c.fill();c.strokeStyle=used?'#bf834b':'#183f48';c.lineWidth=2;c.stroke();c.lineWidth=1;const text=labels[i]+(unit==='ppm'?` · 실측 ${e.observations_ppm[t][i].toFixed(0)}`:'');c.fillStyle='rgba(255,255,255,.9)';c.fillRect(s[0]+9,s[1]-16,c.measureText(text).width+7,20);c.fillStyle='#183f48';c.fillText(text,s[0]+12,s[1]-2);});
 $('#field-time').textContent=`${t*10}분`;
 $('#field-legend').textContent=`${e.id.replace('T',' ').slice(0,16)} CET 시작 · 파랑 ${lo.toFixed(unit==='m/s'?2:0)} → 주황 ${hi.toFixed(unit==='m/s'?2:0)} ${unit} · ${g.total_cells.toLocaleString()}개 셀 중 ${g.display_cells.toLocaleString()}개 표시 · 원: 실제 센서 위치`;
}
fieldCanvas.addEventListener('pointerdown',e=>{fieldDrag=[e.clientX,e.clientY];fieldCanvas.setPointerCapture(e.pointerId);});
fieldCanvas.addEventListener('pointermove',e=>{if(!fieldDrag)return;fieldYaw+=(e.clientX-fieldDrag[0])*.008;fieldPitch=Math.max(-1.3,Math.min(1.3,fieldPitch+(e.clientY-fieldDrag[1])*.008));fieldDrag=[e.clientX,e.clientY];drawField();});
for(const name of ['pointerup','pointercancel'])fieldCanvas.addEventListener(name,()=>fieldDrag=null);
fieldCanvas.addEventListener('wheel',e=>{e.preventDefault();fieldZoom=Math.max(.5,Math.min(3,fieldZoom*Math.exp(-e.deltaY*.001)));drawField();},{passive:false});
fieldCanvas.addEventListener('keydown',e=>{if(!e.key.startsWith('Arrow'))return;e.preventDefault();if(e.key==='ArrowLeft')fieldYaw-=.12;if(e.key==='ArrowRight')fieldYaw+=.12;if(e.key==='ArrowUp')fieldPitch=Math.min(1.3,fieldPitch+.1);if(e.key==='ArrowDown')fieldPitch=Math.max(-1.3,fieldPitch-.1);drawField();});
for(const id of ['#field-mode','#field-floor','#field-minute'])$(id).addEventListener('input',drawField);
window.addEventListener('resize',drawField);
