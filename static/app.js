// Дашборд индекса влияния. Данные: /api/digest (сегодня), /api/history (индекс по дням с 2021 года),
// /api/explain (что двигало индекс на выбранном отрезке). Считает всё движок на правилах из core/.
let DATA = null, HIST = null, EX = null, period = null, sel = null, VIS = [], shown = 30, pollTimer = null, explainSeq = 0;
const $ = (id) => document.getElementById(id);
// Сессия закончилась (или куки нет): любой запрос к API с ответом 401 ведёт на страницу входа.
const _fetch = window.fetch.bind(window);
window.fetch = async (...a) => { const r = await _fetch(...a); if (r.status === 401) location.replace('/login'); return r; };
const fmt =(x, d = 1) => (x > 0 ? '+' : x < 0 ? '−' : '') + Math.abs(x).toFixed(d).replace('.', ',');
const cls = (x) => x > 0.5 ? 'pos' : x < -0.5 ? 'neg' : 'neu';
const state = (x) => x <= -3 ? 'Высокий риск' : x < -0.5 ? 'Умеренный риск' : x < 0.5 ? 'Нейтрально' : x < 3 ? 'Умеренная возможность' : 'Благоприятно';
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const nf = (x, d = 1) => Number(x).toLocaleString('ru-RU', { minimumFractionDigits: d, maximumFractionDigits: d });
const dt = (s) => `${s.slice(8, 10)}.${s.slice(5, 7)} ${s.slice(11, 16)}`;

// ---------- текущее значение ----------
function renderIndex() {
  const v = DATA.index;
  const idx = $('idx'); idx.textContent = fmt(v, 1); idx.className = 'big ' + cls(v);
  const st = $('state'); st.textContent = state(v); st.className = 'state bg-' + cls(v);
  $('mark').style.left = ((v + 5) / 10 * 100) + '%';
  const s = DATA.series, prev = s.length > 1 ? s[s.length - 2].value : v;
  $('delta').textContent = 'Изменение за сутки: ' + fmt(v - prev, 1) + ' · за 30 дней: ' + fmt(v - s[0].value, 1);
  const c = DATA.counts;
  $('counts').innerHTML = `<div><b>${c.today}</b>новостей сегодня</div><div><b>${c.relevant}</b>касаются компании</div><div><b>${c.total}</b>всего в базе</div>`;
  const d = v - prev, trend = d < -0.3 ? 'за сутки ситуация ухудшилась' : d > 0.3 ? 'за сутки ситуация улучшилась' : 'за сутки заметных изменений нет';
  $('explain').textContent = `Индекс показывает, насколько внешняя обстановка сейчас благоприятна для компании: чем ближе к −5, тем выше риск, чем ближе к +5, тем больше возможностей. ` +
    `Сейчас ${fmt(v)}: ${state(v).toLowerCase()}, ${trend}. ` +
    `Из ${nf(c.total, 0)} новостей в базе компании касаются ${nf(c.relevant, 0)}, остальные система отсеивает как не относящиеся к ней.`;
}

// ---------- период и детализация ----------
const DAY = 864e5;
const parse = (s) => Date.UTC(+s.slice(0, 4), +s.slice(5, 7) - 1, +s.slice(8, 10));
const iso = (ms) => new Date(ms).toISOString().slice(0, 10);
const ruDate = (s) => `${s.slice(8, 10)}.${s.slice(5, 7)}.${s.slice(0, 4)}`;
const MONTHS = ['январь', 'февраль', 'март', 'апрель', 'май', 'июнь', 'июль', 'август', 'сентябрь', 'октябрь', 'ноябрь', 'декабрь'];
const MON3 = ['янв', 'фев', 'мар', 'апр', 'май', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];
// До 45 дней: по дням. От 45 дней до 36 месяцев: по месяцам. Дольше 36 месяцев: по годам.
const granOf = (from, to) => { const n = (parse(to) - parse(from)) / DAY + 1; return n <= 45 ? 'day' : n <= 1095 ? 'month' : 'year'; };
const GRAN_NAME = { day: 'Дневной', month: 'Месячный', year: 'Годовой' };
const keyOf = (d, g) => g === 'day' ? d : g === 'month' ? d.slice(0, 7) : d.slice(0, 4);
const labelOf = (b) => b.g === 'day' ? ruDate(b.key) : b.g === 'month' ? `${MONTHS[+b.key.slice(5, 7) - 1]} ${b.key.slice(0, 4)}` : `${b.key} год`;
const shortOf = (b) => b.g === 'day' ? b.key.slice(8, 10) + '.' + b.key.slice(5, 7) : b.g === 'month' ? `${MON3[+b.key.slice(5, 7) - 1]} ${b.key.slice(2, 4)}` : b.key;

function bucketsAll(g) {
  HIST._b = HIST._b || {};
  if (HIST._b[g]) return HIST._b[g];
  const out = []; let cur = null;
  HIST.days.forEach((d, i) => {
    const k = keyOf(d, g);
    if (!cur || cur.key !== k) { cur = { key: k, g, from: d, to: d, vals: [] }; out.push(cur); }
    cur.to = d; cur.vals.push(HIST.values[i]);
  });
  out.forEach((b) => { b.value = b.vals.reduce((a, c) => a + c, 0) / b.vals.length; b.min = Math.min(...b.vals); b.max = Math.max(...b.vals); });
  return HIST._b[g] = out;
}
const isPartial = (b) => {
  if (b.g === 'day') return false;
  const y = +b.key.slice(0, 4), m = b.g === 'month' ? +b.key.slice(5, 7) : 12;
  const end = iso(Date.UTC(y, m, 0)); return b.to < end;
};

function setPeriod(from, to, presetBtn) {
  const first = HIST.days[0], last = HIST.days[HIST.days.length - 1];
  if (from < first) from = first; if (to > last) to = last; if (from > to) from = to;
  period = { from, to }; sel = null;
  $('dfrom').value = from; $('dto').value = to;
  document.querySelectorAll('#presets .tab').forEach((t) => t.classList.toggle('on', t === presetBtn));
  chart(); loadExplain();
}

// ---------- график ----------
const W = 760, H = 300, L = 44, R = 14, T = 14, B = 30;
function chart() {
  if (!HIST || !period) return;
  const g = granOf(period.from, period.to), all = bucketsAll(g);
  VIS = all.map((b, i) => ({ b, i })).filter(({ b }) => b.to >= period.from && b.from <= period.to);
  const n = VIS.length;
  $('gran').textContent = `${GRAN_NAME[g]} · ${n} ${g === 'day' ? 'дн.' : g === 'month' ? 'мес.' : 'г.'}`;
  const maxAbs = Math.max(...VIS.map(({ b }) => Math.abs(b.value)), 0.5);
  const m = Math.min(5, Math.max(1.5, Math.ceil(maxAbs * 1.2 * 2) / 2));
  const x = (i) => L + (W - L - R) * (n > 1 ? i / (n - 1) : 0.5);
  const y = (v) => T + (H - T - B) * (1 - (v + m) / (2 * m));
  chart.x = x; chart.y = y; chart.m = m;
  let grid = '';
  [-m, -m / 2, 0, m / 2, m].forEach((t) => {
    grid += `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}" stroke="${t === 0 ? '#A7A7A7' : '#E1E1E1'}"/><text x="${L - 6}" y="${y(t) + 4}" font-size="11" fill="#646464" text-anchor="end">${nf(t, t % 1 ? 1 : 0)}</text>`;
  });
  const pts = VIS.map(({ b }, i) => `${x(i).toFixed(1)} ${y(b.value).toFixed(1)}`);
  const line = n > 1 ? 'M' + pts.join(' L') : `M${L} ${y(VIS[0].b.value)} L${W - R} ${y(VIS[0].b.value)}`;
  const area = n > 1 ? line + ` L${x(n - 1)} ${y(0)} L${x(0)} ${y(0)} Z` : '';
  const step = Math.max(1, Math.ceil(n / 7));
  let lab = '', dots = '';
  VIS.forEach(({ b }, i) => {
    if (i % step === 0 || i === n - 1) lab += `<text x="${x(i)}" y="${H - 9}" font-size="11" fill="#646464" text-anchor="${i === 0 ? 'start' : i === n - 1 ? 'end' : 'middle'}">${shortOf(b)}</text>`;
    const picked = sel && sel.key === b.key && sel.g === b.g;
    if (n <= 60 || picked) dots += `<circle cx="${x(i)}" cy="${y(b.value)}" r="${picked ? 7 : 3.5}" fill="${picked ? '#FF760D' : '#fff'}" stroke="#FF760D" stroke-width="2"/>`;
  });
  $('chart').innerHTML = grid + `<path d="${area}" fill="#FCB018" fill-opacity=".2"/><path d="${line}" fill="none" stroke="#FF760D" stroke-width="2.4" stroke-linejoin="round"/>${dots}${lab}<g id="hv"></g>`;
}

function pickIndex(ev) {
  const rect = $('chart').getBoundingClientRect(), n = VIS.length;
  const sx = (ev.clientX - rect.left) / rect.width * W;
  return n > 1 ? Math.max(0, Math.min(n - 1, Math.round((sx - L) / ((W - L - R) / (n - 1))))) : 0;
}
function hover(ev) {
  if (!VIS.length) return;
  const i = pickIndex(ev), { b, i: gi } = VIS[i], all = bucketsAll(b.g), prev = gi > 0 ? all[gi - 1] : null;
  const cx = chart.x(i), cy = chart.y(b.value);
  $('hv').innerHTML = `<line x1="${cx}" x2="${cx}" y1="${T}" y2="${H - B}" stroke="#262626" stroke-dasharray="3 3"/><circle cx="${cx}" cy="${cy}" r="6" fill="#FF760D" stroke="#fff" stroke-width="2"/>`;
  const d = prev ? b.value - prev.value : null;
  const rangeTxt = b.g === 'day' ? '' : `<div class="mut">внутри периода: от ${fmt(b.min)} до ${fmt(b.max)}</div>`;
  const prevTxt = prev
    ? `<div>Предыдущий период (${labelOf(prev)}): <b>${fmt(prev.value, 2)}</b> <span class="${d >= 0 ? 'up' : 'down'}">${d >= 0 ? '▲' : '▼'} ${fmt(d, 2)}</span></div>`
    : `<div class="mut">Предыдущего периода нет: данные с ${ruDate(HIST.days[0])}</div>`;
  const tip = $('tip'); tip.hidden = false;
  tip.innerHTML = `<b>${labelOf(b)}</b>${isPartial(b) ? ' <span class="mut">(период не закончен)</span>' : ''}<div class="tv">${fmt(b.value, 2)} <span class="mut">${state(b.value)}</span></div>${prevTxt}${rangeTxt}<div class="mut">Нажмите, чтобы увидеть, что повлияло</div>`;
  const rect = $('chart').getBoundingClientRect(), px = cx / W * rect.width;
  tip.style.left = (px > rect.width * 0.62 ? px - tip.offsetWidth - 14 : px + 14) + 'px';
  tip.style.top = '8px';
}
function leave() { $('tip').hidden = true; if ($('hv')) $('hv').innerHTML = ''; }
function pick(ev) {
  if (!VIS.length) return;
  sel = VIS[pickIndex(ev)].b; chart(); loadExplain();
}

// ---------- что повлияло ----------
async function loadExplain() {
  const r = sel ? { from: sel.from, to: sel.to } : period, seq = ++explainSeq;
  const ex = await (await fetch(`/api/explain?start=${r.from}&end=${r.to}`)).json();
  if (seq !== explainSeq) return;
  EX = ex;
  const name = sel ? `<b>${labelOf(sel)}</b>` : `<b>${ruDate(r.from)} – ${ruDate(r.to)}</b>`;
  $('rangebar').innerHTML = `<span>Что повлияло: ${name}</span><span>среднее <b class="${cls(ex.mean)}">${fmt(ex.mean, 2)}</b></span>` +
    `<span>от <b>${fmt(ex.min, 2)}</b> до <b>${fmt(ex.max, 2)}</b></span><span>${ex.days} дн.</span>` +
    (sel ? '<button class="btn" id="unsel">Весь выбранный период</button>' : '');
  if (sel) $('unsel').addEventListener('click', () => { sel = null; chart(); loadExplain(); });
  renderBreakdown();
}
function renderBreakdown() {
  if (!EX) return;
  $('cats').innerHTML = EX.categories.map((c) => {
    const w = Math.min(50, Math.abs(c.value) / 5 * 50), left = c.value < 0 ? 50 - w : 50;
    return `<div class="bar-row"><span>${c.name}</span><div class="bar-track"><div class="bar-fill bg-${cls(c.value)}" style="left:${left}%;width:${w}%"></div></div><span class="num ${cls(c.value)}">${fmt(c.value)}</span></div>`;
  }).join('');
  $('contribs').innerHTML = EX.contribs.slice(0, 8).map((c) => {
    const inFeed = c.kind === 'event' && DATA.events.some((e) => e.id === c.id);
    const meta = c.kind === 'event'
      ? `Событие · ${c.cat} · ${ruDate(c.date.slice(0, 10))} · оценка ${fmt(c.impact)}${c.source ? ' · ' + esc(c.source) : ''}`
      : `Показатель · ${c.cat}`;
    return `<div class="contrib"><div>${inFeed ? `<a href="#ev-${esc(c.id)}" data-ev="${esc(c.id)}">${esc(c.title)}</a>` : esc(c.title)}` +
      `${c.link ? `<a class="src" href="${esc(c.link)}" target="_blank" rel="noopener">источник ↗</a>` : ''}<small>${meta}</small></div>` +
      `<div class="num ${cls(c.points)}">${fmt(c.points, 2)}</div></div>`;
  }).join('') || '<p class="note">В этом периоде нет событий, заметно двигавших индекс.</p>';
  $('contribs').querySelectorAll('[data-ev]').forEach((a) => a.addEventListener('click', (e) => { e.preventDefault(); openEvent(a.dataset.ev); }));
}
function renderCover() {
  const c = HIST.coverage, years = Object.entries(c.by_year);
  const thin = years.filter(([, n]) => n < 60).map(([y]) => y);
  $('cover').innerHTML = `Новости в базе: <b>${nf(c.total, 0)}</b> (${years.map(([y, n]) => `${y}: ${n}`).join(', ')}). ` +
    `Архив новостей загружен за ${HIST.weeks_done} из ${HIST.weeks_total} недель (издания Кыргызстана, GDELT, только заголовки). ` +
    (thin.length ? `<b>За ${thin.join(', ')} новостей мало: индекс за эти годы опирается в основном на золото, нефть и погоду.</b> ` : '') +
    'Курс доллара в индекс входит только по накопленной истории.';
}

// ---------- показатели и погода ----------
function spark(vals, color) {
  if (!vals || vals.length < 2) return '';
  const mn = Math.min(...vals), mx = Math.max(...vals), w = 100, h = 40;
  const pts = vals.map((v, i) => `${(i / (vals.length - 1) * w).toFixed(1)},${(h - 4 - (mx === mn ? 0.5 : (v - mn) / (mx - mn)) * (h - 8)).toFixed(1)}`).join(' ');
  return `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none"><polyline points="${pts}" fill="none" stroke="${color}" stroke-width="1.6" vector-effect="non-scaling-stroke"/></svg>`;
}
function renderTiles() {
  const t = DATA.tiles.map((m) => {
    const up = m.day >= 0, col = m.id === 'brent' ? (up ? '#E22D00' : '#00948D') : (up ? '#00948D' : '#E22D00');
    return `<div class="tile"><div class="t-l">${m.label}, ${m.unit}</div>
      <div class="t-v">${nf(m.value, m.value > 1000 ? 1 : 2)}</div>
      <div class="t-s" style="color:${col}">${up ? '▲' : '▼'} ${nf(Math.abs(m.day), 2)}% за день</div>
      <div class="t-n">${m.norm !== null ? `${fmt(m.norm)}% к норме 30 дней` : 'копим историю для индекса'}</div>
      ${spark(m.spark, '#FF760D')}</div>`;
  });
  const w = DATA.weather.map((p) => `<div class="tile weather"><div class="t-l">${esc(p.label)}</div>
      <div class="t-v">${p.temp > 0 ? '+' : ''}${p.temp}°<small> ветер ${p.wind} м/с</small></div>
      <div class="t-s">мин. за 3 дня ${p.min3}°</div>
      <div class="t-n ${p.snow3 >= 3 ? 'warn' : ''}">снег за 3 дня: ${nf(p.snow3, 1)} см</div></div>`);
  $('tiles').innerHTML = t.concat(w).join('');
}

// ---------- лента ----------
const open = new Set();
function initFilters() {
  const keep = (sel_, html) => { const v = sel_.value; sel_.innerHTML = html; sel_.value = v; };
  keep($('fcat'), '<option value="">Все категории</option>' + DATA.cats.map((c) => `<option>${c}</option>`).join(''));
  keep($('fdep'), '<option value="">Все подразделения</option>' + DATA.departments.map((c) => `<option>${esc(c)}</option>`).join(''));
  const srcs = [...new Set(DATA.events.map((e) => e.source))].sort();
  keep($('fsrc'), '<option value="">Все источники</option>' + srcs.map((c) => `<option>${esc(c)}</option>`).join(''));
}
function filtered() {
  let list = DATA.events;
  const q = $('q').value.trim().toLowerCase();
  if (q) list = list.filter((e) => (e.title + ' ' + e.text).toLowerCase().includes(q));
  if ($('fcat').value) list = list.filter((e) => e.cats[$('fcat').value] > 0);
  if ($('fdep').value) list = list.filter((e) => e.depts.includes($('fdep').value));
  if ($('fsrc').value) list = list.filter((e) => e.source === $('fsrc').value);
  if ($('fcrit').classList.contains('on')) list = list.filter((e) => Math.abs(e.impact) >= 3);
  if ($('ftoday').classList.contains('on')) list = list.filter((e) => e.date.slice(0, 10) === DATA.generated.slice(0, 10));
  return list.slice().sort((a, b) => Math.abs(b.impact) - Math.abs(a.impact) || b.date.localeCompare(a.date));
}
function feed() {
  const list = filtered();
  $('feed').innerHTML = list.slice(0, shown).map((e) => {
    const k = e.impact <= -3 ? 'crit' : e.impact >= 3 ? 'opp' : '';
    const top = Object.entries(e.cats).filter(([, n]) => n > 0).sort((a, b) => b[1] - a[1]);
    return `<div class="ev ${k} ${open.has(e.id) ? 'open' : ''}" id="ev-${esc(e.id)}" data-id="${esc(e.id)}">
      <div class="ev-top"><div class="score ${cls(e.impact)}">${fmt(e.impact)}</div>
        <div><div class="ev-title">${esc(e.title)}</div><div class="ev-meta">${esc(e.source)} · ${dt(e.date)}</div>
        ${top.map(([n, v]) => `<span class="tag hi">${n} ${v}</span>`).join('')}</div>
        <span class="tag">${e.tone}</span></div>
      <div class="detail">${e.text ? `<p>${esc(e.text)}</p>` : ''}
        <p><b>Почему такая оценка.</b> ${esc(e.explanation)}</p>
        <div class="cats">${Object.entries(e.cats).map(([n, v]) => `<div class="cat">${n}<b>${v}</b></div>`).join('')}</div>
        <p><b>Затронуты:</b> ${e.depts.map(esc).join('; ') || '—'}</p>
        <p class="ev-meta">Релевантность R = ${String(e.R).replace('.', ',')}${e.link ? ` · <a href="${esc(e.link)}" target="_blank" rel="noopener">Открыть источник ↗</a>` : ''}</p></div></div>`;
  }).join('') || '<p class="note">Нет событий по выбранным фильтрам (в ленте события за последние 90 дней).</p>';
  $('more').hidden = list.length <= shown;
  $('more').textContent = `Показать ещё (${Math.max(0, list.length - shown)})`;
  $('feed').querySelectorAll('.ev').forEach((el) => el.addEventListener('click', (e) => {
    if (e.target.closest('a')) return;
    const id = el.dataset.id; open.has(id) ? open.delete(id) : open.add(id); el.classList.toggle('open');
  }));
}
function openEvent(id) {
  ['q', 'fcat', 'fdep', 'fsrc'].forEach((k) => ($(k).value = ''));
  ['fcrit', 'ftoday'].forEach((k) => $(k).classList.remove('on'));
  const i = filtered().findIndex((e) => e.id === id);
  if (i >= shown) shown = i + 1;
  open.add(id); feed();
  const el = $('ev-' + id); if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' });
}


// ---------- статус и загрузка ----------
function renderStatus() {
  const s = DATA.status;
  $('gen').textContent = s.running ? 'Собираю новости…' : s.last_run ? `Обновлено ${dt(s.last_run)}` : '';
  $('refresh').disabled = !!s.running; $('refresh').classList.toggle('spin', !!s.running);
  $('foot').innerHTML = `Прототип. Ядро оценки — правила, словари и таблица влияния (core/rules.py), без внешнего ИИ. ` +
    `Источники: ${s.sources.map(esc).join(', ')}; архив новостей — GDELT (издания Кыргызстана, только заголовки); котировки — Yahoo Finance, курс — open.er-api.com, погода — Open-Meteo. Сбор раз в час.` +
    (s.errors?.length ? `<br>Сейчас недоступны: ${s.errors.map(esc).join(', ')}` : '');
  clearTimeout(pollTimer);
  if (s.running) pollTimer = setTimeout(load, 4000);
}
async function load() {
  DATA = await (await fetch('/api/digest')).json();
  renderStatus(); renderIndex(); renderTiles(); initFilters(); feed();
  if (DATA.status.running && HIST) return;                   // во время сбора историю не пересчитываем
  const first = !HIST;
  HIST = await (await fetch('/api/history')).json();         // первый расчёт за все годы занимает пару секунд
  $('chartmsg').hidden = true; renderCover();
  if (first) {
    $('dfrom').min = $('dto').min = HIST.days[0]; $('dfrom').max = $('dto').max = HIST.days[HIST.days.length - 1];
    presetClick($('presets').querySelector('[data-d="30"]'));
  } else { chart(); loadExplain(); }
}
function presetClick(b) {
  const d = +b.dataset.d, last = HIST.days[HIST.days.length - 1];
  setPeriod(d === 0 ? HIST.days[0] : iso(parse(last) - (d - 1) * DAY), last, b);
}

$('presets').addEventListener('click', (e) => { const b = e.target.closest('.tab'); if (b && HIST) presetClick(b); });
['dfrom', 'dto'].forEach((k) => $(k).addEventListener('change', () => { if (HIST && $('dfrom').value && $('dto').value) setPeriod($('dfrom').value, $('dto').value, null); }));
$('chart').addEventListener('mousemove', hover);
$('chart').addEventListener('mouseleave', leave);
$('chart').addEventListener('click', pick);
['fcat', 'fdep', 'fsrc'].forEach((k) => $(k).addEventListener('change', () => { shown = 30; feed(); }));
$('q').addEventListener('input', () => { shown = 30; feed(); });
['fcrit', 'ftoday'].forEach((k) => $(k).addEventListener('click', () => { $(k).classList.toggle('on'); shown = 30; feed(); }));
$('more').addEventListener('click', () => { shown += 30; feed(); });
$('logout').addEventListener('click', async () => {
  await fetch('/api/logout', { method: 'POST' });
  location.replace('/login');
});
$('refresh').addEventListener('click', async () => {
  const r = await (await fetch('/api/refresh', { method: 'POST' })).json();
  if (!r.started) { $('gen').textContent = 'Сбор уже идёт или был недавно (не чаще раза в 10 минут)'; return; }
  DATA.status.running = true; renderStatus();
});
// ---------- вкладки: теория, параметры, данные ----------
let TH = null, view = 'main';
const VIEWS = ['main', 'depts', 'theory', 'params', 'data'];
let deptDays = 7;
const f1 = (x, d = 2) => Number(x).toLocaleString('ru-RU', { minimumFractionDigits: d, maximumFractionDigits: d });
const sg = (x) => x > 0 ? '+' : x < 0 ? '−' : '';

async function route() {
  const v = (location.hash || '#main').slice(1);
  view = VIEWS.includes(v) ? v : 'main';
  VIEWS.forEach((n) => ($('view-' + n).hidden = n !== view));
  document.querySelectorAll('#nav a').forEach((a) => a.classList.toggle('on', a.dataset.v === view));
  window.scrollTo(0, 0);
  if (view === 'theory' || view === 'params') {
    if (!TH) TH = await (await fetch('/api/theory')).json();
    view === 'theory' ? renderTheory() : renderParams();
  }
  if (view === 'data') renderDataView();
  if (view === 'depts') renderDepts();
}

async function renderDepts() {
  const box = $('view-depts');
  if (!box.innerHTML) box.innerHTML = '<h1>Подразделения</h1><p class="sub">Загрузка…</p>';
  const r = await (await fetch(`/api/departments?days=${deptDays}`)).json();
  const list = r.departments;
  const worst = list.filter((d) => d.value <= -0.5).length, best = list.filter((d) => d.value >= 0.5).length;
  box.innerHTML = `
  <h1>Подразделения</h1>
  <p class="sub">Тот же индекс, но по каждому подразделению отдельно: считаются только события, которые его касаются. Сверху те, кому сейчас сложнее всего.</p>
  <p>Сейчас под давлением новостей <b>${worst}</b> подразделений, в выигрыше <b>${best}</b>. Значение от −5 до +5 считается теми же формулами и затуханием, что и общий индекс (вкладка «Как считается»), но без внешних показателей: золото, нефть и курс на подразделения не раскладываются.</p>
  <div class="tabs" id="dtabs">
    <button class="tab ${deptDays === 7 ? 'on' : ''}" data-d="7">События за 7 дней</button>
    <button class="tab ${deptDays === 30 ? 'on' : ''}" data-d="30">За 30 дней</button>
  </div>
  <div class="dgrid">${list.map((d) => {
    const w = Math.min(50, Math.abs(d.value) / 5 * 50), left = d.value < 0 ? 50 - w : 50;
    return `<div class="dcard">
      <div class="dtop"><span class="dname">${esc(d.name)}</span><span class="num ${cls(d.value)}">${fmt(d.value, 2)}</span></div>
      <div class="bar-track"><div class="bar-fill bg-${cls(d.value)}" style="left:${left}%;width:${w}%"></div></div>
      <div class="dscale">${[-5, -4, -3, -2, -1, 0, 1, 2, 3, 4, 5].map((v) => `<span style="left:${(v + 5) * 10}%">${v > 0 ? '+' + v : v < 0 ? '−' + Math.abs(v) : 0}</span>`).join('')}</div>
      <div class="dmeta">${d.count ? `${d.count} событий (${d.neg} негативных, ${d.pos} позитивных)` : 'событий за период нет'}</div>
      ${d.top.length ? `<ul class="dtopl">${d.top.map((t) => `<li><span class="${cls(t.points)}">${fmt(t.points, 2)}</span> ${esc(t.title)}${t.link ? ` <a href="${esc(t.link)}" target="_blank" rel="noopener">↗</a>` : ''}</li>`).join('')}</ul>` : ''}
    </div>`;
  }).join('')}</div>`;
  $('dtabs').addEventListener('click', (e) => {
    const b = e.target.closest('.tab'); if (!b) return;
    deptDays = +b.dataset.d; renderDepts();
  });
}

function renderTheory() {
  const days = TH.weight_by_age_days;
  const catRows = TH.categories.map((c) => `<tr><td>${c.name}</td><td class="r">${f1(c.weight)}</td><td class="r">${c.halflife}</td>` +
    days.map((d) => `<td class="r">${Math.round(100 * Math.pow(2, -d / c.halflife))}%</td>`).join('') +
    `<td class="r">${Math.round(c.halflife * Math.log2(10))}</td></tr>`).join('');
  $('view-theory').innerHTML = `
  <h1>Как считается индекс</h1>
  <p class="sub">Каждая оценка получена по правилам и объясняется числами. Ниже вся цепочка от новости до индекса, веса и дни взяты прямо из кода (core/rules.py).</p>

  <div class="steps">
    <div class="step"><span class="n">1</span><b>Релевантность</b>Касается ли новость компании.</div>
    <div class="step"><span class="n">2</span><b>Оценка новости</b>Знак, сила, категории, подразделения.</div>
    <div class="step"><span class="n">3</span><b>Вклад события</b>Вес категории и затухание по дням.</div>
    <div class="step"><span class="n">4</span><b>Индекс</b>Сумма вкладов, сжатая до −5…+5.</div>
  </div>

  <h2>1. Релевантность: касается ли новость компании</h2>
  <p>Система ищет в заголовке и тексте маркеры из трёх словарей разной силы и комбинирует их как независимые признаки:</p>
  <div class="formula">R = 1 − (1 − w₁) · (1 − w₂) · … · (1 − wₙ)</div>
  <ul>
    <li><b>предмет из таблицы влияния</b> (золото, электроснабжение, перевалы и т. д.): вес w от ${f1(Math.min(...TH.subjects.map((s) => s.rel)))} до ${f1(Math.max(...TH.subjects.map((s) => s.rel)))};</li>
    <li><b>прямые маркеры</b> (название компании, Джеруй, Талас): ${TH.markers.direct.map((m) => `«${m.word}» ${f1(m.w)}`).join(', ')};</li>
    <li><b>отраслевые маркеры</b> (недропользование, рудник, лицензия, перевал…): ${f1(Math.min(...TH.markers.industry.map((m) => m.w)))}–${f1(Math.max(...TH.markers.industry.map((m) => m.w)))};</li>
    <li><b>макро-маркеры</b> (курс, ставка, пошлина, ЕАЭС…): ${f1(TH.markers.macro[0].w)};</li>
    <li>если рядом «посторонние» слова (чемпионат, концерт, фестиваль…), R умножается на ${f1(TH.offtopic_factor)}.</li>
  </ul>
  <div class="callout">Порог: R ≥ ${f1(TH.rel_threshold)}. Ниже порога новость «не касается компании» и получает 0 по всем полям, в индекс не попадает.</div>

  <h2>2. Оценка новости</h2>
  <h3>Знак</h3>
  <p>Знак задаёт не слово «вырос», а <b>предмет × направление</b>. Рост цены золота это плюс, подорожание дизеля или тарифов это минус, закрытие перевала это минус. Если перед словом стоит «не», знак меняется на противоположный.</p>
  <h3>Сила M от 1 до 5</h3>
  <div class="formula">M = базовая сила предмета
    + 1, если есть усилитель («рекорд», «резко», «закрыт», «веерные»…)
    + до 1 за каждое дополнительное слово-сигнал (по 0,5)
    + размер изменения: ≥1% даёт 0,5, ≥3% даёт 1, ≥8% даёт 1,5
    × 0,6, если это прогноз или намерение («может», «планируется»)</div>
  <h3>Влияние события I от −5 до +5</h3>
  <div class="formula">I = знак · min(5, M · R · k)</div>
  <p>k — чувствительность компании к предмету (например, курс доллара влияет слабее золота). У хороших новостей про дороги, регулирование и социальную сферу дополнительный множитель меньше единицы: риск перевешивает возможность. Если в новости найдено несколько предметов, берётся самый сильный плюс 25% от остальных.</p>
  <h3>Категории риска от 0 до 5 и подразделения</h3>
  <div class="formula">категория = сила_категории_предмета · (0,4 + 0,15·M) · (0,5 + 0,5·R)</div>
  <p>Подразделения берутся из таблицы «предмет → подразделения» (18 штук из справочника компании).</p>

  <h2>3. Вклад события в индекс: по какому весу и за сколько дней</h2>
  <p>Каждое событие относится к своей главной категории. Её <b>вес W</b> показывает важность категории для компании, а <b>период полураспада T</b> говорит, за сколько дней вклад события уменьшается вдвое.</p>
  <div class="formula">вклад = W · (|I|² / 5) · знак · 2^(−возраст_в_днях / T) · ${f1(TH.same_subject_decay)}^n</div>
  <ul>
    <li><b>|I|²/5:</b> сила важнее количества. Событие ±5 весит полностью, ±2 в 2,5 раза меньше, ±1 в 5 раз меньше. Так десятки слабых новостей не перебивают одно серьёзное.</li>
    <li><b>2^(−возраст/T):</b> затухание. Новость «живёт» дни, а не вечно.</li>
    <li><b>${f1(TH.same_subject_decay)}^n:</b> одна и та же тема в нескольких СМИ не считается много раз. Самое сильное событие темы идёт с весом 1, следующее 0,5, затем 0,25.</li>
    <li>События старше ${TH.window_days} дней вклада не дают.</li>
  </ul>
  <div class="tbl-wrap"><table>
    <tr><th>Категория</th><th class="r">Вес W</th><th class="r">T, дней</th>${days.map((d) => `<th class="r">через ${d} дн.</th>`).join('')}<th class="r">до 10%, дней</th></tr>
    ${catRows}</table></div>
  <p class="note">В ячейках: сколько процентов исходного вклада остаётся через N дней. Например, снегопад (природный, T = 2) через неделю вносит около 9%, закон (политический, T = 14) через неделю ещё около 71%.</p>

  <h2>4. Индекс</h2>
  <div class="formula">Индекс = 5 · tanh( Σ вклады / Z ),   Z = ${f1(TH.z)}</div>
  <p>Функция tanh удерживает значение между −5 и +5. Константа Z подобрана так, что одно событие −5 в категории «Экономический» даёт индекс около −2. К вкладам событий добавляются <b>внешние показатели</b>: отклонение от нормы за 30 дней, умноженное на коэффициент и вес экономической категории.</p>
  <div class="formula">показатель = W_экономический · min(5, max(−5, знак · отклонение_% · коэффициент))</div>
  <div class="tbl-wrap"><table><tr><th>Показатель</th><th>Влияние роста</th><th class="r">Коэффициент</th></tr>
    ${TH.indicators.map((i) => `<tr><td>${esc(i.name)}</td><td>${i.sign > 0 ? 'плюс' : 'минус'}</td><td class="r">${f1(i.scale)}</td></tr>`).join('')}</table></div>
  <p>Индекс за любой день считается на конец этого дня по тем же формулам, поэтому история с 2021 года полностью воспроизводима.</p>

  <h2>Посчитайте сами</h2>
  <p>Введите заголовок новости и посмотрите, как система её оценит и как её вклад будет убывать по дням.</p>
  <div class="calc">
    <input type="text" id="c-title" value="Цена золота обновила максимум и выросла на 3% за сутки" aria-label="Заголовок новости">
    <input type="text" id="c-text" placeholder="Текст новости (необязательно)" aria-label="Текст новости">
    <button class="btn" id="c-run">Рассчитать</button>
    <div class="calc-out" id="c-out"></div>
  </div>`;
  $('c-run').addEventListener('click', calcRun);
  ['c-title', 'c-text'].forEach((k) => $(k).addEventListener('keydown', (e) => { if (e.key === 'Enter') calcRun(); }));
}

async function calcRun() {
  const q = new URLSearchParams({ title: $('c-title').value, text: $('c-text').value });
  const r = await (await fetch('/api/analyze?' + q)).json();
  if (!r.relevant) {
    $('c-out').innerHTML = `<div class="kv"><div>Релевантность R<b>${f1(r.R)}</b></div><div>Результат<b>не касается компании</b></div></div><p>${esc(r.explanation)}</p>`;
    return;
  }
  const cats = Object.entries(r.cats).filter(([, n]) => n > 0).map(([n, v]) => `${n} ${v}`).join(', ') || '—';
  let contrib = '';
  if (r.contrib) {
    const c = r.contrib;
    contrib = `<h3>Вклад в индекс по дням</h3>
      <p>Главная категория: <b>${c.cat}</b>, вес W = ${f1(c.weight)}, период полураспада T = ${c.halflife} дн. Эффективная сила |I|²/5 = ${f1(Math.abs(c.eff))}.</p>
      <div class="tbl-wrap"><table><tr><th>День после публикации</th>${c.points.map((p) => `<th class="r">${p.day}</th>`).join('')}</tr>
      <tr><td>Вклад, баллов индекса</td>${c.points.map((p) => `<td class="r ${cls(p.points)}">${sg(p.points)}${f1(Math.abs(p.points), 3)}</td>`).join('')}</tr></table></div>`;
  }
  $('c-out').innerHTML = `<div class="kv"><div>Релевантность R<b>${f1(r.R)}</b></div><div>Влияние I<b class="${cls(r.impact)}">${fmt(r.impact, 2)}</b></div><div>Тон<b>${r.tone}</b></div></div>
    <p><b>Категории:</b> ${cats}</p><p><b>Подразделения:</b> ${r.depts.map(esc).join('; ') || '—'}</p>
    <p><b>Почему так:</b> ${esc(r.explanation)}</p>${contrib}`;
}

function renderParams() {
  const sub = TH.subjects.map((s) => `<tr><td>${esc(s.name)}</td><td class="r">${f1(s.rel)}</td><td class="r">${s.base_m}</td><td class="r">${f1(s.k)}</td><td class="r">${f1(s.pos_k)}</td>` +
    `<td>${Object.entries(s.cats).map(([n, v]) => `${n} ${v}`).join(', ')}</td><td>${s.depts.map(esc).join('; ')}</td></tr>`).join('');
  const mk = (arr) => arr.map((m) => `${esc(m.word)} (${f1(m.w, 1)})`).join(', ');
  $('view-params').innerHTML = `
  <h1>Веса и параметры</h1>
  <p class="sub">Все числа, от которых зависит индекс. Страница читает их из кода, поэтому они всегда актуальны. Менять веса нужно в core/rules.py.</p>

  <h2>Категории риска</h2>
  <div class="tbl-wrap"><table><tr><th>Категория</th><th class="r">Вес W</th><th class="r">Полураспад T, дн.</th><th class="r">Вклад ослабнет до 10% за, дн.</th></tr>
  ${TH.categories.map((c) => `<tr><td>${c.name}</td><td class="r">${f1(c.weight)}</td><td class="r">${c.halflife}</td><td class="r">${Math.round(c.halflife * Math.log2(10))}</td></tr>`).join('')}</table></div>
  <div class="callout"><b>Обоснование (стартовое).</b> Экономика влияет сильнее всего и быстро «отыгрывается» рынком (W 0,30, T 3). Политика и законы меняют условия надолго (T 14). Технологические сбои (электричество, дороги) дают прямые потери, но устраняются за дни (T 5). Природные события резкие и краткие (T 2). Социальные эффекты накапливаются медленно (T 7). Веса стартовые и должны быть откалиброваны вместе с экспертами компании.</div>

  <h2>Общие константы</h2>
  <ul>
    <li>Z = ${f1(TH.z)}: калибровка, одно событие −5 в «Экономическом» даёт индекс около −2.</li>
    <li>Степень силы: ${TH.impact_power} (в индекс идёт |I|²/5).</li>
    <li>Повторы одной темы: каждый следующий вес × ${f1(TH.same_subject_decay)}.</li>
    <li>Порог релевантности: ${f1(TH.rel_threshold)}. Множитель «посторонних» слов: ${f1(TH.offtopic_factor)}.</li>
    <li>Окно учёта событий: ${TH.window_days} дней. Доля показателей в экономическом весе: ${f1(TH.ind_share, 1)}.</li>
  </ul>

  <h2>Таблица влияния «предмет → оценка»</h2>
  <p class="note">R-вес: вклад предмета в релевантность. M₀: базовая сила. k: чувствительность. «+×»: во сколько раз хорошая новость слабее плохой.</p>
  <div class="tbl-wrap"><table><tr><th>Предмет</th><th class="r">R-вес</th><th class="r">M₀</th><th class="r">k</th><th class="r">+×</th><th>Категории (сила 0–5)</th><th>Подразделения</th></tr>${sub}</table></div>

  <h2>Словари маркеров релевантности</h2>
  <p><b>Прямые:</b> ${mk(TH.markers.direct)}.</p>
  <p><b>Отраслевые:</b> ${mk(TH.markers.industry)}.</p>
  <p><b>Макро:</b> ${mk(TH.markers.macro)}.</p>

  <h2>Внешние показатели</h2>
  <div class="tbl-wrap"><table><tr><th>Показатель</th><th>Рост означает</th><th class="r">Коэффициент</th><th>Категория</th></tr>
  ${TH.indicators.map((i) => `<tr><td>${esc(i.name)}</td><td>${i.sign > 0 ? 'плюс' : 'минус'}</td><td class="r">${f1(i.scale)}</td><td>${i.cat}</td></tr>`).join('')}</table></div>`;
}

function renderDataView() {
  const c = HIST?.coverage, s = DATA?.status;
  $('view-data').innerHTML = `
  <h1>Данные и источники</h1>
  <p class="sub">Откуда берутся числа и какие у них ограничения.</p>
  <h2>Источники</h2>
  <div class="tbl-wrap"><table><tr><th>Что</th><th>Откуда</th><th>Как часто</th></tr>
    <tr><td>Новости сегодня</td><td>${s ? s.sources.map(esc).join(', ') : '—'} (ленты RSS)</td><td>раз в час</td></tr>
    <tr><td>История новостей</td><td>GDELT: издания Кыргызстана, только заголовки</td><td>разовая загрузка (history.py)</td></tr>
    <tr><td>Золото, нефть Brent</td><td>Yahoo Finance, дневные значения с 2021 года</td><td>раз в час</td></tr>
    <tr><td>Курс USD/KGS</td><td>open.er-api.com, история копится с запуска</td><td>раз в час</td></tr>
    <tr><td>Погода</td><td>Open-Meteo: у Джеруя и на перевале Тоо-Ашуу, прогноз и архив</td><td>раз в час</td></tr></table></div>
  <h2>Что сейчас в базе</h2>
  ${c ? `<p>Всего записей: <b>${nf(c.total, 0)}</b>. По годам: ${Object.entries(c.by_year).map(([y, n]) => `${y} — ${nf(n, 0)}`).join(', ')}. Архив новостей загружен за ${HIST.weeks_done} из ${HIST.weeks_total} недель.</p>` : '<p>Загрузка…</p>'}
  <div class="callout">В годы, где новостей мало, индекс опирается в основном на золото, нефть и погоду. Это видно по графику и указано под ним.</div>
  <h2>Как формируются события</h2>
  <ul>
    <li><b>Новость</b> оценивается по заголовку и тексту (для архива только по заголовку).</li>
    <li><b>Снегопад на перевале</b> (от 5 см за сутки) и <b>сильный мороз у рудника</b> (от −25 °C) создаются из данных погоды и оцениваются тем же движком; в прогнозе снег от 3 см за 3 дня.</li>
    <li><b>Показатели</b> (золото, нефть, курс) входят в индекс как отклонение от нормы за 30 дней.</li>
  </ul>
  <h2>Известные ограничения</h2>
  <ul>
    <li>Правила дают ложные срабатывания на общих новостях и не понимают иронию.</li>
    <li>Нет истории курса доллара до запуска, нет кыргызского языка.</li>
    <li>Проверка качества пока на учебной выборке, нужна разметка реальных новостей.</li>
  </ul>`;
}

window.addEventListener('hashchange', route);
route();
load().then(() => { if (view === 'data') renderDataView(); });
setInterval(() => { if (!DATA?.status.running) load(); }, 10 * 60 * 1000); // подтягиваем свежие данные раз в 10 минут
