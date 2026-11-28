const $=selector=>document.querySelector(selector);
const labels=['거실 0.1m','거실 1.1m','식당','주방','상층 Child1'];
let data,selected;
function options(){
  const events=data.events.filter(e=>e.split===$('#split').value);
  $('#event').replaceChildren();
  for(const event of events){const option=document.createElement('option');option.value=event.id;option.textContent=event.id.slice(0,16).replace('T',' ');$('#event').append(option);}
  showEvent();
}
function showEvent(){
  selected=data.events.find(e=>e.id===$('#event').value);$('#minute').value=0;
  const kind=selected.split==='holdout'?'이후 비교':'계수 추정';
  $('#event-summary').textContent=`${kind} 구간 · 선택 구간 RMSE ${selected.metrics.rmse_ppm.toFixed(1)} ppm · 주입 신호 0 전환 ${selected.dosing_off.slice(11,16)} CET${selected.child1_rise_over_50ppm_steps?' · 주입 신호 0인 동안 50ppm 초과 상승이 관찰됨':''}`;
  $('#charts').replaceChildren();
  for(let column=0;column<5;column++){
    const actual=selected.observed_ppm.map(v=>v[column]),predicted=selected.predicted_ppm.map(v=>v[column]);
    const low=Math.floor((Math.min(...actual,...predicted)-25)/50)*50,high=Math.ceil((Math.max(...actual,...predicted)+25)/50)*50;
    const x=i=>48+i*45,y=v=>180-(v-low)/(high-low)*135;
    const points=values=>values.map((v,i)=>`${x(i)},${y(v)}`).join(' ');
    const grid=[0,.5,1].map(t=>{const v=low+t*(high-low);return `<line x1="48" y1="${y(v)}" x2="318" y2="${y(v)}" stroke="#e1e7e3"/><text x="42" y="${y(v)+4}" text-anchor="end">${v.toFixed(0)}</text>`;}).join('');
    const figure=document.createElement('figure');
    figure.innerHTML=`<figcaption>${labels[column]} · CO₂ ppm</figcaption><svg viewBox="0 0 340 220" role="img" aria-label="${labels[column]}의 60분 실측과 모델 농도 비교"><g font-family="system-ui" font-size="10" fill="#637679">${grid}<text x="48" y="202">0</text><text x="178" y="202">30</text><text x="302" y="202">60분</text><polyline points="${points(actual)}" fill="none" stroke="#257f83" stroke-width="2"/><polyline points="${points(predicted)}" fill="none" stroke="#b66f3f" stroke-width="2" stroke-dasharray="6 4"/>${actual.map((v,i)=>`<circle cx="${x(i)}" cy="${y(v)}" r="3" fill="#257f83"/>`).join('')}</g></svg>`;
    $('#charts').append(figure);
  }
  network();
}
function network(){
  const step=Number($('#minute').value),values=selected.zone_predicted_ppm[step],q=data.rates_standard_m3_h;
  $('#minute-label').textContent=`${step*10}분`;
  $('#door-state').textContent=`주방문 ${selected.kitchen_open[step]?'열림':'닫힘'} · 외부 창문 닫힘`;
  const node=(x,y,w,title,detail,value,unmeasured=false)=>`<g><rect x="${x}" y="${y}" width="${w}" height="96" rx="7" fill="${unmeasured?'#f0f0eb':'#e6f1ed'}" stroke="#9ab8ad" ${unmeasured?'stroke-dasharray="5 4"':''}/><text x="${x+16}" y="${y+27}" font-size="17">${title}</text><text x="${x+16}" y="${y+49}" font-size="12">${detail}</text><text x="${x+16}" y="${y+78}" font-size="19">${unmeasured?'측정 없음':Math.round(value)+' ppm'}</text></g>`;
  $('#network').innerHTML=`<g fill="none" stroke="#8aa6a4" stroke-width="2"><path d="M270 104 H360"/><path d="M485 154 V208"/><path d="M605 104 H680" stroke-dasharray="4 5"/></g><g font-size="12"><text x="277" y="90">주방문</text><text x="498" y="188">층간 연결</text><text x="619" y="90">격리 가정</text></g>${node(35,56,235,'주방','19.34 m³',values[1])}${node(360,56,245,'지상층 공용 공간','거실·복도·욕실·식당·현관 · 164 m³',values[0])}${node(680,56,165,'침실','29.09 m³',0,true)}${node(360,208,245,'상층 공간','두 방·계단 · 151.72 m³',values[3])}<text x="35" y="278" font-size="12">표시값: 구역 평균의 모델 계산</text><text x="35" y="299" font-size="12">선은 연결 관계이며 유속 벡터가 아닙니다.</text>`;
}
async function start(){try{
  const response=await fetch('/api/twinhouse');if(!response.ok)throw Error('여러 방 주택의 비교 결과가 아직 없습니다. 데이터 준비와 계산을 먼저 실행하세요.');data=await response.json();
  $('#counts').textContent=`${data.calibration.events} / ${data.holdout.events}`;
  $('#rmse').textContent=`${data.holdout.rmse_ppm.toFixed(1)} ppm`;
  const rising=data.events.filter(e=>e.child1_rise_over_50ppm_steps>0).length;
  $('#diagnostic').textContent=`${rising}개 구간에서 주입 신호가 0인데도 상층 농도가 50ppm 넘게 다시 상승했습니다. 혼합 지연·주입 기록·측정 시점 및 모델 가정을 확인해야 합니다. 해당 구간을 오차 평가에서 임의로 제거하지 않았습니다.`;
  $('#status').textContent=`O5 실제 주택 · 5개 실내 채널 + 급기 배경 · 10분 간격 · 고정 CET(UTC+1) · 2019년 4월 1일 기준 시간 분리`;
  for(let i=0;i<labels.length;i++){const row=document.createElement('tr');for(const value of [labels[i],data.holdout.channel_rmse_ppm[i].toFixed(1),['지상층','지상층','지상층','주방','상층'][i]]){const cell=document.createElement('td');cell.textContent=value;row.append(cell);}$('#metrics').append(row);}
  const q=data.rates_standard_m3_h;$('#rates').textContent=`진단용 추정 교환량(표준 m³/h): 주방문 닫힘 ${q.kitchen_closed.toFixed(2)}, 열림 ${q.kitchen_open.toFixed(2)}, 지상층–상층 ${q.ground_attic_state1.toFixed(3)}. 층간 값은 추정 하한이며 물리적 무교환을 입증하지 않습니다.`;
  options();
}catch(error){$('#status').textContent=error.message;}}
$('#split').addEventListener('change',options);$('#event').addEventListener('change',showEvent);$('#minute').addEventListener('input',network);start();
