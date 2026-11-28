const $ = id => document.getElementById(id);
const f0 = x => Math.round(x).toLocaleString('ko-KR');
const f1 = x => (Math.round(x * 10) / 10).toLocaleString('ko-KR');
const pct = x => (x > 0 ? '+' : '') + Math.round(x) + '%';
const day = iso => { const d = new Date(iso + 'T00:00:00'); return `${d.getMonth() + 1}/${d.getDate()} (${'일월화수목금토'[d.getDay()]})`; };
const hourLabel = h => (h < 12 ? `오전 ${h}시` : h === 12 ? '낮 12시' : `오후 ${h - 12}시`);

function render(g) {
  const s = g.season, t = g.today, sp = g.setpoint_minus_1c, v = g.ventilation;
  const seasonText = { heating: '난방 기간', shoulder: '경계 구간', off: '난방 불필요' }[s.status];
  const seasonAction = {
    heating: '난방이 필요한 시기입니다.',
    shoulder: '추울 때만 짧게 켜도 되는 시기입니다.',
    off: '난방을 꺼도 되는 시기입니다.',
  }[s.status];
  $('season').textContent = seasonText;
  $('season-detail').innerHTML = `다음 7일 평균 ${f1(s.next7_mean_c)}°C · 난방 시작 기준 ${f1(s.tb_c)}°C<span class="action">${seasonAction}</span>`;

  const h = t.heating_kwh;
  $('today').textContent = t.hdd > 0 ? `${f0(h.median)} kWh` : '거의 없음';
  const vsN = t.vs_normal_pct == null ? '' : `평년보다 ${Math.abs(Math.round(t.vs_normal_pct))}% ${t.vs_normal_pct >= 0 ? '많음' : '적음'}`;
  $('today-detail').innerHTML = `범위 ${f0(h.low)}–${f0(h.high)} kWh · 일평균 ${f1(t.mean_c)}°C (평년 ${f1(t.normal_mean_c)}°C)<span class="action">${vsN || '평년 비교 없음'}</span>`;

  if (sp.today_pct == null && !(sp.season_kwh.median > 0)) {
    $('setpoint').textContent = '—';
  } else {
    $('setpoint').textContent = sp.today_pct != null ? `오늘 −${f1(sp.today_pct)}%` : `−${f0(sp.season_kwh.median)} kWh`;
    const w = sp.season_won && sp.season_won.median;
    const won = w ? ` ≈ ${w >= 10000 ? f1(w / 10000) + '만' : f0(w)} 원` : '';
    $('setpoint-detail').innerHTML = `오늘 ${f1(sp.today_kwh)} kWh · ${sp.season_end.slice(0, 4)}년 4월 말까지 약 ${f0(sp.season_kwh.median)} kWh${won} (남은 난방의 ${f1(sp.season_pct)}%)<span class="action">추위가 견딜 만하면 1°C 낮춰 보세요.</span>`;
  }

  if (v.status === 'no_data') {
    $('vent').textContent = '예보 없음';
  } else {
    $('vent').textContent = hourLabel(v.hour);
    const cost = v.pct_of_today_heating ? `오늘 난방의 약 ${f1(v.pct_of_today_heating[0])}–${f1(v.pct_of_today_heating[1])}%` : `${f1(v.kwh_10min[0])}–${f1(v.kwh_10min[1])} kWh`;
    const act = v.status === 'ok' ? `${hourLabel(v.hour)}에 10분 맞통풍 환기를 권합니다.` : '미세먼지가 높습니다. 가장 낮은 이 시각에 5분 이내로만 환기하세요.';
    $('vent-detail').innerHTML = `PM2.5 ${f0(v.pm25)} · PM10 ${f0(v.pm10)} µg/m³ · ${f1(v.temp_c)}°C · 열손실 ${cost}<span class="action">${act}</span>`;
  }

  // week chart
  const W = 720, H = 220, pad = 34, n = g.week.length, bw = (W - pad * 2) / n;
  const max = Math.max(1, ...g.week.map(w => Math.max(w.heating_kwh.high, w.normal_hdd * g.inputs.area_m2 * g.archetype.slope_b.median)));
  const y = k => H - 30 - (H - 60) * k / max;
  let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="7일 난방 수요">`;
  g.week.forEach((w, i) => {
    const x = pad + i * bw, k = w.heating_kwh.median, nk = w.normal_hdd * g.inputs.area_m2 * g.archetype.slope_b.median;
    svg += `<rect x="${x + bw * 0.2}" y="${y(k)}" width="${bw * 0.6}" height="${H - 30 - y(k)}" fill="#3f8f86" rx="3"/>`;
    svg += `<line x1="${x + bw * 0.12}" x2="${x + bw * 0.88}" y1="${y(nk)}" y2="${y(nk)}" stroke="#b56e35" stroke-width="2" stroke-dasharray="5 4"/>`;
    svg += `<text x="${x + bw / 2}" y="${y(k) - 6}" text-anchor="middle" font-size="12" fill="#1e363c">${f0(k)}</text>`;
    svg += `<text x="${x + bw / 2}" y="${H - 12}" text-anchor="middle" font-size="12" fill="#58676b">${day(w.date)} · ${f1(w.mean_c)}°</text>`;
  });
  $('week').innerHTML = svg + '</svg>';
  const wk = g.week_vs_normal_pct;
  $('week-summary').textContent = wk == null ? '' : `다음 7일 난방 수요는 평년 대비 ${pct(wk)}입니다.`;

  $('hours').innerHTML = (v.hours || []).map(r => `<div class="${r.hour === v.hour ? 'best' : r.ok ? 'ok' : 'bad'}"><span>${r.hour}시</span><b>${f0(r.pm25)}</b>${f1(r.temp_c)}°</div>`).join('');

  const a = g.assumptions;
  $('assumptions').textContent = `가정: 실내 ${a.indoor_c}°C, 천장고 ${a.ceiling_m}m, 10분 환기 = 공기 ${a.exchanges_per_10min.join('–')}회 교체. 유형 기본값: 난방 기울기 ${g.archetype.slope_b.median.toFixed(4)} kWh/㎡·°C·일(${g.inputs.year_built >= 2015 ? '2015년 이후' : '2015년 이전'} 준공 ${g.archetype.slope_b.n}곳 중앙값), 균형온도 ${g.archetype.tb_c}°C.`;
  const src = g.sources || {};
  $('sources').textContent = `자료: ${src.forecast}, ${src.air_quality}, ${src.normals} · 위치 ${src.location} · 계산 ${src.retrieved}`;
}

async function load() {
  const q = new URLSearchParams(new FormData($('form')));
  if (!q.get('price')) q.delete('price');
  $('status').textContent = '예보를 불러오는 중입니다…'; $('error').textContent = '';
  try {
    const res = await fetch('/api/apt-guide?' + q);
    const g = await res.json();
    if (!res.ok) throw new Error(g.error || res.status);
    render(g);
    $('status').textContent = `${g.inputs.today} 기준 · ${g.inputs.area_m2}㎡ · ${g.inputs.year_built}년 준공 · ${g.inputs.tenure}`;
  } catch (e) {
    $('status').textContent = '';
    $('error').textContent = '계산하지 못했습니다: ' + e.message;
  }
}

$('form').addEventListener('submit', e => { e.preventDefault(); load(); });
load();
