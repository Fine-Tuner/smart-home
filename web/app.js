const $ = selector => document.querySelector(selector);
let data, metadata, busy = false, dirty = false, playing = false, timer, frame = 70, search;
let sensors = [3, 4, 5];
let applied = {};
const sensorButtons = $('#sensor-buttons');
for (let i = 0; i < 9; i++) {
  const button = document.createElement('button');
  button.type = 'button'; button.textContent = `S${i + 1}`;
  button.setAttribute('aria-label', `센서 S${i + 1}, x ${[1.5, 4.5, 7.5][i % 3]}m, 천장에서 ${[.6, 1.5, 2.4][Math.floor(i / 3)]}m`);
  button.addEventListener('click', () => toggleSensor(i));
  sensorButtons.append(button);
}
function selected() {
  [...sensorButtons.children].forEach((button, i) => button.setAttribute('aria-pressed', sensors.includes(i)));
  $('#sensor-count').textContent = `${sensors.length} / 9`;
}
function notify(message, error = false) { $('#status').textContent = message; $('#status').classList.toggle('error', error); }
function setBusy(value, message = '') {
  busy = value;
  $('#conditions').querySelectorAll('input,select,button').forEach(input => input.disabled = value);
  $('#target').disabled = value; $('#play').disabled = value;
  $('#optimize').disabled = value || dirty;
  [...sensorButtons.children].forEach(button => button.disabled = value);
  if (value) pause();
  notify(message);
}
function settings() { return Object.fromEntries([...$('#conditions').querySelectorAll('[name]')].map(input => [input.name, Number(input.value)])); }
async function post(path, body) {
  const response = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const result = await response.json();
  if (!response.ok) throw Error(result.error || '계산 요청에 실패했습니다.');
  return result;
}
function placementText() {
  const target = Number($('#target').value);
  $('#scenario-error').classList.toggle('fail', data && data.metrics.p95_rmse_ppm > target);
  if (!search) return;
  const passes = data.metrics.p95_rmse_ppm <= search.target_ppm;
  $('#placement').classList.toggle('fail', !search.found || !passes);
  $('#placement').textContent = `${search.found ? `탐색 조건의 최소 ${search.sensors.length}개` : '4개 이내에서 기준 미달'} · ${search.examined}개 조합 비교. 탐색 오차 ${search.score_ppm.toFixed(1)} ppm / 현재 조건 ${data.metrics.p95_rmse_ppm.toFixed(1)} ppm (${passes ? '기준 충족' : '추가 검토 필요'}).`;
}
async function calculate(config = applied) {
  data = await post('/api/simulate', { ...config, sensors });
  applied = data.config; sensors = data.sensors;
  selected();
  $('#scenario-error').textContent = `${data.metrics.p95_rmse_ppm.toFixed(1)} ppm`;
  placementText(); draw();
}
async function toggleSensor(index) {
  if (busy || !data) return;
  const previous = [...sensors];
  sensors = sensors.includes(index) ? sensors.filter(i => i !== index) : [...sensors, index].sort((a, b) => a - b);
  search = null; $('#placement').textContent = '수동 배치 · 현재 시나리오로 추정 성능을 확인합니다.';
  selected(); setBusy(true, '선택한 센서로 다시 추정하고 있습니다…');
  try { await calculate(); setBusy(false); }
  catch (error) { sensors = previous; selected(); setBusy(false); notify(error.message, true); }
}
$('#conditions').addEventListener('submit', async event => {
  event.preventDefault(); if (busy) return;
  search = null; $('#placement').textContent = '독립된 탐색 시나리오 3개로 배치를 고릅니다.';
  setBusy(true, '새 조건의 CO₂ 수송과 센서 추정을 계산하고 있습니다…');
  try { await calculate(settings()); dirty = false; $('#apply').textContent = '조건 적용'; setBusy(false); }
  catch (error) { setBusy(false); notify(error.message, true); }
});
$('#conditions').addEventListener('input', () => { dirty = true; $('#optimize').disabled = true; $('#apply').textContent = '변경한 조건 적용'; });
document.querySelectorAll('input[data-unit]').forEach(input => input.addEventListener('input', () => {
  const output = document.querySelector(`output[for="${input.id}"]`);
  if (output) output.textContent = input.value + input.dataset.unit;
}));
$('#target').addEventListener('input', () => { search = null; $('#placement').textContent = '새 오차 기준으로 배치를 다시 탐색할 수 있습니다.'; placementText(); draw(); });
$('#optimize').addEventListener('click', async () => {
  if (busy || !data) return;
  setBusy(true, '현재 화면과 별개인 3개 시나리오에서 센서 조합을 비교하고 있습니다…');
  try {
    search = await post('/api/placement', { noise: applied.noise, model_factor: applied.model_factor, target: Number($('#target').value), max_sensors: 4 });
    sensors = search.sensors; await calculate(); setBusy(false);
  } catch (error) { setBusy(false); notify(error.message, true); }
});
function pause() { playing = false; clearInterval(timer); $('#play').textContent = '▶ 재생'; $('#play').setAttribute('aria-label', '시나리오 재생'); }
$('#play').addEventListener('click', () => {
  if (!data || busy) return;
  if (playing) { pause(); return; }
  playing = true; $('#play').textContent = 'Ⅱ 정지'; $('#play').setAttribute('aria-label', '시나리오 일시정지');
  if (frame >= 120) frame = 0;
  timer = setInterval(() => { frame++; $('#time').value = frame; draw(); if (frame >= 120) pause(); }, 350);
});
$('#time').addEventListener('input', () => { frame = Number($('#time').value); draw(); });
$('#vectors').addEventListener('change', draw);

function canvas(id, height) {
  const element = $(id), width = element.getBoundingClientRect().width;
  const scale = window.devicePixelRatio || 1;
  element.width = Math.round(width * scale); element.height = Math.round(height * scale);
  element.style.height = `${height}px`;
  const context = element.getContext('2d'); context.scale(scale, scale);
  context.font = '11px -apple-system, sans-serif';
  return { context, width, element };
}
const stops = [[239,247,251],[125,189,205],[237,208,147],[216,117,84]];
function color(value, low, high) {
  const position = Math.max(0, Math.min(2.999, (value-low)/(high-low)*3));
  const a = Math.floor(position), t = position-a;
  return `rgb(${stops[a].map((x,i) => Math.round(x*(1-t)+stops[a+1][i]*t)).join(',')})`;
}
function roomMap(id, values, low, high) {
  const width = $(id).getBoundingClientRect().width, left = 32, right = 14, top = 21, bottom = 24;
  const w = Math.max(1,width-left-right), h = w/3;
  const { context: c, element } = canvas(id, h+top+bottom);
  const X = x => left+x/9*w, Y = y => top+y/3*h;
  for (let i=0;i<values.length;i++) {
    const [x,y] = data.centres[i], dy = data.weights[i]*270;
    c.fillStyle=color(values[i],low,high);
    c.fillRect(X(x-.05),Y(y-dy/2),w/90+.5,dy/3*h+.5);
  }
  c.strokeStyle='#b0c2cb'; c.lineWidth=1; c.strokeRect(left,top,w,h);
  c.fillStyle='#7d919c'; c.textAlign='center';
  for (const x of [0,3,6,9]) c.fillText(`${x} m`,X(x),top+h+17);
  c.textAlign='right'; for (const y of [0,1.5,3]) c.fillText(y.toString(),left-8,Y(y)+4);
  c.textAlign='left'; c.fillText('천장',left,top-7);
  c.textAlign='right'; c.fillText('바닥',left+w,top+h-5);
  c.strokeStyle='#216c88'; c.lineWidth=5; c.beginPath(); c.moveTo(X(0),Y(0));c.lineTo(X(0),Y(.168));c.stroke();
  c.strokeStyle='#b66f42'; c.beginPath();c.moveTo(X(9),Y(2.52));c.lineTo(X(9),Y(3));c.stroke();
  const time = data.times[frame], config = data.config;
  const flow = time < config.flow_minute*60 ? config.flow_before : config.flow_after;
  if ($('#vectors').checked) {
    const vectors = data.velocity[flow.toFixed(1)];
    c.strokeStyle='#25475d60';c.lineWidth=.8;
    // Sample a physical lattice; the finite-volume cell order is block based.
    for (let y=.2;y<3;y+=.35) for(let x=.35;x<9;x+=.55) {
      let best=0,distance=Infinity;
      for(let i=0;i<data.centres.length;i++){const [cx,cy]=data.centres[i];const d=(cx-x)**2+(cy-y)**2;if(d<distance){distance=d;best=i;}}
      const [u,v]=vectors[best], dx=u*30,dy=v*30,length=Math.hypot(dx,dy);
      if(length<.8) continue;
      const sx=X(x),sy=Y(y),ex=sx+dx,ey=sy+dy,angle=Math.atan2(dy,dx);
      c.beginPath();c.moveTo(sx,sy);c.lineTo(ex,ey);c.lineTo(ex-3*Math.cos(angle-.5),ey-3*Math.sin(angle-.5));c.moveTo(ex,ey);c.lineTo(ex-3*Math.cos(angle+.5),ey-3*Math.sin(angle+.5));c.stroke();
    }
  }
  data.positions.forEach(([x,y],i) => {
    const chosen=sensors.includes(i); c.beginPath();c.arc(X(x),Y(y),chosen?6:4,0,Math.PI*2);
    c.fillStyle=chosen?'#397d64':'#ffffffa0';c.fill();c.strokeStyle=chosen?'#fff':'#738e9b';c.lineWidth=1.5;c.stroke();
    c.font='11px -apple-system, sans-serif';c.textAlign='center';c.lineWidth=3;c.strokeStyle='#ffffffcc';
    c.strokeText(`S${i+1}`,X(x),Y(y)-10);c.fillStyle=chosen?'#255c49':'#5f7782';c.fillText(`S${i+1}`,X(x),Y(y)-10);
  });
  const after=time>=config.source_minute*60;
  const [sx,sy]=after?[config.source_x,config.source_y]:[2,1.5];
  const rate=after?config.rate_after:config.rate_before;
  if(rate>0){c.fillStyle='#a05786';c.beginPath();c.moveTo(X(sx),Y(sy)-6);c.lineTo(X(sx)+6,Y(sy));c.lineTo(X(sx),Y(sy)+6);c.lineTo(X(sx)-6,Y(sy));c.closePath();c.fill();}
  element.mapGeometry={left,top,w,h};
}
function errorChart() {
  const {context:c,width}=canvas('#error-chart',155), left=38,right=14,top=15,bottom=26;
  const w=width-left-right,h=155-top-bottom,target=Number($('#target').value);
  const max=Math.ceil(Math.max(...data.errors,target)/50)*50 || 50;
  const X=minute=>left+minute/60*w,Y=value=>top+h-value/max*h;
  c.fillStyle='#eef2f4';c.fillRect(left,top,w*2/60,h);
  c.font='11px -apple-system, sans-serif';c.strokeStyle='#e7edef';c.lineWidth=1;
  for(const value of [0,max/2,max]){c.beginPath();c.moveTo(left,Y(value));c.lineTo(left+w,Y(value));c.stroke();c.fillStyle='#8599a3';c.textAlign='right';c.fillText(Math.round(value),left-8,Y(value)+4);}
  c.textAlign='center';for(const minute of [0,15,30,45,60])c.fillText(`${minute}분`,X(minute),top+h+19);
  c.strokeStyle='#c77555';c.setLineDash([4,4]);c.beginPath();c.moveTo(left,Y(target));c.lineTo(left+w,Y(target));c.stroke();c.setLineDash([]);
  c.strokeStyle='#2e6a82';c.lineWidth=1.8;c.beginPath();data.errors.forEach((e,i)=>i?c.lineTo(X(i/2),Y(e)):c.moveTo(X(i/2),Y(e)));c.stroke();
  c.strokeStyle='#8199a6';c.lineWidth=1;c.beginPath();c.moveTo(X(frame/2),top);c.lineTo(X(frame/2),top+h);c.stroke();
  c.fillStyle='#2e6a82';c.beginPath();c.arc(X(frame/2),Y(data.errors[frame]),3,0,Math.PI*2);c.fill();
}
function draw() {
  if (!data) return;
  const time=data.times[frame], minutes=Math.floor(time/60),seconds=time%60;
  $('#time-label').textContent=`${String(minutes).padStart(2,'0')}:${String(seconds).padStart(2,'0')}`;
  $('#frame-error').textContent=`현재 공간 RMSE ${data.errors[frame].toFixed(1)} ppm`;
  const low=Math.min(420,Math.floor(Math.min(...data.estimate[frame])/50)*50);
  const high=Math.max(500,Math.ceil(Math.max(...data.truth[frame],...data.estimate[frame])/50)*50);
  $('#scale-min').textContent=low;$('#scale-max').textContent=`${high} ppm`;
  const config=data.config,afterSource=time>=config.source_minute*60;
  const flow=time<config.flow_minute*60?config.flow_before:config.flow_after;
  $('#event-state').textContent=`급기 ${flow}배 · CO₂ ${afterSource?config.rate_after:config.rate_before} L/h · 발생원 ${afterSource?'이동 후':'이동 전'} · 외기 420 ppm`;
  roomMap('#truth-map',data.truth[frame],low,high);roomMap('#estimate-map',data.estimate[frame],low,high);errorChart();
}
for(const id of ['#truth-map','#estimate-map']) $(id).addEventListener('click',event=>{
  if(!data||busy)return;const rect=event.currentTarget.getBoundingClientRect(),g=event.currentTarget.mapGeometry;
  const px=event.clientX-rect.left,py=event.clientY-rect.top;
  let best=-1,distance=22;
  data.positions.forEach(([x,y],i)=>{const d=Math.hypot(px-g.left-x/9*g.w,py-g.top-y/3*g.h);if(d<distance){distance=d;best=i;}});
  if(best>=0)toggleSensor(best);
});
new ResizeObserver(()=>draw()).observe($('.workspace'));
async function start() {
  selected(); setBusy(true,'OpenFOAM 유속장과 가상 센서 실험을 불러오고 있습니다…');
  try {
    const response=await fetch('/api/metadata');if(!response.ok)throw Error('계산 메타데이터를 읽을 수 없습니다.');metadata=await response.json();
    const base=metadata.baseline.measurement_comparison,fine=metadata.fine?.measurement_comparison;
    $('#benchmark-error').textContent=`${(base.nrmse_u0*100).toFixed(1)}%`;
    $('#validation-summary').textContent=`실측 ${base.n}점 · ${metadata.baseline.cells.toLocaleString()}셀 격자 NRMSE ${(base.nrmse_u0*100).toFixed(2)}%${fine?` / ${metadata.fine.cells.toLocaleString()}셀 ${(fine.nrmse_u0*100).toFixed(2)}%`:''}. 부호 있는 수평 유속을 급기 속도 0.455m/s로 정규화한 비교입니다.`;
    await calculate(settings());setBusy(false);
  }catch(error){setBusy(false);notify(error.message,true);}
}
start();
