'use strict';
/* Renewal desk front end. No libraries. All data text is inserted with textContent, never as HTML. */

const $ = (id) => document.getElementById(id);
const API_VERSION = 3;  // must match API_VERSION in server.py
const state = { cases: [], case: null, minutes: 972, outsider: false, brief: null, step: null, playing: null, seq: 0, folder: '', ai: { enabled: false }, aiOn: localStorage.getItem('ai') !== 'off', aiSeq: 0, typing: 0, review: null };

/* ---------- helpers ---------- */
function h(tag, attrs, ...kids) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key === 'class') node.className = value;
    else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (key === 'style') node.style.cssText = value;
    else node.setAttribute(key, value === true ? '' : value);
  }
  node.append(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
  return node;
}
const hhmm = (m) => String(Math.floor(m / 60)).padStart(2, '0') + ':' + String(m % 60).padStart(2, '0');
const clockOf = (iso) => iso.slice(11, 16);
const toMinutes = (iso) => Number(iso.slice(11, 13)) * 60 + Number(iso.slice(14, 16));
const caseDate = () => state.case.first.slice(0, 10);  // the day the question was asked
const isoNow = () => `${caseDate()}T${hhmm(state.minutes)}+05:30`;
const inr = (n) => '₹' + n.toLocaleString('en-IN');
const lakh = (n) => '₹' + (n / 100000).toLocaleString('en-IN', { maximumFractionDigits: 2 }) + ' lakh';
const pct = (bps) => (bps > 0 ? '+' : '') + Number((bps / 100).toFixed(2)) + '%';
const initials = (name) => (name || '?').split(' ').map((w) => w[0]).join('').slice(0, 2);
const aiActive = () => state.ai.enabled && state.aiOn;  // a key is set AND the person has the AI switch on
const viewerId = () => (state.outsider ? state.case.outsider : state.case.viewer);
const query = (extra) => new URLSearchParams({ task: state.case.task, viewer: viewerId(), ...extra }).toString();

async function api(path, body) {
  const res = await fetch(path, body ? { method: 'POST', body: JSON.stringify(body) } : undefined);
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}
function fail(message) {
  $('verdict').textContent = 'Something went wrong';
  $('subline').textContent = message;
}

/* ---------- words for each state ---------- */
const ACTIONS = {
  request_hold: ['Send a capacity-only hold request', 'It keeps the buses without agreeing to the new price. You can settle the price afterwards.'],
  review_price: ['Review the price for acceptance', 'Both approvals are in. The buses still need a hold request.'],
  pause_contact: ['Do not contact the supplier yet', 'The VP paused supplier contact. The owner should resolve this internally first.'],
  escalate: ['Escalate inside the company', 'The window closed without a valid request. Do not tell anyone the buses are secured.'],
  closed: ['Nothing more to do on the buses', 'A valid request reached the booking desk. The price remains a separate decision.'],
};

function verdictFor(b) {
  const f = b.answer.followup;
  const n = b.answer.next;
  if (!f || !n) return ['A person needs to check this renewal.', 'warn'];
  if (f.receipt) return ['Yes. The buses are reserved.', 'good'];
  if (f.state === 'expired') return ['No. The booking window has closed.', 'bad'];
  return ['Not yet. The buses are not reserved.', 'bad'];
}

/* ---------- time bar ---------- */
function place(minutes) {
  const s = $('slider');
  return ((minutes - s.min) / (s.max - s.min)) * 100 + '%';
}
function drawTicks(cutoff) {
  const ticks = state.case.asked.map(toMinutes);
  $('ticks').replaceChildren(...ticks.map((m) => h('button', {
    class: 'tick' + (m === state.minutes ? ' on' : ''), style: `left:${place(m)}`, title: 'Jump to ' + hhmm(m), onclick: () => goto(m),
  }, hhmm(m))), cutoff ? h('span', { class: 'tick cut', style: `left:${place(toMinutes(cutoff))}` }, 'deadline ' + clockOf(cutoff)) : '');
}
function goto(minutes) {
  state.minutes = minutes;
  refresh(false);
}
function stopPlaying() {
  clearInterval(state.playing);
  state.playing = null;
  $('play').textContent = '▶ Replay the afternoon';
}
function togglePlay() {
  if (state.playing) return stopPlaying();
  const stops = state.case.asked.map(toMinutes);
  let i = 0;
  goto(stops[0]);
  $('play').textContent = '❚❚ Pause';
  state.playing = setInterval(() => {
    i += 1;
    if (i >= stops.length) return stopPlaying();
    goto(stops[i]);
  }, 2600);
}

/* ---------- hero ---------- */
function renderHero(b) {
  const ctx = b.context || {};
  const terms = ctx.terms || {};
  const [verdict, tone] = verdictFor(b);
  $('tour-hero').className = 'hero tone-' + tone;
  $('question').textContent = '“' + state.case.question + '”';
  $('asker').textContent = initials(state.case.viewer_name);
  $('verdict').textContent = verdict;

  const { price, approval, followup, next, agreement } = b.answer;
  const parts = [];
  if (price) parts.push(`The real price increase is ${pct(price.bps)}`, approval && approval.cleared ? 'and it is approved.' : 'and it is not approved.');
  if (followup && !followup.receipt && followup.state === 'overdue') parts.push(`The promised follow-up was due at ${clockOf(followup.due)}.`);
  $('subline').textContent = parts.join(' ');

  const todo = $('todo');
  todo.replaceChildren();
  todo.hidden = !next;
  if (next) {
    const [title, why] = ACTIONS[next.action];
    const supplier = (b.drafts || []).find((d) => d.kind === 'supplier');
    const parts = [
      h('div', { class: 'eyebrow' }, 'What to do now'),
      h('h3', {}, title),
      h('p', {}, why),
      b.secure_now && next.action === 'request_hold' ? h('p', {}, h('strong', {}, b.secure_now)) : null,
      h('div', { class: 'row' },
        supplier ? h('button', { class: 'btn primary', onclick: () => openDrafts(b) }, 'Review supplier draft') : null,
        !supplier && b.drafts.length ? h('button', { class: 'btn', onclick: () => openDrafts(b) }, 'Review reminder') : null,
        h('button', { class: 'btn', onclick: () => { selectStep('followup'); $('tour-proof').scrollIntoView(); } },
          followup.receipt ? 'See the proof' : 'Why not reserved?')),
    ];
    todo.append(...parts.filter(Boolean));  // native append would print a missing part as "null"
  }

  const clock = $('countdown');
  clock.replaceChildren();
  if (ctx.minutes_left !== undefined && agreement) {
    const left = Math.max(ctx.minutes_left, 0);
    const reserved = followup && followup.receipt;
    clock.className = 'countdown tone-' + (reserved ? 'good' : left > 60 ? 'warn' : 'bad');
    clock.append(
      h('div', { class: 'ring', style: `--p:${reserved ? 100 : Math.min(left / 120, 1) * 100}` },
        h('div', {}, h('b', {}, reserved ? '✓' : String(left)), h('span', {}, reserved ? 'secured' : 'minutes left'))),
      h('p', {}, `${terms.buses || ''} buses · ${terms.supplier || ''}. Supplier releases them at ${clockOf(agreement.cutoff)}.`),
    );
  }
}

/* ---------- the four questions ---------- */
function card(title, pill, tone, ...body) {
  return h('article', { class: 'answer tone-' + tone }, h('header', {}, h('h2', {}, title), h('span', { class: 'pill' }, pill)), ...body);
}
function checkRow(ok, text, tone) {
  return h('li', { class: 'tone-' + (tone || (ok ? 'good' : 'bad')) }, h('span', { class: 'mark' }, ok ? '✓' : '✕'), h('span', {}, text));
}

function busesCard(b) {
  const { agreement: a, followup: f } = b.answer;
  if (!f) return null;
  const done = Boolean(f.receipt);
  const rows = [
    'An email is actually delivered (not a draft, not bounced)',
    'Sent by the task owner or the procurement lead',
    `Sent to ${a.desk}`,
    `Starts with “HOLD ${a.lot} / ”`,
    `Sent before ${clockOf(a.cutoff)}`,
  ];
  return card('Are the buses reserved?', done ? (f.state === 'late' ? 'Reserved, late' : 'Reserved') : 'Not reserved', done ? 'good' : 'bad',
    h('p', { class: 'note' }, done ? 'This email meets all five conditions:' : 'No email meets all five conditions. A “Done” message in chat does not count.'),
    h('ul', { class: 'checks' }, rows.map((r) => (done ? checkRow(true, r) : h('li', { class: 'tone-none' }, h('span', { class: 'mark' }, '•'), h('span', {}, r))))),
    done ? h('button', { class: 'btn', onclick: () => openRecord(f.receipt) }, 'Open the delivered email') : null);
}

function priceCard(b) {
  const { agreement: a, price: p } = b.answer;
  if (!a) return null;
  if (!p) return card('How much more is the new price?', 'No valid offer', 'warn', h('p', { class: 'note' }, 'No offer has arrived from the sender named in the contract.'));
  const claim = b.context.supplier_claim;
  const misleading = claim !== undefined && claim !== null && Math.abs(claim * 100 - p.bps) > 5;
  const top = Math.max(a.original, a.current, p.annual);
  const bar = (label, value) => h('div', { class: 'bar' }, h('span', {}, label), h('span', {}, h('i', { style: `width:${(value / top) * 100}%` })), h('b', {}, lakh(value)));
  const once = p.year_one - p.annual;
  return card(misleading ? `The supplier says ${claim}%. Is that right?` : 'How much more is the new price?', pct(p.bps) + ' a year', p.increase > 0 ? 'warn' : 'good',
    h('div', { class: 'big' }, misleading ? h('s', {}, claim + '%') : null, pct(p.bps)),
    h('p', { class: 'note' }, `${inr(Math.abs(p.increase))} ${p.increase >= 0 ? 'more' : 'less'} every year than today.` + (misleading ? ' The supplier’s figure leaves out a charge you must pay.' : '')),
    h('div', { class: 'bars' }, bar('Signed first', a.original), bar('Paying today', a.current), bar('New offer', p.annual)),
    h('p', { class: 'note' }, once ? `Year one also has ${inr(once)} once, for a total of ${inr(p.year_one)}. ` : '', 'Optional GPS, refundable deposit and taxes are not counted.'));
}

function approvalCard(b) {
  const { approval: ap, price: p } = b.answer;
  if (!ap) return null;
  const ctx = b.context;
  const who = (role) => Object.values(ctx.people).find((x) => x.role === role) || { name: role };
  const financeOk = ctx.finance_vote === 'cleared';
  const vpOk = ap.over_limit ? ctx.vp_vote === 'exception' : ['approved', 'exception'].includes(ctx.vp_vote);
  const meter = (label, value, limit, show) => {
    const top = Math.max(value, limit) * 1.15 || 1;
    return h('div', { class: 'meter tone-' + (value > limit ? 'bad' : 'good') },
      h('div', {}, h('span', {}, label), h('b', {}, `${show(value)} of ${show(limit)} limit`)),
      h('div', { class: 'track' }, h('span', { class: 'fill', style: `width:${(Math.max(value, 0) / top) * 100}%` }), h('span', { class: 'limit', style: `left:${(limit / top) * 100}%` })));
  };
  return card('Can we accept the price?', ap.cleared ? 'Approved' : 'Not approved', ap.cleared ? 'good' : 'bad',
    h('ul', { class: 'checks' },
      checkRow(financeOk, `Finance, ${who('finance').name}: ${ctx.finance_vote || 'no sign-off yet'}`),
      checkRow(vpOk, `VP, ${who('vp').name}: ${ctx.vp_vote || 'no sign-off yet'}` + (ap.over_limit && !vpOk ? ' (needs an explicit “exception”)' : ''))),
    meter('Yearly increase', p.bps, ctx.limits.max_bps, (v) => Number((v / 100).toFixed(2)) + '%'),
    meter('Year-one total', p.year_one, ctx.limits.year_one_limit, lakh),
    ap.paused ? h('p', { class: 'note' }, `Supplier contact is paused: “${ctx.instruction}”`) : null);
}

function ownerCard(b) {
  const { followup: f, next: n } = b.answer;
  if (!f) return null;
  const person = b.context.people[f.owner] || { name: f.owner, role: '' };
  const reminder = { create: 'A new reminder is needed', keep: 'The existing reminder stays', replace: 'The reminder moves to the new owner', cancel: 'The reminder is cancelled', none: 'No reminder is needed' }[n.reminder];
  return card('Who has to act?', f.state === 'overdue' ? 'Overdue' : f.receipt ? 'Done' : 'Open', f.receipt ? 'good' : f.state === 'open' ? 'warn' : 'bad',
    h('div', { class: 'person' }, h('span', { class: 'avatar' }, initials(person.name)), h('span', {}, h('b', {}, person.name), h('small', {}, person.role))),
    h('dl', { class: 'facts' },
      h('dt', {}, 'Promised by'), h('dd', {}, clockOf(f.due)),
      h('dt', {}, 'Ownership'), h('dd', {}, f.handoff ? 'Accepted hand-off' : 'Original owner. A proposed hand-off changes nothing.'),
      h('dt', {}, 'Reminder'), h('dd', {}, reminder + (n.ring ? `, set for ${clockOf(n.ring)}` : ''))),
    b.drafts.some((d) => d.kind === 'reminder') ? h('button', { class: 'btn', onclick: () => openDrafts(b) }, 'Open the reminder') : null);
}

/* ---------- how Chief decided ---------- */
const STEPS = [
  { key: 'agreement', title: 'Agreement', ask: 'Which signed terms apply?', used: ['Signed contract: desk, cut-off', 'Signed rider in effect'] },
  { key: 'price', title: 'Price', ask: 'What is the real increase?', used: ['Valid offer', 'Email carrying the offer'] },
  { key: 'approval', title: 'Approval', ask: 'Who agreed to what?', used: ['Current policy', 'VP sign-off', 'Finance sign-off', 'VP instruction'] },
  { key: 'followup', title: 'Follow-up', ask: 'Did a hold arrive?', used: ['Delivered HOLD request'] },
  { key: 'next', title: 'Next action', ask: 'What happens now?', used: [] },
];
function stepResult(key, b) {
  const a = b.answer[key];
  if (!a) return ['Needs a person', 'warn'];
  if (key === 'agreement') return [lakh(a.current) + ' today', 'good'];
  if (key === 'price') return [pct(a.bps), a.increase > 0 ? 'warn' : 'good'];
  if (key === 'approval') return a.cleared ? ['Cleared', 'good'] : [a.paused ? 'Paused' : 'Not cleared', 'bad'];
  if (key === 'followup') return a.receipt ? ['Delivered', 'good'] : ['No receipt', 'bad'];
  return [ACTIONS[a.action][0].split(' ').slice(0, 3).join(' ') + '…', a.action === 'closed' ? 'good' : 'bad'];
}
function selectStep(key) {
  state.step = key;
  renderSteps(state.brief);
}
function recordButton(id, time, title, why) {
  return h('li', {}, h('button', { class: 'record', onclick: () => openRecord(id), title: 'Open this record' },
    time ? h('time', {}, time) : null,
    h('span', {}, h('b', {}, title), why ? h('span', { class: 'why' }, why) : null),
    h('code', {}, id)));
}
function renderSteps(b) {
  const current = state.step || 'followup';
  $('steps').replaceChildren(...STEPS.map((s, i) => {
    const [result, tone] = stepResult(s.key, b);
    return h('li', { class: 'tone-' + tone }, h('button', { role: 'tab', 'aria-selected': String(s.key === current), onclick: () => selectStep(s.key) },
      h('small', {}, `Step ${i + 1}`), h('b', {}, s.title), h('em', {}, result)));
  }));
  const step = STEPS.find((s) => s.key === current);
  const used = (b.evidence || []).filter(([label]) => step.used.includes(label));
  const rejected = (b.rejected || []).filter((r) => r.step === current).sort((x, y) => x.at.localeCompare(y.at));
  if (current === 'next') {
    const rules = [['closed', 'A valid hold was delivered'], ['escalate', 'The deadline passed with no hold'], ['pause_contact', 'The VP paused supplier contact'], ['review_price', 'Both approvals are in'], ['request_hold', 'Anything else']];
    const hit = b.answer.next && b.answer.next.action;
    $('stepbody').replaceChildren(
      h('div', {}, h('h3', {}, 'First rule that matches wins'),
        h('ul', { class: 'checks' }, rules.map(([k, t]) => h('li', { class: 'tone-' + (k === hit ? 'good' : 'none') }, h('span', { class: 'mark' }, k === hit ? '✓' : '·'), k === hit ? h('strong', {}, t) : h('span', {}, t))))),
      h('div', {}, h('h3', {}, 'Never automatic'), h('p', { class: 'empty' }, 'Chief does not send, sign, spend or book. Every draft waits for a person.')));
    return;
  }
  $('stepbody').replaceChildren(
    h('div', {}, h('h3', {}, `Used · ${step.ask}`),
      used.length ? h('ul', { class: 'records' }, used.map(([label, id]) => recordButton(id, '', label, '')))
        : h('p', { class: 'empty' }, current === 'followup' ? 'No email qualifies as a reservation yet.' : 'No record qualifies.')),
    h('div', {}, h('h3', {}, `Rejected · ${rejected.length} look right but don’t count`),
      rejected.length ? h('ul', { class: 'records' }, rejected.map((r) => recordButton(r.id, clockOf(r.at), r.what, r.reason)))
        : h('p', { class: 'empty' }, 'Nothing was rejected at this step.')));
}

/* ---------- drawer ---------- */
function openDrawer(title, ...body) {
  stopPlaying();
  state.returnFocus = document.activeElement;
  $('drawer-title').textContent = title;
  $('drawer-body').replaceChildren(...body.filter(Boolean));
  $('drawer').hidden = $('scrim').hidden = false;
  $('drawer-close').focus();
}
function closeDrawer() {
  $('drawer').hidden = $('scrim').hidden = true;
  if (state.returnFocus && state.returnFocus.isConnected) state.returnFocus.focus();
}
function openDrafts(b) {
  openDrawer('Ready for your review', h('p', { class: 'note' }, 'These are simulated drafts. Nothing is sent.'), ...b.drafts.map((d) => {
    const supplier = d.kind === 'supplier';
    return h('section', { class: 'mail tone-' + (supplier && d.leaks.length ? 'bad' : 'good') },
      h('div', { class: 'head' },
        h('strong', {}, supplier ? 'Message to the supplier' : `Internal reminder · ${d.verb}`),
        h('div', {}, supplier ? `From ${d.from}` : `To ${d.to} at ${d.when}`),
        supplier ? h('div', {}, `To ${d.to}`) : null,
        supplier ? h('div', {}, `Subject ${d.subject}`) : null),
      h('pre', {}, d.text),
      supplier ? h('div', { class: 'safe' }, d.leaks.length ? 'Check before use: ' + d.leaks.join(', ') : '✓ Checked: no internal prices, limits or approval notes') : null,
      h('div', { class: 'head' }, copyButton(d.text, 'Copy text')),
      supplier && aiActive() ? h('div', { class: 'polish' },
        h('p', { class: 'note' }, 'The AI can reword this email. Code then checks that every rule still holds before you may use it.'),
        h('div', {}, h('button', { class: 'btn', onclick: (e) => polish(e.currentTarget) }, '✦ Improve wording with AI'))) : null);
  }));
}
function copyButton(text, label) {
  return h('button', { class: 'btn', onclick: (e) => { const b = e.currentTarget; navigator.clipboard.writeText(text).then(() => { b.textContent = 'Copied'; }, () => { b.textContent = 'Copy not allowed'; }); } }, label);
}
async function polish(button) {
  const box = button.closest('.polish');
  button.disabled = true;
  button.textContent = 'Asking the AI…';
  try {
    const r = await api('/api/ai/polish?' + query({ at: isoNow() }));
    if (!aiActive()) return box.remove();  // switched off while waiting
    box.className = 'polish tone-' + (r.accepted ? 'good' : 'bad');
    box.replaceChildren(
      h('strong', {}, r.accepted ? '✓ AI version accepted: every rule still holds' : '✕ AI version rejected: use the original above'),
      h('pre', { class: r.accepted ? '' : 'rejected' }, r.text || '(empty reply)'),
      h('ul', { class: 'checks' }, r.checks.map((c) => checkRow(c.ok, c.label))),
      h('small', { class: 'note' }, `${r.provider} · ${r.model} · ${r.cached ? 'from cache' : r.ms + ' ms'} · still a draft: nothing is sent`),
      r.accepted ? h('div', {}, copyButton(r.text, 'Copy AI version')) : null);
  } catch (error) {
    box.replaceChildren(h('p', { class: 'note' }, 'AI unavailable: ' + error.message + ' The original draft above is ready to use.'));
  }
}
async function openRecord(id) {
  try {
    const r = await api('/api/record?' + query({ at: isoNow(), id }));
    const body = r.fields.text || r.fields.body || r.fields.summary;
    const rows = Object.entries(r.fields).filter(([k, v]) => !['text', 'body', 'summary', 'org', 'room', 'docket'].includes(k) && v !== null);
    openDrawer(`${r.table.replace(/s$/, '')} · ${id}`,
      r.fields.title ? h('h3', {}, r.fields.title) : null,
      h('dl', { class: 'facts' }, rows.flatMap(([k, v]) => [h('dt', {}, k.replace(/_/g, ' ')), h('dd', {}, Array.isArray(v) ? v.join(', ') || '—' : String(v))])),
      body ? h('section', { class: 'mail' }, h('pre', {}, body)) : null);
  } catch (error) {
    openDrawer('Record not available', h('p', {}, error.message));
  }
}

/* ---------- engine log ---------- */
const ID = /\b(x[0-9a-f]{12})\b/g;
function withLinks(text) {
  // Record IDs become buttons that open the record (the server re-checks access).
  const parts = [];
  let last = 0;
  for (const m of text.matchAll(ID)) {
    parts.push(text.slice(last, m.index), h('button', { class: 'rid', onclick: () => openRecord(m[1]), title: 'Open ' + m[1] }, m[1]));
    last = m.index + m[1].length;
  }
  parts.push(text.slice(last));
  return parts;
}
function renderLog(b) {
  const t = b.totals || {};
  const box = $('enginelog');
  const heaviest = Math.max(1, ...(b.log || []).map((e) => e.rows));
  box.replaceChildren(
    h('div', { class: 'cmd' }, '$ decide ', h('b', {}, `question at ${hhmm(state.minutes)}`),
      `   ·   ${t.ms} ms   ·   read ${(t.rows || 0).toLocaleString('en-IN')} of ${(t.store || 0).toLocaleString('en-IN')} records in memory`),
    ...(b.log || []).map((entry) => h('div', { class: 'step' },
      h('div', { class: 'step-head' }, h('span', {}, entry.title),
        h('span', { class: 'cost' }, `${entry.ms.toFixed(2)} ms · ${entry.rows} records`,
          h('span', { class: 'meter', 'aria-hidden': 'true' }, h('i', { style: `width:${(entry.rows / heaviest) * 100}%` })))),
      ...entry.lines.map((line) => h('div', { class: 'line' },
        h('span', { class: line.ok === true ? 'ok' : line.ok === false ? 'no' : 'info', 'aria-label': line.ok === true ? 'passed' : line.ok === false ? 'failed' : 'note' },
          line.ok === true ? '✓' : line.ok === false ? '✕' : '›'),
        h('span', {}, withLinks(line.text)))))),
    b.status !== 'ok' ? h('div', { class: 'halt' }, '■ Stopped at the gate. No other record was read.') : '');
}
function toggleLog(open) {
  const show = open === undefined ? $('logpanel').hidden : open;
  $('logpanel').hidden = !show;
  document.body.classList.toggle('log-open', show);
  $('logbtn').setAttribute('aria-expanded', String(show));
  if (show) $('log-close').focus(); else $('logbtn').focus();
}
function logAsText(b) {
  const mark = (ok) => (ok === true ? '[ok]' : ok === false ? '[x] ' : '    ');
  return [`decide question at ${hhmm(state.minutes)} · ${b.totals.ms} ms · read ${b.totals.rows} of ${b.totals.store} records`,
    ...b.log.flatMap((e) => ['', `${e.title}  (${e.ms.toFixed(2)} ms, ${e.rows} records)`, ...e.lines.map((l) => `  ${mark(l.ok)} ${l.text}`)]),
    ...(state.review && state.review.sections ? ['', `AI REVIEWER (${state.review.provider} ${state.review.model}; figures checked by the engine)`,
      ...state.review.sections.flatMap((s) => s.items.map((i) => `  [${i.status}] ${i.text}`))] : [])].join('\n');
}

/* ---------- AI reviewer: the engine decides, the AI explains, the engine checks the AI ---------- */
const BADGES = {
  verified: ['✓ verified', 'Every amount, percentage, time and ID in this sentence matches the engine.'],
  plain: ['· no figures', 'No amounts, times or IDs to check in this sentence.'],
  unverified: ['⚠ not in engine', 'The engine cannot back up a figure in this sentence, so it is not shown as fact.'],
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let aiTimer = null;
function aiMessage(...kids) {
  $('ai-body').replaceChildren(h('p', { class: 'ai-note' }, ...kids));
  $('ai-tally').replaceChildren();
  $('ai-meta').textContent = 'explains · never decides';
}
function scheduleAI(locked) {
  clearTimeout(aiTimer);
  const seq = ++state.aiSeq;
  state.typing += 1;
  state.review = null;
  $('ai-plant').hidden = true;
  applyCardNotes(null);
  if (!state.ai.enabled) {
    return aiMessage(h('b', {}, 'AI reviewer off. '), 'No Gemini key is set, and the engine above works without one. To turn it on, put ', h('code', {}, 'GEMINI_API_KEY=…'), ' in Renewal/.env and restart the server.');
  }
  if (!state.aiOn) {
    return aiMessage(h('b', {}, 'AI recommendations are off. '), 'Only the engine is running, and nothing is sent to the AI. Turn on the AI switch at the top to bring them back.');
  }
  if (locked) return aiMessage('🔒 No access, so nothing was sent to the AI.');
  $('ai-body').replaceChildren(h('div', { class: 'ai-wait' }, h('span', { class: 'spinner', 'aria-hidden': 'true' }), `Asking ${state.ai.provider} to explain the decision at ${hhmm(state.minutes)}…`));
  aiTimer = setTimeout(() => loadAI(seq, 'review'), 700);  // wait until the clock settles
}
async function loadAI(seq, kind) {
  try {
    const r = await api(`/api/ai/${kind}?` + query({ at: isoNow() }));
    if (seq !== state.aiSeq || !aiActive()) return;  // the clock has moved on, or the AI was switched off
    renderAI(r);
  } catch (error) {
    if (seq === state.aiSeq) aiMessage(h('b', {}, 'AI unavailable. '), error.message);
  }
}
function markClaims(item) {
  // Each checked figure is underlined: green if the engine backs it, red if not. IDs open the record.
  const out = [];
  let at = 0;
  for (const c of item.claims) {
    const i = item.text.indexOf(c.text, at);
    if (i < 0) continue;
    out.push(item.text.slice(at, i));
    out.push(c.kind === 'id' && c.ok ? h('button', { class: 'rid', onclick: () => openRecord(c.text), title: 'Open ' + c.text }, c.text)
      : h('mark', { class: 'claim ' + (c.ok ? 'ok' : 'no'), title: c.ok ? 'Matches the engine' : 'The engine has no record of this figure' }, c.text));
    at = i + c.text.length;
  }
  out.push(item.text.slice(at));
  return out;
}
function finishedLine(item) {
  const [label, tip] = BADGES[item.status];
  const bad = item.claims.filter((c) => !c.ok).map((c) => c.text);
  return [h('span', { class: 'badge ' + item.status, title: tip + (bad.length ? ' Not found: ' + bad.join(', ') : '') }, label), h('span', { class: 'ai-text' }, markClaims(item))];
}
function renderAI(r) {
  state.review = r;
  if (r.skipped) return aiMessage('🔒 ' + r.skipped);
  const t = r.tally;
  $('ai-tally').replaceChildren(h('span', { class: 'ok', title: 'Sentences whose figures all match the engine' }, `${t.verified} verified`),
    h('span', { class: 'plain', title: 'Sentences with no figures to check' }, `${t.plain} no figures`),
    h('span', { class: 'no', title: 'Sentences with a figure the engine cannot back up' }, `${t.unverified} caught`));
  $('ai-meta').textContent = `${r.provider} · ${r.model} · ${r.cached ? 'from cache' : r.ms + ' ms'}`;
  $('ai-plant').hidden = false;
  const body = $('ai-body');
  body.replaceChildren();
  if (r.planted) body.append(h('div', { class: 'ai-planted' }, `Test: we changed “${r.planted.was}” to “${r.planted.now}” in the AI’s text. Gemini did not write this. The checker caught it.`));
  if (r.planted === null) body.append(h('div', { class: 'ai-planted' }, 'This review has no figure to change.'));
  const lines = [];
  for (const section of r.sections) {
    if (!section.items.length) continue;
    body.append(h('div', { class: 'ai-h' }, section.title));
    for (const item of section.items) {
      const line = h('div', { class: `ai-line ${item.status}${item.planted ? ' planted' : ''}` });
      body.append(line);
      lines.push([line, item]);
    }
  }
  applyCardNotes(r.cards);
  typeLines(lines, ++state.typing);
}
async function typeLines(lines, token) {
  const animate = !matchMedia('(prefers-reduced-motion: reduce)').matches && !navigator.webdriver;
  for (const [line, item] of lines) {
    if (token !== state.typing) return;
    if (animate) {
      const typing = h('span', { class: 'typing' });
      line.replaceChildren(typing);
      for (let i = 4; i < item.text.length + 4; i += 4) {
        if (token !== state.typing) return;
        typing.textContent = item.text.slice(0, i);
        await sleep(9);
      }
    }
    line.replaceChildren(...finishedLine(item));
  }
}
function showAISwitch() {
  const t = $('aitoggle');
  t.disabled = !state.ai.enabled;
  t.setAttribute('aria-checked', String(aiActive()));
  t.title = !state.ai.enabled ? 'AI is not configured: no GEMINI_API_KEY on the server'
    : state.aiOn ? 'AI recommendations on. Click to turn them off' : 'AI recommendations off. Click to turn them on';
  $('aichip').hidden = !aiActive();
}
function applyCardNotes(cards) {
  document.querySelectorAll('.answer .ainote').forEach((n) => n.remove());
  if (!cards) return;
  document.querySelectorAll('.answer[data-key]').forEach((el) => {
    const item = cards[el.dataset.key];
    if (!item || item.status === 'unverified') return;  // a note the engine cannot back up is never shown
    el.append(h('p', { class: 'ainote' }, h('b', {}, 'AI'), h('span', {}, markClaims(item)),
      item.status === 'verified' ? h('span', { class: 'aiok', title: 'Every figure checked against the engine' }, '✓') : null));
  });
}
async function plant() {
  stopPlaying();
  const seq = ++state.aiSeq;
  state.typing += 1;
  $('ai-body').replaceChildren(h('div', { class: 'ai-wait' }, h('span', { class: 'spinner', 'aria-hidden': 'true' }), 'Changing one figure in the AI’s text and checking again…'));
  await loadAI(seq, 'plant');
}

/* ---------- timeline and stress tests ---------- */
async function loadTimeline() {
  if (state.outsider) return;
  const stops = await api('/api/timeline?' + query({}));
  $('timeline').replaceChildren(...stops.map((s) => {
    const tone = s.action === 'closed' ? 'good' : s.action === 'review_price' ? 'warn' : 'bad';
    return h('button', { class: `stop tone-${tone}` + (toMinutes(s.at) === state.minutes ? ' on' : ''), 'data-min': toMinutes(s.at), onclick: () => goto(toMinutes(s.at)) },
      h('time', {}, clockOf(s.at)),
      h('ul', {}, s.changes.map((c) => h('li', {}, c.replace(' -> ', ' → ')))),
      h('small', {}, `${s.live_reminders} live reminder${s.live_reminders === 1 ? '' : 's'}`));
  }));
}
const TESTS = [
  ['replay', 'Replay every event', 'Delivers every record in this room a second time.', 'Expect: no change, one reminder'],
  ['lookalike', 'Fake cheap offer', 'A much cheaper quote from a look-alike email domain.', 'Expect: ignored'],
  ['future_hold', 'Message from the future', 'A correct hold request dated later than the clock.', 'Expect: ignored'],
  ['valid_hold', 'Send a real hold', 'A correct request reaches the booking desk now.', 'Expect: buses reserved'],
  ['shuffle', 'Shuffle the files', 'Puts every row of every file in random order.', 'Expect: same answers'],
];
function drawTests() {
  $('tests').replaceChildren(...TESTS.map(([kind, title, text, expect]) => h('div', { class: 'test' },
    h('b', {}, title), h('p', {}, text), h('small', {}, expect), h('button', { class: 'btn', 'data-run': kind, onclick: () => attack(kind) }, 'Run'))));
}
async function attack(kind) {
  stopPlaying();
  const buttons = [...document.querySelectorAll('#tests button, [data-kind]')];
  const pressed = buttons.find((b) => b.dataset.run === kind || b.dataset.kind === kind);
  const label = pressed && pressed.textContent;
  buttons.forEach((b) => { b.disabled = true; });
  if (pressed) pressed.textContent = 'Running…';
  document.getElementById('tour-break').setAttribute('aria-busy', 'true');
  try {
    const r = await api('/api/attack', { task: state.case.task, viewer: state.case.viewer, at: isoNow(), kind });
    if (kind === 'reset') $('results').replaceChildren();
    const tone = r.ok === undefined ? 'none' : r.ok ? 'good' : 'bad';
    $('results').prepend(h('li', { class: 'tone-' + tone }, h('span', { class: 'mark' }, r.ok === false ? '✕' : '✓'),
      h('div', {}, h('strong', {}, `${hhmm(state.minutes)}  ${r.note || ''}`), h('div', {}, r.verdict),
        r.recompute ? h('small', {}, `Recomputed in ${r.recompute.ms} ms, reading ${r.recompute.rows_read} of ${r.recompute.total_rows} records`) : null)));
    await refresh(true);
  } catch (error) {
    $('results').prepend(h('li', { class: 'tone-bad' }, error.message));
  } finally {
    buttons.forEach((b) => { b.disabled = false; });
    if (pressed) pressed.textContent = label;
    document.getElementById('tour-break').removeAttribute('aria-busy');
  }
}

/* ---------- page ---------- */
async function refresh(dataChanged) {
  const seq = ++state.seq;
  $('slider').value = state.minutes;
  $('time').textContent = hhmm(state.minutes);
  try {
    const b = await api('/api/brief?' + query({ at: isoNow() }));
    if (seq !== state.seq) return;  // a newer request is already on its way
    state.brief = b;
    const locked = b.status !== 'ok';
    document.body.classList.toggle('is-locked', locked);
    renderLog(b);
    drawTicks(b.context && b.context.terms && b.context.terms.cutoff);
    $('warnings').replaceChildren(...(b.warnings || []).map((w) => h('div', { class: 'banner' }, '⚠ ' + w)));
    if (locked) {
      $('tour-hero').className = 'hero tone-none';
      $('question').textContent = '“Can you show me this renewal?”';
      $('asker').textContent = '?';
      $('verdict').textContent = '🔒 ' + (b.headline || 'No access.');
      $('subline').textContent = 'No price, owner, document or message is revealed without a current access grant for this room.';
      $('todo').hidden = true;
      scheduleAI(true);
      return;
    }
    renderHero(b);
    const cards = [['buses', busesCard(b)], ['price', priceCard(b)], ['approval', approvalCard(b)], ['owner', ownerCard(b)]].filter(([, c]) => c);
    cards.forEach(([key, c]) => { c.dataset.key = key; });
    $('answers').replaceChildren(...cards.map(([, c]) => c));
    scheduleAI(false);
    renderSteps(b);
    document.querySelectorAll('.stop').forEach((s) => s.classList.toggle('on', Number(s.dataset.min) === state.minutes));
    $('foot').replaceChildren(
      h('span', {}, `Answered in ${b.perf.ms} ms by reading ${b.perf.rows_read} records`),
      h('span', {}, aiActive() ? 'Decided by rules; AI only explains, and is checked' : 'Decided by rules; AI recommendations off'),
      h('span', {}, 'Same engine as the scored command line'),
      h('span', {}, b.injected.length ? `${b.injected.length} test records added` : 'Original data'),
      h('span', {}, 'Data: ' + state.folder));
    if (dataChanged) await loadTimeline();
  } catch (error) {
    fail(error.message);
  }
}

function pickCase(index) {
  stopPlaying();
  state.case = state.cases[index];
  state.minutes = toMinutes(state.case.first);
  state.step = null;
  const [from, to] = state.case.window;
  Object.assign($('slider'), { min: from, max: to });
  $('from').textContent = hhmm(from);
  $('to').textContent = hhmm(to);
  $('day').textContent = new Date(caseDate() + 'T12:00:00Z').toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', timeZone: 'UTC' }) + ' · IST';
  $('results').replaceChildren();
  $('viewer').textContent = 'Viewing as ' + (state.outsider ? 'someone outside this room' : state.case.viewer_name);
  refresh(true);
}

/* ---------- guided tour ---------- */
const TOUR = [
  ['tour-time', 'Move the clock', 'Chief only knows what had happened by this time. Drag it, pick a time, or press Replay.'],
  ['tour-hero', 'Read the answer first', 'One plain verdict, the single next step, and how long is left.'],
  ['answers', 'Four questions, answered', 'Buses, price, approval and owner. Reserving the buses and accepting the price are separate.'],
  ['tour-proof', 'Check the proof', 'Open a step to see which records were used, which were rejected and why. Click any record to read it.'],
  ['logbtn', 'Watch the engine work', 'Open the engine log to see every step it ran and what each took. Below it, the AI reviewer explains the decision, and the engine checks every figure the AI writes.'],
  ['tour-break', 'Try to break it', 'Add duplicates, fakes or future messages and watch what changes.'],
];
let tourAt = -1;
function showTour(i) {
  document.querySelectorAll('.spot').forEach((n) => n.classList.remove('spot'));
  tourAt = i;
  $('tour').hidden = i < 0 || i >= TOUR.length;
  if ($('tour').hidden) return;
  const [id, title, text] = TOUR[i];
  const target = $(id);
  target.classList.add('spot');
  target.scrollIntoView({ block: 'center' });
  $('tour-no').textContent = `${i + 1} of ${TOUR.length}`;
  $('tour-title').textContent = title;
  $('tour-text').textContent = text;
  $('tour-next').textContent = i === TOUR.length - 1 ? 'Done' : 'Next';
}

async function start() {
  const params = new URLSearchParams(location.search);
  const theme = params.get('theme') || localStorage.getItem('theme') || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  document.documentElement.dataset.theme = theme;
  $('theme').onclick = () => {
    const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    localStorage.setItem('theme', next);
  };

  const data = await api('/api/cases');
  if (data.api !== API_VERSION) {
    throw new Error('The running server is older than this page. Stop it with Ctrl+C in its terminal, run "py -m renewal serve" again, then press Ctrl+F5.');
  }
  state.cases = data.cases;
  state.ai = data.ai || { enabled: false };
  showAISwitch();
  $('aitoggle').onclick = () => {
    state.aiOn = !state.aiOn;
    localStorage.setItem('ai', state.aiOn ? 'on' : 'off');
    showAISwitch();
    refresh(false);  // redraws the cards; with the switch off no AI request is made
  };
  $('ai-plant').onclick = plant;
  state.folder = data.folder.split(/[\\/]/).slice(-2).join('/');
  if (!state.cases.length) throw new Error('This data folder has no renewal that a viewer can see.');
  $('case').replaceChildren(...state.cases.map((c, i) => new Option(`${c.city} ${c.shift.toLowerCase()} · ${c.supplier} · ${c.lot} · ${c.title}`, i)));
  $('case').onchange = (e) => pickCase(Number(e.target.value));
  $('slider').oninput = (e) => { stopPlaying(); goto(Number(e.target.value)); };
  $('play').onclick = togglePlay;
  $('outsider').onclick = () => {
    state.outsider = !state.outsider;
    $('outsider').setAttribute('aria-pressed', String(state.outsider));
    $('outsider').textContent = state.outsider ? 'Back to my view' : 'View as outsider';
    const at = state.minutes;
    pickCase(Number($('case').value));
    goto(at);
  };
  document.querySelector('[data-kind="reset"]').onclick = () => attack('reset');
  $('logbtn').onclick = () => toggleLog();
  $('log-close').onclick = () => toggleLog(false);
  $('copylog').onclick = (e) => navigator.clipboard.writeText(logAsText(state.brief)).then(
    () => { e.target.textContent = 'Copied'; setTimeout(() => { e.target.textContent = 'Copy'; }, 1500); },
    () => { e.target.textContent = 'Copy not allowed'; });
  $('drawer-close').onclick = $('scrim').onclick = closeDrawer;
  $('tourbtn').onclick = () => showTour(0);
  $('tour-next').onclick = () => showTour(tourAt + 1);
  $('tour-skip').onclick = () => showTour(-1);
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    if (!$('drawer').hidden) closeDrawer();          // close the topmost layer first
    else if (!$('tour').hidden) showTour(-1);
    else if (!$('logpanel').hidden) toggleLog(false);
  });
  drawTests();
  pickCase(0);
  const at = params.get('at');
  if (at) goto(toMinutes(`${caseDate()}T${at}`));
}

if (location.protocol === 'file:') {
  fail('This page needs its local server. In the Renewal folder run "py -m renewal serve", then open http://127.0.0.1:8000');
} else {
  start().catch((error) => fail(error.message));
}
