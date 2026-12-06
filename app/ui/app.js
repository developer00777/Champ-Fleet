'use strict';
/* Champ Fleet desktop app — talks to app/server.py on 127.0.0.1:8765. No framework, no build step. */

const TOKEN = document.querySelector('meta[name="fleet-token"]').content;
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const ENVS = { core: 'This PC', aws: 'AWS Lab', mobile: 'Mobile', web: 'Web' };
const ENV_SUB = {
  core: 'Claude login, second brain, safety guard, Docker, disk',
  aws: 'Emulated AWS (moto) running in Docker',
  mobile: 'Flutter inside WSL + Android emulator',
  web: 'Cloudflare Workers projects deployed with wrangler',
};
const LANE_HINT = {
  Triage: 'Ideas. No worker picks these up.', Ready: 'Waiting for a free worker.', Running: 'A worker is on it now.',
  Blocked: 'A worker needs your answer.', Review: 'The reviewer checks the work.', 'Deploy approval': 'You run the deploy steps.',
  Done: 'Finished and logged.',
};

const S = {
  d: null, page: 'overview', board: 'aws', worker: null, wtab: 'console', envTab: 'all', deploy: null,
  cons: {}, chats: {}, dprog: {}, dout: {}, live: false, card: null, mounted: null, runSel: null,
};

/* ---------------------------------------------------------------- icons */
const IC = {
  overview: '<rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/>',
  envs: '<rect x="3" y="4" width="18" height="6" rx="1.5"/><rect x="3" y="14" width="18" height="6" rx="1.5"/><path d="M7 7h.01M7 17h.01"/>',
  board: '<rect x="3" y="4" width="5" height="16" rx="1.5"/><rect x="10" y="4" width="5" height="11" rx="1.5"/><rect x="17" y="4" width="4" height="7" rx="1.5"/>',
  workers: '<path d="M4 17l6-5-6-5"/><path d="M12 19h8"/>',
  deploys: '<path d="M12 16V5"/><path d="M7 10l5-5 5 5"/><path d="M5 19h14"/>',
  ok: '<circle cx="12" cy="12" r="9"/><path d="M8 12.5l2.5 2.5L16 9.5"/>',
  warn: '<path d="M12 3.5l9.5 16.5h-19z"/><path d="M12 10v4M12 17h.01"/>',
  fail: '<circle cx="12" cy="12" r="9"/><path d="M9 9l6 6M15 9l-6 6"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',
  run: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  play: '<path d="M7 5l12 7-12 7z"/>',
  pause: '<path d="M8 5v14M16 5v14"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="1.5"/>',
  refresh: '<path d="M20 12a8 8 0 1 1-2.3-5.7"/><path d="M20 4v5h-5"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  send: '<path d="M4 12l16-8-6 16-2.5-6.5z"/>',
  open: '<path d="M14 4h6v6"/><path d="M20 4l-9 9"/><path d="M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  wrench: '<path d="M14.7 6.3a4 4 0 0 0 5 5l-8.4 8.4a2.1 2.1 0 0 1-3-3z"/>',
  bolt: '<path d="M13 3L5 14h6l-1 7 8-11h-6z"/>',
  minus: '<circle cx="12" cy="12" r="9"/><path d="M8 12h8"/>',
};
const icon = n => `<svg class="ic" viewBox="0 0 24 24" aria-hidden="true">${IC[n] || ''}</svg>`;
const CHECK_LABEL = { ok: 'Pass', warn: 'Warning', fail: 'Fail', info: 'Info' };
const chip = (st, label, ic) => `<span class="chip st-${st}">${icon(ic || { ok: 'ok', warn: 'warn', fail: 'fail', info: 'info', run: 'run', idle: 'minus' }[st] || 'info')}${esc(label)}</span>`;
const plain = t => `<span class="chip plain">${esc(t)}</span>`;

/* ---------------------------------------------------------------- api */
async function get(path) {
  const r = await fetch(path);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}
async function post(path, body = {}) {
  try {
    const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Fleet-Token': TOKEN }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
    return j;
  } catch (e) { toast('fail', e.message); throw e; }
}
function toast(level, text, ms = 6000) {
  const el = document.createElement('div');
  el.className = `toast ${level}`;
  el.innerHTML = icon({ ok: 'ok', fail: 'fail', warn: 'warn' }[level] || 'info') + `<div class="grow">${esc(text)}</div>`;
  $('#toasts').append(el);
  setTimeout(() => el.remove(), ms);
}

/* ---------------------------------------------------------------- helpers */
const now = () => Date.now() / 1000;
const ago = ts => {
  if (!ts) return 'never';
  const s = Math.max(0, now() - ts);
  if (s < 50) return 'just now';
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return new Date(ts * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
};
const dur = ts => {
  const s = Math.max(0, Math.floor(now() - ts));
  return s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
};
const hhmm = ts => new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
const checkMap = () => Object.fromEntries((S.d?.env.checks || []).map(c => [c.id, c]));
const allCards = () => Object.values(S.d?.boards || {}).flatMap(b => Object.values(b.lanes).flat());
const W = n => S.d.workers.find(w => w.name === n);
const vaultName = () => S.d.fleet.vault.split(/[\\/]/).pop();
const obsidian = file => `obsidian://open?vault=${encodeURIComponent(vaultName())}&file=${encodeURIComponent(file.replace(/\.md$/, ''))}`;
const fillCache = new WeakMap();
function fill(id, html) {
  const el = document.getElementById(id);
  if (!el || fillCache.get(el) === html) return el;
  fillCache.set(el, html);
  el.innerHTML = html;
  return el;
}

function wstate(w) {
  if (w.chatting) return ['run', 'Answering your chat'];
  if (w.kind === 'deployer') return ['idle', 'On demand'];
  return {
    running: ['run', 'Working on a card'], idle: ['ok', 'Waiting for cards'], paused: ['warn', 'Paused'],
    terminal: ['info', 'Running in a terminal pane'],
  }[w.state] || ['idle', 'Stopped'];
}
const wchip = w => { const [k, l] = wstate(w); return chip(k, l, { run: 'run', ok: 'ok', warn: 'pause', info: 'workers', idle: 'minus' }[k]); };
const wdot = w => `<span class="dot ${w.chatting ? 'running' : w.kind === 'deployer' ? 'stopped' : esc(w.state)}" aria-hidden="true"></span>`;

function needs() {
  const out = [];
  for (const c of allCards()) {
    if (c.lane === 'Blocked') out.push({ kind: 'blocked', c });
    else if (c.lane === 'Deploy approval') out.push({ kind: 'deploy', c });
  }
  for (const ch of S.d.env.checks) if (ch.status === 'fail') out.push({ kind: 'check', ch });
  return out;
}
function fixButton(ch, cls = 'btn sm') {
  if (!ch.fix) return '';
  return `<button class="${cls}" data-act="fix" data-check="${esc(ch.id)}">${icon('wrench')}${esc(ch.fix.label)}</button>`;
}

/* ---------------------------------------------------------------- render loop */
let raf = 0;
function render() { if (!raf) raf = requestAnimationFrame(() => { raf = 0; draw(); }); }
function draw() {
  navUpdate();
  if (!S.d) {
    $('#main').innerHTML = '<div class="page"><div class="head"><div><h1>Connecting…</h1><p>Loading the fleet state from the local server.</p></div></div></div>';
    return;
  }
  const pg = PAGES[S.page];
  const key = S.page + '|' + (pg.key ? pg.key() : '');
  if (S.mounted !== key) {
    $('#main').innerHTML = `<div class="page">${pg.mount()}</div>`;
    S.mounted = key;
    pg.update();
    pg.after && pg.after();
  } else pg.update();
}
function navUpdate() {
  const page = S.page;
  $$('#nav a').forEach(a => a.setAttribute('aria-current', a.dataset.page === page ? 'page' : 'false'));
  if (!S.d) return;
  const n = needs();
  const badge = (id, v, run) => { const b = $('#nb-' + id); b.hidden = !v; b.textContent = v; b.classList.toggle('run', !!run); };
  badge('overview', n.length);
  badge('envs', S.d.env.checks.filter(c => c.status === 'fail').length);
  badge('board', allCards().filter(c => c.lane === 'Blocked').length);
  badge('workers', S.d.workers.filter(w => w.state === 'running' || w.chatting).length, true);
  badge('deploys', allCards().filter(c => c.lane === 'Deploy approval').length, true);
  $('#foot-meta').textContent = `${S.d.fleet.model} · Claude subscription`;
}
function liveUpdate() {
  const el = $('#live');
  el.classList.toggle('on', S.live);
  el.textContent = S.live ? 'Live' : 'Reconnecting…';
}

/* ---------------------------------------------------------------- data */
async function load() {
  try {
    S.d = await get('/api/state');
    S.d.deploys ||= {};
    render();
  } catch (e) { /* server restarting; SSE reconnect will retry */ }
}
let reloadT = 0;
function reload() { clearTimeout(reloadT); reloadT = setTimeout(load, 350); }

function connect() {
  const es = new EventSource('/api/stream');
  es.onopen = () => { S.live = true; liveUpdate(); load(); };
  es.onerror = () => { S.live = false; liveUpdate(); };
  es.onmessage = e => { try { onEvent(JSON.parse(e.data)); } catch (err) { console.error(err); } };
}
function onEvent(ev) {
  if (ev.type === 'toast') return toast(ev.level, ev.text);
  if (!S.d) return;
  switch (ev.type) {
    case 'out': {
      const list = (S.cons[ev.worker] ||= []);
      list.push(ev);
      if (list.length > 800) list.shift();
      if (S.page === 'workers' && S.worker === ev.worker && S.wtab === 'console') appendLine('w-console', lineHtml(ev));
      break;
    }
    case 'worker': {
      const i = S.d.workers.findIndex(w => w.name === ev.worker.name);
      if (i >= 0) S.d.workers[i] = ev.worker;
      render();
      break;
    }
    case 'chat': {
      (S.chats[ev.worker] ||= []).push(ev);
      if (S.page === 'workers' && S.worker === ev.worker && S.wtab === 'chat') appendLine('w-chat', chatHtml(ev));
      break;
    }
    case 'chat_end': render(); break;
    case 'board': reload(); break;
    case 'env': {
      const i = S.d.env.checks.findIndex(c => c.id === ev.check.id);
      if (i >= 0) S.d.env.checks[i] = ev.check; else S.d.env.checks.push(ev.check);
      render();
      break;
    }
    case 'env_running': S.d.env.running = ev.ids; render(); break;
    case 'alert': S.d.alerts.push(ev); render(); break;
    case 'deploy_state': S.d.deploys[ev.card] = ev.deploy; render(); break;
    case 'deploy_progress': {
      (S.dprog[ev.card] ||= []).push(ev);
      if (S.page === 'deploys' && S.deploy === ev.card) appendLine('dp-prog', lineHtml(ev));
      break;
    }
    case 'deploy_out': {
      ((S.dout[ev.card] ||= {})[ev.step] ||= []).push(ev.line);
      if (S.page === 'deploys' && S.deploy === ev.card) appendLine('dp-out-' + ev.step, `<div>${esc(ev.line)}</div>`);
      break;
    }
  }
}
function appendLine(id, html) {
  const el = document.getElementById(id);
  if (!el) return;
  const stick = el.scrollHeight - el.scrollTop - el.clientHeight < 60;
  const empty = el.querySelector('.empty');
  if (empty) empty.remove();
  el.insertAdjacentHTML('beforeend', html);
  fillCache.delete(el);
  if (stick) el.scrollTop = el.scrollHeight;
}
const lineHtml = it => `<div class="l ${esc(it.kind)}">${it.ts ? `<span class="ts">${hhmm(it.ts)}</span>` : ''}${esc(it.text)}</div>`;
const chatHtml = it => `<div class="l ${it.role === 'user' ? 'user' : esc(it.kind)}">${it.ts ? `<span class="ts">${hhmm(it.ts)}</span>` : ''}${esc(it.text)}</div>`;

/* ================================================================ pages */
const PAGES = {};

/* ---------------------------------------------------------------- overview */
PAGES.overview = {
  mount: () => `
    <div class="head"><div><h1>Overview</h1><p>What the fleet is doing right now, whether each environment is healthy, and what is waiting for you.</p></div>
      <div class="actions" id="ov-actions"></div></div>
    <div class="grid g4" id="ov-envs"></div>
    <div class="grid g2 section">
      <div><h2 class="sh">Needs you</h2><div class="panel rows" id="ov-needs"></div></div>
      <div><h2 class="sh">Working now</h2><div class="panel rows" id="ov-working"></div></div>
    </div>
    <div class="grid g2 section">
      <div><h2 class="sh">Running on this PC</h2><div class="panel" id="ov-docker"></div></div>
      <div><h2 class="sh">Activity</h2><div class="panel rows feed" id="ov-feed"></div></div>
    </div>`,
  update() {
    const d = S.d, ws = d.workers.filter(w => w.kind !== 'deployer');
    const managed = ws.filter(w => w.managed).length, ext = ws.filter(w => w.external).length;
    const startable = ws.filter(w => !w.managed && !w.external).length;
    fill('ov-actions', `
      ${plain(`${d.fleet.model} on your subscription`)}
      ${plain(`${d.fleet.running} of ${d.fleet.max_parallel} cards running`)}
      <button class="btn" data-act="recheck">${icon('refresh')}Re-check environments</button>
      ${managed ? `<button class="btn" data-act="fleet-stop">${icon('stop')}Stop app workers</button>` : ''}
      ${startable ? `<button class="btn primary" data-act="fleet-start">${icon('play')}Start ${startable} worker${startable > 1 ? 's' : ''}</button>` : ''}`);

    const cm = checkMap(), running = new Set(d.env.running || []);
    fill('ov-envs', Object.keys(ENVS).map(e => {
      const reg = d.env.registry.filter(r => r.env === e && !r.deep);
      const res = reg.map(r => cm[r.id]).filter(Boolean);
      const f = res.filter(c => c.status === 'fail'), w = res.filter(c => c.status === 'warn');
      const busy = reg.some(r => running.has(r.id));
      let head;
      if (!res.length) head = busy ? chip('run', 'Checking…') : chip('idle', 'Not checked yet');
      else if (f.length) head = chip('fail', `${f.length} failing`);
      else if (w.length) head = chip('warn', `${w.length} to look at`);
      else head = chip('ok', `All ${res.length} checks pass`);
      const issues = [...f, ...w].slice(0, 3).map(c => `<li>${icon(c.status)}<div class="grow"><strong>${esc(c.title)}</strong><div class="muted">${esc(c.detail.length > 120 ? c.detail.slice(0, 118) + '…' : c.detail)}</div></div></li>`).join('');
      const wk = d.workers.filter(x => x.env === e).map(x => `<a class="chip plain" href="#workers/${esc(x.name)}" title="${esc(wstate(x)[1])}">${wdot(x)}${esc(x.name)}</a>`).join('');
      return `<section class="panel envcard">
        <header><div><h2>${ENVS[e]}</h2><div class="sub">${ENV_SUB[e]}</div></div></header>
        <div class="body"><div class="statline">${head}<span class="muted small">${res.length}/${reg.length} checked</span></div>
          ${issues ? `<ul class="issues">${issues}</ul>` : ''}
          <div class="wk">${wk}</div></div>
        <footer><a class="btn sm ghost" href="#envs/${e}">All checks</a>${e !== 'core' ? `<a class="btn sm ghost" href="#board/${e}">Board</a>` : ''}</footer>
      </section>`;
    }).join(''));

    const n = needs();
    fill('ov-needs', n.length ? n.map(x => {
      if (x.kind === 'blocked') return `<div class="row">${chip('fail', 'Blocked')}<div class="grow"><div class="t">${esc(x.c.title)}</div><div class="d">${ENVS[x.c.board]} board · ${esc(x.c.worker ? '@' + x.c.worker : 'unassigned')} is waiting for your answer</div></div>
        <div class="acts"><button class="btn sm primary" data-act="card" data-id="${x.c.id}">Answer</button></div></div>`;
      if (x.kind === 'deploy') return `<div class="row">${chip('run', 'Deploy', 'deploys')}<div class="grow"><div class="t">${esc(x.c.title)}</div><div class="d">${ENVS[x.c.board]} board · reviewed, waiting for your deploy approval</div></div>
        <div class="acts"><a class="btn sm" href="#deploys/${x.c.id}">Open deploy</a></div></div>`;
      return `<div class="row">${chip('fail', 'Check')}<div class="grow"><div class="t">${ENVS[x.ch.env]}: ${esc(x.ch.title)}</div><div class="d">${esc(x.ch.detail)}</div></div>
        <div class="acts">${fixButton(x.ch)}<a class="btn sm ghost" href="#envs/${x.ch.env}">Details</a></div></div>`;
    }).join('') : '<div class="empty"><strong>Nothing needs you.</strong>Blocked cards, deploy approvals and failing checks show up here.</div>');

    const busy = d.workers.filter(w => w.state === 'running' || w.chatting);
    fill('ov-working', (busy.length ? busy.map(w => `<div class="row">${wdot(w)}<div class="grow"><div class="t mono">${esc(w.name)}</div>
        <div class="d">${w.chatting ? 'answering your chat' : esc(w.card ? `${w.card.title} (${w.card.id})` : 'a card')} · ${dur(w.since)}${w.cwd ? ` · <span class="mono">${esc(w.cwd)}</span>` : ''}</div></div>
        <div class="acts"><a class="btn sm" href="#workers/${esc(w.name)}">Watch</a></div></div>`).join('')
      : '<div class="empty"><strong>No worker is on a card.</strong>Started workers check the Ready lane every few seconds.</div>')
      + (ext ? `<div class="row"><span class="muted">${icon('info')}</span><div class="d">${ext} worker${ext > 1 ? 's run' : ' runs'} in terminal panes from the old setup. They keep working; the app shows them as “Running in a terminal pane”.</div></div>` : ''));

    const dk = d.docker.filter(p => p.project !== '(no compose project)');
    fill('ov-docker', `<div class="rows">${!d.docker_ok ? '<div class="empty"><strong>Docker is not answering.</strong>Start Docker Desktop, then wait a few seconds.</div>' : dk.length ? dk.map(p => {
      const tot = p.containers.length, st = p.unhealthy ? 'fail' : p.running === tot ? 'ok' : p.running ? 'warn' : 'idle';
      return `<div class="row">${chip(st, p.running ? `${p.running}/${tot} up` : 'stopped')}<div class="grow"><div class="t">${esc(p.project)}</div>
        <div class="d">${p.unhealthy ? `${p.unhealthy} unhealthy · ` : ''}${esc(p.containers.map(c => c.name).join(', ').slice(0, 140))}</div></div>
        <div class="acts">${p.running ? `<button class="btn sm" data-act="docker" data-p="${esc(p.project)}" data-op="restart">Restart</button><button class="btn sm danger" data-act="docker" data-p="${esc(p.project)}" data-op="stop">Stop</button>`
          : `<button class="btn sm" data-act="docker" data-p="${esc(p.project)}" data-op="start">Start</button>`}</div></div>`;
    }).join('') : '<div class="empty">No Docker Compose stacks.</div>'}</div>
      <table class="t"><thead><tr><th>Port</th><th>What</th><th>Process</th></tr></thead><tbody>
      ${d.ports.map(p => `<tr><td class="mono">${p.port}</td><td>${esc(p.label || '—')}</td><td class="muted">${esc(p.process)} · pid ${p.pid}</td></tr>`).join('') || '<tr><td colspan="3" class="muted">No dev ports listening.</td></tr>'}
      </tbody></table>`);

    const al = d.alerts.slice(-25).reverse();
    fill('ov-feed', al.length ? al.map(a => `<div class="row"><span class="time">${esc(a.time)}</span><div class="grow"><div class="t">${esc(a.title)}</div><div class="d">${esc(a.body)}</div></div></div>`).join('')
      : '<div class="empty">No alerts yet. Lane changes, failures and questions appear here and as Windows notifications.</div>');
  },
};

/* ---------------------------------------------------------------- environments */
PAGES.envs = {
  key: () => S.envTab,
  mount: () => `
    <div class="head"><div><h1>Environments</h1><p>Every check that proves an environment is set up correctly. Quick checks run when the app opens; “deep” checks build or test for real and run only when you click Run.</p></div>
      <div class="actions"><button class="btn primary" data-act="recheck">${icon('refresh')}Re-check all</button></div></div>
    <div class="seg" role="group" aria-label="Environment" id="env-seg"></div>
    ${Object.keys(ENVS).filter(e => S.envTab === 'all' || S.envTab === e).map(e => `
      <section class="section"><div class="panel">
        <header><div class="grow"><h2>${ENVS[e]}</h2><div class="sub">${ENV_SUB[e]}</div></div><span id="env-sum-${e}"></span>
          <button class="btn sm" data-act="recheck" data-env="${e}">${icon('refresh')}Re-check</button></header>
        
        <div id="env-${e}"></div></div></section>`).join('')}`,
  update() {
    const cm = checkMap(), running = new Set(S.d.env.running || []), reg = S.d.env.registry;
    const counts = e => { const r = reg.filter(x => x.env === e).map(x => cm[x.id]).filter(Boolean); return { f: r.filter(c => c.status === 'fail').length, w: r.filter(c => c.status === 'warn').length }; };
    fill('env-seg', ['all', ...Object.keys(ENVS)].map(t => {
      const c = t === 'all' ? null : counts(t);
      return `<button aria-pressed="${S.envTab === t}" data-act="envtab" data-t="${t}">${t === 'all' ? 'All' : ENVS[t]}${c && c.f ? ` <span class="chip st-fail">${c.f}</span>` : ''}</button>`;
    }).join(''));
    for (const e of Object.keys(ENVS)) {
      const c = counts(e);
      fill(`env-sum-${e}`, c.f ? chip('fail', `${c.f} failing`) : c.w ? chip('warn', `${c.w} warning${c.w > 1 ? 's' : ''}`) : chip('ok', 'Healthy'));
      fill(`env-${e}`, reg.filter(r => r.env === e).map(r => {
        const ch = cm[r.id], busy = running.has(r.id);
        const st = busy ? chip('run', 'Checking') : ch ? chip(ch.status, CHECK_LABEL[ch.status] || ch.status) : chip('idle', r.deep ? 'Not run' : 'Waiting');
        const items = ch && ch.items ? `<div class="items">${ch.items.map(i => chip(i.state === 'running' && !/unhealthy/.test(i.status) ? 'ok' : 'fail', `${i.name}: ${i.status}`)).join('')}</div>` : '';
        return `<div class="check"><div>${st}</div>
          <div><div class="t">${esc(r.title)} ${r.deep ? plain('deep') : ''}</div>
            ${ch ? `<div class="d">${esc(ch.detail)}</div>` : r.deep ? '<div class="d pending">Not run yet. This one builds or tests for real.</div>' : ''}
            <div class="x">${esc(r.explain)}${ch ? ` · checked ${ago(ch.ran_at)} in ${ch.took}s` : ''}</div>${items}</div>
          <div class="acts">${ch ? fixButton(ch) : ''}
            <button class="btn sm ${r.deep ? '' : 'ghost'}" data-act="runcheck" data-id="${esc(r.id)}" ${busy ? 'disabled' : ''} title="${r.deep ? 'Run this check now' : 'Re-check'}">${icon(r.deep ? 'play' : 'refresh')}${r.deep ? 'Run' : ''}</button></div></div>`;
      }).join(''));
    }
  },
};

/* ---------------------------------------------------------------- boards */
PAGES.board = {
  key: () => S.board,
  mount: () => `
    <div class="head"><div><h1>Boards</h1><p>Cards move left to right. Drag a card to change its lane. Click one to read its log, answer a question or reassign it. These are the same Kanban boards you see in Obsidian.</p></div>
      <div class="actions"><a class="btn ghost" id="bd-obs" href="#">${icon('open')}Open in Obsidian</a><button class="btn primary" data-act="newcard">${icon('plus')}New card</button></div></div>
    <div class="seg" role="group" aria-label="Board" id="bd-seg"></div>
    <div class="section lanes" id="bd-lanes"></div>`,
  update() {
    const boards = S.d.boards;
    fill('bd-seg', Object.entries(boards).map(([k, b]) => {
      const n = Object.values(b.lanes).flat().filter(c => c.lane !== 'Done').length;
      return `<button aria-pressed="${S.board === k}" data-act="boardtab" data-k="${k}">${esc(b.title)} <span class="n">${n}</span></button>`;
    }).join(''));
    const b = boards[S.board];
    if (!b) return;
    $('#bd-obs').href = obsidian(b.file);
    fill('bd-lanes', S.d.fleet.lanes.map(l => {
      const cs = b.lanes[l] || [];
      return `<section class="lane" data-lane="${esc(l)}" aria-label="${esc(l)} lane"><header>${esc(l)}<span class="n">${cs.length}</span></header><div class="hint">${LANE_HINT[l] || ''}</div>
        ${cs.map(c => `<button class="card ${l === 'Running' ? 'running' : ''}" draggable="true" data-act="card" data-id="${c.id}">
          <div class="ct">${esc(c.title)}</div>
          <div class="cm">${c.runner || c.worker ? plain('@' + (c.runner || c.worker)) : '<span class="chip plain">orchestrator decides</span>'}
            ${c.project_note ? plain(c.project_note) : ''}${c.deploy ? chip('info', 'deploy', 'deploys') : ''}${c.failed ? chip('fail', 'failed') : ''}
            <span class="cid">${c.id}</span></div></button>`).join('')}</section>`;
    }).join(''));
  },
};

/* ---------------------------------------------------------------- workers */
PAGES.workers = {
  key: () => `${S.worker}|${S.wtab}`,
  mount() {
    S.worker ||= S.d.workers[0].name;
    const tabs = [['console', 'Live console'], ['chat', 'Chat'], ['runs', 'Past runs'], ['prompt', 'Instructions']];
    let body = '';
    if (S.wtab === 'console') body = '<div class="console" id="w-console" role="log" aria-live="off"></div>';
    else if (S.wtab === 'chat') body = `<div id="w-chatnote"></div><div class="console" id="w-chat" role="log"></div>
      <div class="chatbox"><label class="grow"><span class="sr muted small">Message to ${esc(S.worker)}</span><textarea id="chat-in" rows="2" placeholder="Ask or tell this worker something. Ctrl+Enter sends."></textarea></label>
      <div style="display:grid;gap:6px"><label class="check-in"><input type="checkbox" id="chat-new"> New conversation</label><button class="btn primary" data-act="chat" id="chat-send">${icon('send')}Send</button></div></div>`;
    else if (S.wtab === 'runs') body = '<div id="w-runs" class="rows"></div><div id="w-rundetail"></div>';
    else body = '<div class="body" id="w-prompt"><div class="pending">Loading…</div></div>';
    return `<div class="head"><div><h1>Workers</h1><p>Each worker is a Claude Code session (Sonnet, on your subscription) with one job. Pick one to watch it live, chat with it, or read its past runs and instructions.</p></div>
      <div class="actions" id="w-actions"></div></div>
      <div class="wlayout"><nav class="panel wlist" id="w-list" aria-label="Workers"></nav>
      <section class="panel"><header id="w-head" style="display:block"></header>
        <div class="tabs" role="tablist">${tabs.map(([k, l]) => `<button role="tab" aria-selected="${S.wtab === k}" data-act="wtab" data-t="${k}">${l}</button>`).join('')}</div>
        ${body}</section></div>`;
  },
  update() {
    const d = S.d, w = W(S.worker);
    const ws = d.workers.filter(x => x.kind !== 'deployer');
    const managed = ws.filter(x => x.managed).length, startable = ws.filter(x => !x.managed && !x.external).length;
    fill('w-actions', `${managed ? `<button class="btn" data-act="fleet-stop">${icon('stop')}Stop app workers</button>` : ''}
      ${startable ? `<button class="btn primary" data-act="fleet-start">${icon('play')}Start ${startable} worker${startable > 1 ? 's' : ''}</button>` : ''}`);
    fill('w-list', Object.keys(ENVS).map(e => {
      const g = d.workers.filter(x => x.env === e);
      if (!g.length) return '';
      return `<div class="grp">${e === 'core' ? 'All boards' : ENVS[e]}</div>` + g.map(x => `<button class="wbtn" data-act="wsel" data-n="${esc(x.name)}" aria-current="${x.name === S.worker}">
        ${wdot(x)}<span class="grow"><span class="nm">${esc(x.name)}</span><br><span class="muted small">${esc(wstate(x)[1])}</span></span></button>`).join('');
    }).join(''));
    if (!w) return;
    let ctl = '';
    if (w.kind === 'deployer') ctl = `<div class="note">${icon('info')}<div>cf-deployer only writes deploy plans. It runs when you press “Ask cf-deployer for a plan” on the <a href="#deploys">Deploys</a> page.</div></div>`;
    else if (w.external) ctl = `<div class="note">${icon('info')}<div>This worker runs in a terminal pane from the old setup (process ${w.external.pid}). Control it there. To manage it here instead, close that pane and press Start.</div></div>`;
    else if (w.managed) ctl = `<div style="display:flex;gap:8px;flex-wrap:wrap">${w.paused ? `<button class="btn" data-act="wop" data-op="resume">${icon('play')}Resume</button>` : `<button class="btn" data-act="wop" data-op="pause" title="Finish nothing new: it won't take another card">${icon('pause')}Pause</button>`}
      ${w.state === 'running' ? `<button class="btn" data-act="wop" data-op="interrupt" title="Stop the current card; it goes back to Ready">${icon('x')}Interrupt card</button>` : ''}
      <button class="btn danger" data-act="wop" data-op="stop">${icon('stop')}Stop worker</button></div>`;
    else ctl = `<div><button class="btn primary" data-act="wop" data-op="start">${icon('play')}Start worker</button></div>`;
    fill('w-head', `<div class="whead"><div class="grow"><h2>${esc(w.name)}</h2><p class="muted" style="margin:4px 0 10px">${esc(w.role)}</p>
        <div style="display:flex;gap:6px;flex-wrap:wrap">${wchip(w)}${plain(ENVS[w.env] || w.env)}${plain('boards: ' + w.boards.join(', '))}
          ${w.card ? `<button class="chip st-run" data-act="card" data-id="${esc(w.card.id)}">${icon('board')}${esc(w.card.title.slice(0, 60))} · ${dur(w.since)}</button>` : ''}
          ${w.session ? plain('session ' + w.session.sid) : ''}</div>
        ${w.cwd ? `<div class="mono muted" style="margin-top:8px">${esc(w.cwd)}</div>` : ''}
        ${w.last ? `<div class="small" style="margin-top:8px"><span class="muted">Last result:</span> ${esc(w.last.status)} on ${esc(w.last.card)} — ${esc((w.last.summary || w.last.question || '').slice(0, 200))}</div>` : ''}</div>
      ${ctl}</div>`);
    if (S.wtab === 'chat') {
      const why = w.external ? 'This worker runs in a terminal pane; chat with it there.' : w.state === 'running' ? 'The worker is busy on a card. You can chat once it finishes, or pause it first.' : w.chatting ? 'Waiting for the reply…' : '';
      fill('w-chatnote', why ? `<div class="body"><div class="note">${icon('info')}<div>${esc(why)}</div></div></div>` : '');
      const dis = !!why;
      $('#chat-in').disabled = dis; $('#chat-send').disabled = dis;
    }
  },
  async after() {
    const n = S.worker;
    try {
      if (S.wtab === 'console') {
        const items = await get(`/api/worker/${n}/console`);
        S.cons[n] = items;
        const el = fill('w-console', items.length ? items.map(lineHtml).join('') : `<div class="empty">${W(n).external ? 'This worker runs in a terminal pane, so its live output is shown there. Past runs are under “Past runs”.' : 'No output yet. Output appears here as soon as the worker starts a card.'}</div>`);
        if (el) el.scrollTop = el.scrollHeight;
      } else if (S.wtab === 'chat') {
        const items = await get(`/api/worker/${n}/chat`);
        S.chats[n] = items;
        const el = fill('w-chat', items.length ? items.map(chatHtml).join('') : '<div class="empty">No messages yet. The worker answers with its own memory of earlier cards (it resumes its last session).</div>');
        if (el) el.scrollTop = el.scrollHeight;
      } else if (S.wtab === 'runs') {
        const rs = await get(`/api/worker/${n}/runs`);
        fill('w-runs', rs.length ? rs.map(r => `<div class="row">${chip({ done: 'ok', review: 'ok', blocked: 'warn', failed: 'fail' }[r.status] || 'idle', r.status)}
          <div class="grow"><div class="t mono">${esc(r.card)}</div><div class="d">${ago(r.at)} · ${(r.size / 1024).toFixed(0)} KB log</div></div>
          <div class="acts"><button class="btn sm" data-act="run" data-f="${esc(r.file)}">Show</button></div></div>`).join('') : '<div class="empty">No runs yet.</div>');
      } else {
        const p = await get(`/api/worker/${n}/prompt`);
        fill('w-prompt', `<h3 style="margin-bottom:8px">This worker's role</h3><pre class="doc">${esc(p.role)}</pre>
          <h3 style="margin:18px 0 8px">Rules every worker follows</h3><pre class="doc">${esc(p.common)}</pre>
          <p class="muted small">Files: <code>champ-fleet\\agents\\${esc(n)}.md</code> and <code>agents\\_common.md</code></p>`);
      }
    } catch (e) { toast('fail', e.message); }
  },
};

/* ---------------------------------------------------------------- deploys */
PAGES.deploys = {
  key: () => S.deploy || '',
  mount: () => `
    <div class="head"><div><h1>Deploys</h1><p>Cloudflare deploys never run on their own. cf-deployer reads the reviewed work and writes a plan without changing anything. You then run each step yourself, in order. Every step is checked against an allowlist before it can run.</p></div></div>
    <div class="wlayout"><nav class="panel wlist rows" id="dp-list" aria-label="Deploy cards"></nav><section class="panel" id="dp-main"></section></div>`,
  update() {
    const d = S.d;
    const cards = allCards().filter(c => c.lane === 'Deploy approval' || d.deploys[c.id]);
    if (!S.deploy && cards.length) { S.deploy = cards[0].id; S.mounted = null; return render(); }
    fill('dp-list', cards.length ? cards.map(c => `<button class="wbtn" data-act="dsel" data-id="${c.id}" aria-current="${c.id === S.deploy}">
      <span class="grow"><span class="t" style="font-weight:600">${esc(c.title)}</span><br><span class="muted small">${ENVS[c.board]} · ${esc(c.lane)} · ${c.id}</span></span></button>`).join('')
      : '<div class="empty"><strong>Nothing to deploy.</strong>Cards tagged <code>#deploy</code> land here after the reviewer approves them.</div>');
    const c = cards.find(x => x.id === S.deploy);
    if (!c) { fill('dp-main', cards.length ? '<div class="empty">Pick a card on the left.</div>' : '<div class="empty"><strong>How deploys work here</strong>When a reviewed card needs a Cloudflare deploy, open it here, ask cf-deployer for a plan, then run each step. Nothing reaches Cloudflare without your click.</div>'); return; }
    const dp = d.deploys[c.id] || { steps: [] };
    const steps = dp.steps || [];
    const prog = S.dprog[c.id] || dp.progress || [];
    let h = `<header style="display:block"><h2 style="font:600 18px/1.3 var(--display)">${esc(c.title)}</h2>
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px">${plain(ENVS[c.board])}${plain(c.lane)}${c.project_note ? plain(c.project_note) : ''}
      <button class="chip plain" data-act="card" data-id="${c.id}">card ${c.id}</button></div></header><div class="body" style="display:grid;gap:14px">`;
    if (dp.planning) h += `<div class="note">${icon('run')}<div><strong>cf-deployer is reading the project…</strong> It looks at the branch, package scripts and wrangler config. Nothing is changed.</div></div>
      <div class="console" id="dp-prog" style="height:260px">${prog.map(lineHtml).join('')}</div>`;
    else if (!dp.plan) h += `${dp.error ? `<div class="note fail">${icon('fail')}<div>${esc(dp.error)}</div></div>` : ''}
      <p class="muted" style="margin:0">No plan yet. cf-deployer will inspect the reviewed branch and propose the exact commands: merge, install, build, migrations, deploy to staging first, then verify.</p>
      <div><button class="btn primary" data-act="plan">${icon('bolt')}Ask cf-deployer for a plan</button></div>`;
    else {
      const p = dp.plan;
      h += `<dl class="kv"><dt>Summary</dt><dd>${esc(p.summary)}</dd><dt>Target</dt><dd>${chip(p.target === 'production' ? 'warn' : 'info', p.target || 'default')}</dd><dt>Risks</dt><dd>${esc(p.risks || '—')}</dd>${dp.version ? `<dt>Version</dt><dd class="mono">${esc(dp.version)}</dd>` : ''}</dl>`;
    }
    h += '</div>';
    if (dp.plan) {
      const firstOpen = steps.findIndex(s => !['ok', 'skipped'].includes(s.status));
      const anyRunning = steps.some(s => s.status === 'running');
      h += `<div class="steps">${steps.map((s, i) => {
        const live = (S.dout[c.id] || {})[i];
        const out = s.status === 'running' ? (live || []) : (s.out && s.out.length ? s.out : live || []);
        const canRun = s.allowed && i === firstOpen && !anyRunning;
        const st = { ok: chip('ok', 'Done'), fail: chip('fail', `Failed (exit ${s.exit})`), running: chip('run', 'Running'), skipped: chip('idle', 'Skipped'), pending: chip('idle', 'Waiting') }[s.status] || '';
        return `<div class="step ${esc(s.status)}"><div class="num">${i + 1}</div>
          <div><div class="t" style="font-weight:600">${esc(s.label)}</div><div style="margin-top:4px"><code>${esc(s.cmd)}</code></div>
            <div class="muted small mono" style="margin-top:4px">in ${esc(s.cwd)}</div>
            ${s.resolved ? `<div class="muted small">runs: <code>${esc(s.resolved)}</code></div>` : ''}
            ${!s.allowed ? `<div class="note warn" style="margin-top:8px">${icon('warn')}<div>Can't run from the app: ${esc(s.why)}</div></div>` : ''}
            ${out.length ? `<div class="out" id="dp-out-${i}">${out.map(l => `<div>${esc(l)}</div>`).join('')}</div>` : s.status === 'running' ? `<div class="out" id="dp-out-${i}"></div>` : ''}</div>
          <div class="acts" style="display:grid;gap:6px;justify-items:end">${st}
            ${['pending', 'fail'].includes(s.status) ? `<div style="display:flex;gap:6px"><button class="btn sm ghost" data-act="dskip" data-n="${i}" ${i === firstOpen && !anyRunning ? '' : 'disabled'}>Skip</button>
              <button class="btn sm primary" data-act="drun" data-n="${i}" ${canRun ? '' : 'disabled'}>${icon('play')}${s.status === 'fail' ? 'Retry' : 'Run'}</button></div>` : ''}</div></div>`;
      }).join('')}</div>
      <div class="body" style="display:flex;gap:8px;flex-wrap:wrap;border-top:1px solid var(--line)">
        <button class="btn primary" data-act="dfinish" data-r="done">${icon('ok')}Deployed: move card to Done</button>
        <button class="btn" data-act="dfinish" data-r="blocked">Send back to Blocked</button>
        <button class="btn ghost" data-act="dfinish" data-r="later">Decide later</button>
        <button class="btn ghost right" data-act="plan">${icon('refresh')}Make a new plan</button></div>`;
    }
    fill('dp-main', h);
    $$('#dp-main .out, #dp-prog').forEach(el => { el.scrollTop = el.scrollHeight; });
  },
};

/* ---------------------------------------------------------------- how it works */
PAGES.how = {
  mount() {
    const f = S.d.fleet, v = f.vault, h = f.home;
    const stage = (who, what, p, you) => `<div class="stage ${you ? 'you' : ''}"><div class="who">${who}</div><div class="what">${what}</div><p>${p}</p></div>`;
    const wk = e => S.d.workers.filter(w => w.env === e).map(w => `<code>${esc(w.name)}</code>`).join(' ');
    return `<div class="head"><div><h1>How it works</h1><p>The whole setup on one page: how a task travels, what each environment is, where every file lives and which safety rules apply.</p></div></div>
    <h2 class="sh">How a card travels</h2>
    <div class="flow">
      ${stage('You', 'Add a card', 'On the Boards page or straight in the Obsidian board. Tag a worker, or leave it to the orchestrator.', true)}
      ${stage('orchestrator', 'Routes it', 'Picks the right worker for unassigned cards in Ready and adds context from the second brain.')}
      ${stage('worker', 'Does the work', 'Claude Code (Sonnet) in its own git branch <code>fleet/&lt;card&gt;</code> and worktree, so your checkout is untouched.')}
      ${stage('worker', 'Finishes or asks', 'Moves the card to Review, or to Blocked with a question you answer in the card drawer.')}
      ${stage('reviewer', 'Checks it', 'Approves only if every acceptance check actually ran. Otherwise it sends the card back.')}
      ${stage('You', 'Approve deploys', 'Only cards tagged #deploy. cf-deployer writes the plan; you click Run on each step.', true)}
      ${stage('Done', 'Merged and logged', 'Merged into main when the checkout is clean. Logged in the card note and <code>Agents/Deployments.md</code>.')}
    </div>
    <div class="section"><h2 class="sh">The three environments</h2><div class="grid g3">
      <section class="panel"><header><h2>AWS Lab</h2></header><div class="body prose"><p>An emulated AWS (moto, with a Bedrock stub) running in Docker as one Compose stack, <code>aws-local-lab</code>. Every AWS call goes to <code>127.0.0.1:4566</code> with dummy keys, so nothing touches real AWS or costs money.</p><p class="muted">Workers: ${wk('aws')}</p></div></section>
      <section class="panel"><header><h2>Mobile</h2></header><div class="body prose"><p>Flutter app <code>champ_mobile</code> with a Cloudflare Worker backend. Windows Smart App Control blocks the unsigned Windows Flutter SDK, so Flutter runs inside WSL Ubuntu through the shims in <code>champ-fleet\\wsl-bin</code>. The Android emulator is Google-signed and runs on Windows.</p><p class="muted">Workers: ${wk('mobile')}</p></div></section>
      <section class="panel"><header><h2>Web</h2></header><div class="body prose"><p>Your Cloudflare Workers projects (Consumer website, Beam, Recruit, Signal Desk, Intent calculator, ESS). Workers run builds and <code>wrangler deploy --dry-run</code>. Real deploys happen only on the Deploys page, after your approval.</p><p class="muted">Workers: ${wk('web')}</p></div></section>
    </div></div>
    <div class="grid g2 section">
      <div><h2 class="sh">Where things live</h2><div class="panel"><table class="t"><tbody>
        <tr><td>Boards (kanban)</td><td class="mono">${esc(v)}\\Kanban\\*.md</td></tr>
        <tr><td>Card logs</td><td class="mono">${esc(v)}\\Agents\\Cards\\&lt;id&gt;.md</td></tr>
        <tr><td>Decisions, environments, deploys</td><td class="mono">${esc(v)}\\Agents\\</td></tr>
        <tr><td>Fleet config</td><td class="mono">${esc(h)}\\fleet.json</td></tr>
        <tr><td>Worker instructions</td><td class="mono">${esc(h)}\\agents\\*.md</td></tr>
        <tr><td>Run logs</td><td class="mono">${esc(h)}\\state\\logs\\&lt;worker&gt;\\</td></tr>
        <tr><td>Worktrees (branches in progress)</td><td class="mono">${esc(f.worktree_root)}\\&lt;project&gt;\\&lt;card&gt;</td></tr>
        <tr><td>Safety guard</td><td class="mono">${esc(h)}\\guard.py</td></tr>
        <tr><td>This app</td><td class="mono">${esc(h)}\\app\\ (server.py, checks.py, ui\\)</td></tr>
      </tbody></table></div></div>
      <div><h2 class="sh">Safety rules</h2><div class="panel"><div class="body prose"><ul>
        <li><strong>Your subscription only.</strong> Workers log in with your claude.ai account (${esc(f.model)}). No API key is ever used.</li>
        <li><strong>No deploys by workers.</strong> The guard blocks <code>wrangler deploy</code>, <code>git push</code> and similar for every worker. Deploys run only from the Deploys page, step by step.</li>
        <li><strong>No destructive commands.</strong> <code>rm -rf</code>, <code>git reset --hard</code>, <code>docker volume rm</code> and the like are blocked.</li>
        <li><strong>Second brain is read-mostly.</strong> Workers may write only under <code>Agents/</code> in the vault.</li>
        <li><strong>Secrets stay unread.</strong> <code>.env</code>, <code>.dev.vars</code> and similar files are denied.</li>
        <li><strong>At most ${f.max_parallel} cards at once</strong>, so your PC stays usable.</li>
      </ul><p class="muted">You get a Windows notification when a card starts, gets blocked, needs review, waits for a deploy, or finishes.</p></div></div></div>
    </div>`;
  },
  update() {},
};

/* ================================================================ card drawer + new card dialog */
async function openCard(id) {
  S.card = id;
  const dr = $('#drawer');
  dr.hidden = false;
  dr.innerHTML = '<header><h2 class="grow">Loading…</h2></header>';
  try {
    const c = await get(`/api/card/${id}`);
    if (S.card !== id) return;
    const ws = S.d.workers.filter(w => w.kind !== 'deployer' && (w.boards.includes(c.board) || w.boards.includes('all')));
    const side = c.side || {};
    dr.innerHTML = `<header><div class="grow"><h2>${esc(c.title)}</h2>
        <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px">${chip(c.lane === 'Blocked' ? 'fail' : c.lane === 'Running' ? 'run' : c.lane === 'Done' ? 'ok' : 'idle', c.lane)}${plain(ENVS[c.board] + ' board')}
        ${c.runner || c.worker ? plain('@' + (c.runner || c.worker)) : ''}${c.deploy ? chip('info', 'deploy', 'deploys') : ''}${c.failed ? chip('fail', 'failed') : ''}</div></div>
        <button class="btn ghost" data-act="close" aria-label="Close">${icon('x')}</button></header>
      <div class="dbody">
        ${c.lane === 'Blocked' ? `<section style="display:grid;gap:8px"><div class="note fail">${icon('fail')}<div><strong>The worker is waiting for you.</strong> Read the latest entry in the log below, then answer. Your answer is added to the card log and the card goes back to Ready.</div></div>
          <label class="f">Your answer<textarea id="ans" rows="4"></textarea></label><div><button class="btn primary" data-act="answer" data-id="${c.id}">${icon('send')}Send answer and requeue</button></div></section>` : ''}
        ${c.lane === 'Deploy approval' ? `<div><a class="btn primary" href="#deploys/${c.id}" data-act="close-nav">${icon('deploys')}Open the deploy for this card</a></div>` : ''}
        <dl class="kv"><dt>Card</dt><dd class="mono">${c.id}</dd>
          <dt>Project</dt><dd>${esc(c.project_note || '—')}${c.project_path ? `<div class="mono muted">${esc(c.project_path)}</div>` : ''}</dd>
          ${side.branch ? `<dt>Branch</dt><dd class="mono">${esc(side.branch)}</dd>` : ''}${side.worktree ? `<dt>Worktree</dt><dd class="mono">${esc(side.worktree)}</dd>` : ''}</dl>
        <section style="display:grid;gap:8px"><h3>Move or reassign</h3>
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:flex-end">
            <label class="f grow">Lane<select id="mv-lane">${S.d.fleet.lanes.filter(l => l !== 'Running' || l === c.lane).map(l => `<option ${l === c.lane ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select></label>
            <label class="f grow">Worker<select id="mv-worker"><option value="">Keep as is</option>${ws.map(w => `<option value="${esc(w.name)}">${esc(w.name)}</option>`).join('')}</select></label>
            <button class="btn" data-act="move" data-id="${c.id}">Move</button></div></section>
        <section style="display:grid;gap:8px"><h3>Add a note</h3><textarea id="cmt" rows="2" placeholder="Context or instructions for the worker. Goes into the card log."></textarea>
          <div><button class="btn" data-act="comment" data-id="${c.id}">Add note</button></div></section>
        <section style="display:grid;gap:8px"><div style="display:flex;gap:8px;align-items:center"><h3 class="grow">Card log</h3>
          <a class="btn sm ghost" href="${esc(c.obsidian)}">${icon('open')}Open in Obsidian</a></div>
          <pre class="doc">${esc(c.log || 'No log yet.')}</pre></section>
      </div>`;
    const pre = dr.querySelector('pre.doc');
    pre.scrollTop = pre.scrollHeight;
  } catch (e) { dr.innerHTML = `<header><h2 class="grow">Could not load card</h2><button class="btn ghost" data-act="close">${icon('x')}</button></header><div class="dbody">${esc(e.message)}</div>`; }
}
function closeCard() { S.card = null; $('#drawer').hidden = true; }

function newCard() {
  const dlg = $('#dlg');
  const opts = (k) => S.d.workers.filter(w => w.kind !== 'deployer' && w.boards.includes(k)).map(w => `<option value="${esc(w.name)}">${esc(w.name)}</option>`).join('');
  dlg.innerHTML = `<form method="dialog" id="nc"><h2>New card</h2>
    <label class="f">What should be done?<textarea id="nc-title" rows="3" required placeholder="One clear task with a way to check it's done, e.g. “Add a /health endpoint to the ESS worker and a test for it”."></textarea></label>
    <div class="f2"><label class="f">Board<select id="nc-board">${Object.entries(S.d.boards).map(([k, b]) => `<option value="${k}" ${k === S.board ? 'selected' : ''}>${esc(b.title)}</option>`).join('')}</select></label>
      <label class="f">Worker<select id="nc-worker"><option value="">Let the orchestrator choose</option>${opts(S.board)}</select></label>
      <label class="f">Project<select id="nc-proj"><option value="">Board default</option>${Object.entries(S.d.projects).map(([k, p]) => `<option value="${esc(k)}">${esc(p.note || k)}</option>`).join('')}</select></label>
      <label class="f">Lane<select id="nc-lane"><option value="Ready">Ready (start soon)</option><option value="Triage">Triage (just park it)</option></select></label></div>
    <label class="check-in"><input type="checkbox" id="nc-deploy"> Needs a Cloudflare deploy after review (you approve it on the Deploys page)</label>
    <div class="acts"><button class="btn ghost" value="cancel" formnovalidate>Cancel</button><button class="btn primary" value="ok" id="nc-ok">${icon('plus')}Add card</button></div></form>`;
  $('#nc-board').addEventListener('change', e => { $('#nc-worker').innerHTML = `<option value="">Let the orchestrator choose</option>${opts(e.target.value)}`; });
  $('#nc').addEventListener('submit', async e => {
    if (e.submitter && e.submitter.value === 'cancel') return;
    e.preventDefault();
    const title = $('#nc-title').value.trim().replace(/\s+/g, ' ');
    if (!title) return;
    const r = await post('/api/card', { board: $('#nc-board').value, title, worker: $('#nc-worker').value, proj: $('#nc-proj').value, lane: $('#nc-lane').value, deploy: $('#nc-deploy').checked });
    dlg.close();
    toast('ok', `Card ${r.id} added`);
    load();
  });
  dlg.showModal();
  $('#nc-title').focus();
}

/* ================================================================ actions */
const ACT = {
  async 'fleet-start'() {
    if (!confirm('Start the workers inside the app?\n\nWorkers already running in terminal panes are skipped. Started workers pick up cards from the Ready lanes.')) return;
    const r = await post('/api/fleet/start');
    const started = Object.values(r.result).filter(v => v === 'started').length;
    toast('ok', `${started} worker${started === 1 ? '' : 's'} started`);
    load();
  },
  async 'fleet-stop'() {
    if (!confirm('Stop the workers the app started?\n\nA worker in the middle of a card is stopped and the card goes back to Ready.')) return;
    await post('/api/fleet/stop'); toast('info', 'Stopping workers…');
  },
  async recheck(el) { const r = await post('/api/env/check', el.dataset.env ? { env: el.dataset.env } : {}); toast('info', `Running ${r.started.length} checks…`, 3000); },
  async runcheck(el) { await post('/api/env/check', { ids: [el.dataset.id] }); },
  async fix(el) {
    const ch = checkMap()[el.dataset.check];
    if (!ch || !ch.fix) return;
    if (ch.fix.action === 'docker' && !confirm(`${ch.fix.label}?\n\nRuns: docker compose -p ${ch.fix.project} ${ch.fix.op}\nData volumes are kept.`)) return;
    const r = await post('/api/fix', ch.fix); toast('info', r.result);
  },
  async docker(el) {
    const { p, op } = el.dataset;
    if (!confirm(`${op[0].toUpperCase() + op.slice(1)} the “${p}” stack?\n\nRuns: docker compose -p ${p} ${op}\nData volumes are kept.`)) return;
    await post(`/api/docker/${encodeURIComponent(p)}/${op}`);
  },
  envtab(el) { S.envTab = el.dataset.t; history.replaceState(null, '', S.envTab === 'all' ? '#envs' : `#envs/${S.envTab}`); render(); },
  boardtab(el) { S.board = el.dataset.k; history.replaceState(null, '', `#board/${S.board}`); render(); },
  card(el) { openCard(el.dataset.id); },
  close() { closeCard(); },
  'close-nav'() { closeCard(); },
  newcard() { newCard(); },
  async answer(el) {
    const text = $('#ans').value.trim();
    if (!text) return toast('warn', 'Write an answer first.');
    await post(`/api/card/${el.dataset.id}/answer`, { text });
    toast('ok', 'Answer sent; the card is back in Ready.'); closeCard(); load();
  },
  async move(el) {
    await post(`/api/card/${el.dataset.id}/move`, { lane: $('#mv-lane').value, worker: $('#mv-worker').value || null });
    toast('ok', 'Card moved'); openCard(el.dataset.id); load();
  },
  async comment(el) {
    const text = $('#cmt').value.trim();
    if (!text) return;
    await post(`/api/card/${el.dataset.id}/comment`, { text });
    toast('ok', 'Note added'); openCard(el.dataset.id);
  },
  wsel(el) { S.worker = el.dataset.n; history.replaceState(null, '', `#workers/${S.worker}`); render(); },
  wtab(el) { S.wtab = el.dataset.t; render(); },
  async wop(el) {
    const op = el.dataset.op, n = S.worker;
    if (op === 'stop' && !confirm(`Stop ${n}? If it is on a card, the card goes back to Ready.`)) return;
    if (op === 'interrupt' && !confirm(`Interrupt ${n}'s current card? It goes back to Ready.`)) return;
    const r = await post(`/api/worker/${n}/${op}`); toast('info', `${n}: ${r.result}`);
  },
  async chat() {
    const ta = $('#chat-in'), text = ta.value.trim();
    if (!text) return;
    await post(`/api/worker/${S.worker}/chat`, { text, new: $('#chat-new').checked });
    ta.value = ''; $('#chat-new').checked = false;
  },
  async run(el) {
    const r = await get(`/api/worker/${S.worker}/run?file=${encodeURIComponent(el.dataset.f)}`);
    const el2 = fill('w-rundetail', `<div class="body"><h3 style="margin-bottom:8px">${esc(el.dataset.f)}${r.result ? ` · ${esc(r.result.status)}` : ''}</h3>
      ${r.result && r.result.summary ? `<p>${esc(r.result.summary)}</p>` : ''}<div class="console" style="height:420px">${r.items.map(lineHtml).join('')}</div></div>`);
    el2.scrollIntoView({ behavior: 'smooth', block: 'start' });
  },
  dsel(el) { S.deploy = el.dataset.id; history.replaceState(null, '', `#deploys/${S.deploy}`); S.mounted = null; render(); },
  async plan() { S.dprog[S.deploy] = []; await post(`/api/deploy/${S.deploy}/plan`); },
  async drun(el) {
    const s = S.d.deploys[S.deploy].steps[+el.dataset.n];
    const live = /wrangler (deploy|versions deploy|d1 migrations apply)|opennextjs-cloudflare deploy|git merge/.test(s.cmd);
    if (live && !confirm(`Run this step?\n\n${s.cmd}\n\nin ${s.cwd}\n\nThis changes ${/git merge/.test(s.cmd) ? 'your main branch' : 'what is live on Cloudflare'}.`)) return;
    delete (S.dout[S.deploy] || {})[+el.dataset.n];
    await post(`/api/deploy/${S.deploy}/step/${el.dataset.n}/run`);
  },
  async dskip(el) { await post(`/api/deploy/${S.deploy}/step/${el.dataset.n}/skip`); },
  async dfinish(el) {
    const r = el.dataset.r;
    if (r === 'done' && !confirm('Mark this deploy as finished and move the card to Done?')) return;
    await post(`/api/deploy/${S.deploy}/finish`, { result: r });
    toast('ok', r === 'done' ? 'Card moved to Done and logged in Deployments.md' : r === 'blocked' ? 'Card sent back to Blocked' : 'Left for later');
    load();
  },
};

document.addEventListener('click', e => {
  const el = e.target.closest('[data-act]');
  if (!el || el.disabled) return;
  const fn = ACT[el.dataset.act];
  if (!fn) return;
  if (el.tagName !== 'A' || el.dataset.act !== 'close-nav') e.preventDefault();
  Promise.resolve(fn(el)).catch(() => {});
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && !$('#drawer').hidden && !$('#dlg').open) closeCard();
  if (e.key === 'Enter' && e.ctrlKey && e.target.id === 'chat-in') ACT.chat();
});

/* drag and drop between lanes */
document.addEventListener('dragstart', e => {
  const c = e.target.closest && e.target.closest('.card[data-id]');
  if (!c) return;
  e.dataTransfer.setData('text/plain', c.dataset.id);
  e.dataTransfer.effectAllowed = 'move';
  c.classList.add('dragging');
});
document.addEventListener('dragend', () => { $$('.dragging').forEach(x => x.classList.remove('dragging')); $$('.lane.over').forEach(x => x.classList.remove('over')); });
document.addEventListener('dragover', e => {
  const l = e.target.closest && e.target.closest('.lane');
  if (!l) return;
  e.preventDefault();
  $$('.lane.over').forEach(x => x !== l && x.classList.remove('over'));
  l.classList.add('over');
});
document.addEventListener('drop', async e => {
  const l = e.target.closest && e.target.closest('.lane');
  if (!l) return;
  e.preventDefault();
  l.classList.remove('over');
  const id = e.dataTransfer.getData('text/plain'), lane = l.dataset.lane;
  const c = allCards().find(x => x.id === id);
  if (!c || c.lane === lane) return;
  if (lane === 'Running') return toast('warn', 'Workers move cards to Running themselves. Drop it in Ready and a free worker picks it up.');
  if (c.lane === 'Running' && !confirm('This card is being worked on right now. Move it anyway? The worker may still finish and move it again.')) return;
  try { await post(`/api/card/${id}/move`, { lane }); toast('ok', `${id} moved to ${lane}`); load(); } catch { /* toast shown */ }
});

/* ================================================================ routing + boot */
function route() {
  const [p, arg] = (location.hash.slice(1) || 'overview').split('/');
  S.page = PAGES[p] ? p : 'overview';
  if (arg) {
    if (S.page === 'workers') S.worker = decodeURIComponent(arg);
    if (S.page === 'deploys') S.deploy = arg;
    if (S.page === 'board') S.board = arg;
    if (S.page === 'envs') S.envTab = ENVS[arg] ? arg : 'all';
  } else if (S.page === 'envs') S.envTab = 'all';
  S.mounted = null;
  render();
  $('#main').scrollTop = 0;
}
window.addEventListener('hashchange', route);
setInterval(load, 15000);       // docker, ports and boards refresh
setInterval(render, 5000);      // elapsed times
route();
connect();
