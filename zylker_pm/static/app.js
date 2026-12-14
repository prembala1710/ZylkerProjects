/* Zylker Projects - single-page UI. No frameworks, no innerHTML: every piece of user text is
   inserted with textContent/createTextNode, so stored content can never become markup. */
(() => {
'use strict';

/* ============================== DOM helpers ============================== */
const SVG_NS = 'http://www.w3.org/2000/svg';

function addChildren(el, kids) {
  for (const k of kids.flat(Infinity)) {
    if (k === null || k === undefined || k === false) continue;
    el.append(k instanceof Node ? k : document.createTextNode(String(k)));
  }
}
function make(create, tag, attrs, kids) {
  const el = create(tag);
  let value;
  for (const [name, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (name === 'class') el.setAttribute('class', v);
    else if (name === 'text') el.textContent = v;
    else if (name === 'style') Object.assign(el.style, v); // CSSOM: allowed by the CSP, unlike style="" attributes
    else if (name === 'dataset') Object.assign(el.dataset, v);
    else if (name === 'value') value = v; // applied last so <select> options already exist
    else if (name.startsWith('on') && typeof v === 'function') el.addEventListener(name.slice(2), v);
    else el.setAttribute(name, v === true ? '' : String(v));
  }
  addChildren(el, kids);
  if (value !== undefined) el.value = value;
  return el;
}
const h = (tag, attrs, ...kids) => make((t) => document.createElement(t), tag, attrs, kids);
// Element.append(null) renders the text "null"; put() skips null/false like h() does.
const put = (el, ...kids) => { addChildren(el, kids); return el; };
const sv = (tag, attrs, ...kids) => make((t) => document.createElementNS(SVG_NS, t), tag, attrs, kids);
const $ = (sel, root = document) => root.querySelector(sel);
const clear = (el) => el.replaceChildren();

/* ============================== constants & formatting ============================== */
const STATUS_LABEL = { todo: 'To do', in_progress: 'In progress', in_review: 'In review', blocked: 'Blocked', done: 'Done', cancelled: 'Cancelled' };
const PRIORITY_LABEL = { low: 'Low', medium: 'Medium', high: 'High', critical: 'Critical' };
const TYPE_LABEL = { task: 'Task', bug: 'Bug', story: 'Story', epic: 'Epic' };
const HEALTH_LABEL = { on_track: 'On track', at_risk: 'At risk', off_track: 'Off track', complete: 'Complete', not_started: 'Not started', on_hold: 'On hold' };
const PROJECT_STATUS_LABEL = { planning: 'Planning', active: 'Active', on_hold: 'On hold', completed: 'Completed', archived: 'Archived' };
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const ROLES = ['viewer', 'member', 'manager', 'admin'];

const state = { token: null, me: null, meta: null, users: [], projects: [], today: '', pendingTask: null, projectCache: {} };

const parseDate = (s) => { if (!s) return null; const [y, m, d] = s.split('-').map(Number); return new Date(y, m - 1, d); };
const dayDiff = (a, b) => Math.round((parseDate(b) - parseDate(a)) / 86400000);
const isoDate = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
function addDays(s, n) { const d = parseDate(s); d.setDate(d.getDate() + n); return isoDate(d); }
function fmtDate(s) {
  const d = parseDate(s);
  if (!d) return '\u2014';
  const same = state.today && d.getFullYear() === parseDate(state.today).getFullYear();
  return `${d.getDate()} ${MONTHS[d.getMonth()]}${same ? '' : ' ' + d.getFullYear()}`;
}
const fmtHours = (n) => (n === null || n === undefined ? '\u2014' : `${Math.round(n * 10) / 10}h`);
function fmtAgo(iso) {
  const secs = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (secs < 60) return 'just now';
  if (secs < 3600) return `${Math.floor(secs / 60)}m ago`;
  if (secs < 86400) return `${Math.floor(secs / 3600)}h ago`;
  if (secs < 86400 * 14) return `${Math.floor(secs / 86400)}d ago`;
  return fmtDate(iso.slice(0, 10));
}
function dueText(task) {
  if (!task.due_date) return null;
  return h('span', { class: task.is_overdue ? 'overdue-text' : '', title: task.is_overdue ? 'Overdue' : 'Due date' }, fmtDate(task.due_date));
}
const strHash = (s) => { let x = 0; for (const c of s) x = (x * 31 + c.charCodeAt(0)) >>> 0; return x; };
function avatar(user) {
  if (!user) return h('span', { class: 'avatar none', title: 'Unassigned' }, '?');
  const initials = user.display_name.split(/\s+/).map((w) => w[0]).slice(0, 2).join('').toUpperCase();
  return h('span', { class: 'avatar c' + (strHash(user.username) % 8), title: user.display_name }, initials);
}
const badge = (kind, text, title) => h('span', { class: 'badge ' + kind, title }, text);
const statusBadge = (s) => badge(s, STATUS_LABEL[s] || s);
const priorityBadge = (p) => badge(p, PRIORITY_LABEL[p] || p);
const healthBadge = (hl) => badge(hl.status, HEALTH_LABEL[hl.status], hl.reasons.join('\n'));
function progressBar(pct, kind) {
  return h('div', { class: 'bar ' + (kind || ''), role: 'progressbar', 'aria-valuenow': Math.round(pct), 'aria-valuemin': 0, 'aria-valuemax': 100 },
    h('span', { style: { width: Math.max(0, Math.min(100, pct)) + '%' } }));
}
const hasRole = (role) => ROLES.indexOf(state.me.role) >= ROLES.indexOf(role);
const isMember = (project) => project.members.some((m) => m.username === state.me.username);
const canWrite = (project) => project.status !== 'archived' && (hasRole('manager') || (state.me.role === 'member' && isMember(project)));
const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

/* ============================== API ============================== */
class ApiError extends Error {
  constructor(status, error) {
    let msg = (error && error.message) || (status === 0 ? 'Cannot reach the server' : `Request failed (${status})`);
    if (error && error.details && typeof error.details === 'object') {
      const parts = Object.entries(error.details).filter(([, v]) => typeof v === 'string').map(([k, v]) => `${k}: ${v}`);
      if (parts.length) msg += ' \u2014 ' + parts.join('; ');
    }
    super(msg);
    this.status = status;
    this.code = error && error.code;
  }
}
async function api(path, opts = {}) {
  const url = new URL('/api' + path, location.origin);
  for (const [k, v] of Object.entries(opts.query || {})) if (v !== '' && v !== null && v !== undefined) url.searchParams.set(k, v);
  const headers = { Authorization: 'Bearer ' + state.token };
  let body;
  if (opts.body !== undefined) {
    headers['Content-Type'] = opts.contentType || 'application/json';
    body = opts.contentType ? opts.body : JSON.stringify(opts.body);
  }
  let res;
  try { res = await fetch(url, { method: opts.method || 'GET', headers, body }); } catch (e) { throw new ApiError(0, null); }
  if (res.status === 204) return null;
  if (opts.blob && res.ok) return res.blob();
  let data = null;
  try { data = await res.json(); } catch (e) { /* not JSON */ }
  if (res.status === 401 && state.me) signOut('Your session has ended. Please sign in again.'); // not while signing in
  if (!res.ok) throw new ApiError(res.status, data && data.error);
  return data;
}

/* ============================== widgets: toast, modal ============================== */
function toast(message, kind) {
  let box = $('.toasts');
  if (!box) { box = h('div', { class: 'toasts', role: 'status', 'aria-live': 'polite' }); document.body.append(box); }
  const el = h('div', { class: 'toast ' + (kind || '') }, message);
  box.append(el);
  setTimeout(() => el.remove(), kind === 'error' ? 7000 : 3500);
}
const modalStack = [];
function openModal({ title, content, footer, narrow, onClose }) {
  const returnTo = document.activeElement;
  const backdrop = h('div', { class: 'backdrop' });
  const dialog = h('div', { class: 'modal' + (narrow ? ' narrow' : ''), role: 'dialog', 'aria-modal': 'true', 'aria-label': title || 'Dialog' });
  const handle = { el: dialog, close() {
    document.removeEventListener('keydown', onKey);
    modalStack.splice(modalStack.indexOf(handle), 1);
    backdrop.remove();
    if (returnTo && returnTo.focus && document.contains(returnTo)) returnTo.focus();
    if (onClose) onClose();
  } };
  const onKey = (e) => { if (e.key === 'Escape' && modalStack[modalStack.length - 1] === handle) handle.close(); };
  if (title) dialog.append(h('div', { class: 'modal-head' }, h('h2', { text: title }), h('span', { class: 'spacer' }),
    h('button', { class: 'btn ghost', 'aria-label': 'Close', onclick: () => handle.close() }, '\u2715')));
  dialog.append(h('div', { class: 'modal-body' }, content));
  if (footer) dialog.append(h('div', { class: 'modal-foot' }, footer));
  backdrop.append(dialog);
  backdrop.addEventListener('mousedown', (e) => { if (e.target === backdrop) handle.close(); });
  document.addEventListener('keydown', onKey);
  modalStack.push(handle);
  document.body.append(backdrop);
  dialog.setAttribute('tabindex', '-1'); // lets focus land on the dialog itself when content renders later
  (dialog.querySelector('input:not([type=hidden]), textarea, select') || dialog.querySelector('button') || dialog).focus();
  return handle;
}
function confirmBox(message, confirmLabel, danger) {
  return new Promise((resolve) => {
    let settled = false;
    const done = (v) => { if (!settled) { settled = true; resolve(v); } };
    const m = openModal({ title: 'Please confirm', narrow: true, onClose: () => done(false), content: h('p', { text: message }),
      footer: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'),
        h('button', { class: 'btn ' + (danger ? 'danger' : 'primary'), onclick: () => { done(true); m.close(); } }, confirmLabel || 'Confirm')] });
  });
}
const field = (label, control, hint) => h('label', { class: 'field' }, label, control, hint ? h('span', { class: 'small muted', text: hint }) : null);
const optionList = (pairs) => pairs.map(([value, label]) => h('option', { value }, label));
const userPairs = (list, blank) => [...(blank ? [['', blank]] : []), ...list.map((u) => [u.username, u.display_name])];

async function guarded(button, fn) {
  button.disabled = true;
  try { return await fn(); } catch (e) { toast(e.message, 'error'); } finally { button.disabled = false; }
}

/* ============================== session & shell ============================== */
function saveToken(token, remember) {
  localStorage.removeItem('zpm_token'); sessionStorage.removeItem('zpm_token');
  (remember ? localStorage : sessionStorage).setItem('zpm_token', token);
}
function signOut(message) {
  localStorage.removeItem('zpm_token'); sessionStorage.removeItem('zpm_token');
  state.token = null; state.me = null; state.projectCache = {};
  showLogin(message);
}
function showLogin(message) {
  const root = $('#root');
  clear(root);
  const input = h('input', { type: 'password', autocomplete: 'off', placeholder: 'zpm_\u2026', required: true, id: 'token-input' });
  const remember = h('input', { type: 'checkbox', id: 'remember' });
  const error = h('p', { class: 'error-text', role: 'alert', text: message || '' });
  const form = h('form', { class: 'stack', onsubmit: async (e) => {
    e.preventDefault();
    error.textContent = '';
    state.token = input.value.trim();
    try {
      await loadSession();
      saveToken(state.token, remember.checked);
      renderShell();
      location.hash = '#/dashboard';
      route();
    } catch (err) {
      state.token = null;
      error.textContent = err.status === 401 ? 'That token was not recognised.' : err.message;
    }
  } },
    field('API token', input, 'Ask an admin for a token, or run `zylker-pm create-user`.'),
    h('label', { class: 'row small' }, remember, 'Remember me on this device'),
    error, h('button', { class: 'btn primary', type: 'submit' }, 'Sign in'));
  root.append(h('div', { class: 'login' }, h('div', { class: 'card stack' },
    h('div', { class: 'brand' }, logo(), 'Zylker Projects'), h('p', { class: 'muted', text: 'Sign in to plan, track and deliver your organisation\u2019s projects.' }), form)));
  input.focus();
}
const logo = () => sv('svg', { width: 28, height: 28, viewBox: '0 0 32 32', 'aria-hidden': 'true' },
  sv('rect', { width: 32, height: 32, rx: 8, fill: '#3d5afe' }),
  sv('path', { d: 'M9 10h14l-9 12h9', fill: 'none', stroke: '#fff', 'stroke-width': 3, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' }));

async function loadSession() {
  const [me, meta, users, projects] = await Promise.all([api('/me'), api('/meta'), api('/users'), api('/projects')]);
  Object.assign(state, { me, meta, users: users.items, projects: projects.items, today: meta.today });
}
async function refreshProjects() {
  state.projects = (await api('/projects')).items;
  state.projectCache = {};
  renderProjectNav();
}
async function getProject(key) {
  if (!state.projectCache[key]) state.projectCache[key] = await api('/projects/' + key);
  return state.projectCache[key];
}

function renderShell() {
  const root = $('#root');
  clear(root);
  const searchBox = h('input', { type: 'search', placeholder: 'Search tasks by title or key\u2026', 'aria-label': 'Search tasks', autocomplete: 'off' });
  const results = h('div', { class: 'search-results hidden' });
  let timer;
  searchBox.addEventListener('input', () => {
    clearTimeout(timer);
    const q = searchBox.value.trim();
    if (!q) { results.classList.add('hidden'); return; }
    timer = setTimeout(async () => {
      try {
        const data = await api('/tasks', { query: { q, limit: 8, sort: '-updated_at' } });
        clear(results);
        if (!data.items.length) results.append(h('div', { class: 'empty small', text: 'No matching tasks' }));
        for (const t of data.items) results.append(h('button', { type: 'button', onclick: () => { results.classList.add('hidden'); searchBox.value = ''; openTaskFromAnywhere(t.key); } },
          h('strong', { class: 'nowrap', text: t.key }), h('span', { class: 'grow', text: t.title }), statusBadge(t.status)));
        results.classList.remove('hidden');
      } catch (e) { /* ignore transient search errors */ }
    }, 250);
  });
  searchBox.addEventListener('keydown', (e) => { if (e.key === 'Escape') { results.classList.add('hidden'); searchBox.blur(); } });
  document.addEventListener('click', (e) => { if (!e.target.closest('.search')) results.classList.add('hidden'); });

  const sidebar = h('aside', { class: 'sidebar', 'aria-label': 'Primary' },
    h('div', { class: 'brand' }, logo(), 'Zylker Projects'),
    h('a', { class: 'nav-link', href: '#/dashboard', dataset: { route: 'dashboard' } }, 'Dashboard'),
    h('a', { class: 'nav-link', href: '#/mine', dataset: { route: 'mine' } }, 'My tasks'),
    h('a', { class: 'nav-link', href: '#/team', dataset: { route: 'team' } }, 'Team workload'),
    h('div', { class: 'nav-heading', text: 'Projects' }),
    h('div', { id: 'project-nav' }),
    hasRole('manager') ? h('button', { class: 'btn small', style: { margin: '8px 10px' }, onclick: openCreateProject }, '+ New project') : null,
    hasRole('admin') ? h('div', { class: 'nav-heading', text: 'Admin' }) : null,
    hasRole('admin') ? h('a', { class: 'nav-link', href: '#/users', dataset: { route: 'users' } }, 'Users & access') : null);

  const topbar = h('header', { class: 'topbar' }, h('div', { class: 'search' }, searchBox, results), h('span', { class: 'spacer' }),
    avatar(state.me), h('div', { class: 'user-chip' }, h('div', { text: state.me.display_name }), h('div', { class: 'small muted', text: state.me.role })),
    h('button', { class: 'btn small', onclick: () => signOut('You have been signed out.') }, 'Sign out'));
  root.append(h('div', { class: 'layout' }, sidebar, h('div', { class: 'main' }, topbar, h('main', { class: 'content', id: 'view', tabindex: '-1' }))));
  renderProjectNav();
}
function renderProjectNav() {
  const box = $('#project-nav');
  if (!box) return;
  clear(box);
  for (const p of state.projects) box.append(h('a', { class: 'nav-link', href: '#/p/' + p.key, dataset: { route: 'p/' + p.key } },
    h('span', { class: 'nav-key', text: p.key }), h('span', { class: 'ellipsis', text: p.name })));
  highlightNav();
}
function highlightNav() {
  const here = location.hash.replace(/^#\//, '');
  for (const a of document.querySelectorAll('.nav-link[data-route]')) a.classList.toggle('active', here === a.dataset.route || here.startsWith(a.dataset.route + '/'));
}

/* ============================== router ============================== */
let renderCount = 0;
async function route() {
  if (!state.token) return;
  const mine = ++renderCount;
  const alive = () => mine === renderCount;
  const view = $('#view');
  if (!view) return;
  highlightNav();
  const [a, b, c] = (location.hash.replace(/^#\/?/, '') || 'dashboard').split('/');
  try {
    if (a === 'p' && b) await projectView(view, b.toUpperCase(), c || 'board', alive);
    else if (a === 't' && b) { state.pendingTask = b.toUpperCase(); const t = await api('/tasks/' + state.pendingTask); location.replace('#/p/' + t.project + '/board'); }
    else if (a === 'mine') await myTasksView(view, alive);
    else if (a === 'team') await teamView(view, alive);
    else if (a === 'users' && hasRole('admin')) await usersView(view, alive);
    else await dashboardView(view, alive);
  } catch (e) {
    if (!alive() || !state.token) return;
    clear(view);
    view.append(h('div', { class: 'card empty' }, h('h2', { text: e.status === 404 ? 'Not found' : 'Something went wrong' }), h('p', { text: e.message }),
      h('button', { class: 'btn', onclick: route }, 'Try again')));
  }
}
window.addEventListener('hashchange', route);

/* ============================== dashboard ============================== */
function kpi(label, value, kind) { return h('div', { class: 'card kpi ' + (kind || '') }, h('div', { class: 'label', text: label }), h('div', { class: 'value', text: value })); }

async function dashboardView(view, alive) {
  const [portfolio, digest, workload] = await Promise.all([api('/reports/portfolio'), api('/reports/digest', { query: { days: 7 } }), api('/reports/workload')]);
  if (!alive()) return;
  clear(view);
  const t = portfolio.totals;
  const risky = (t.by_health.at_risk || 0) + (t.by_health.off_track || 0);
  view.append(
    h('div', { class: 'page-head' }, h('div', { class: 'titles' }, h('h1', { text: 'Dashboard' }), h('p', { class: 'muted', text: `Portfolio overview as of ${fmtDate(portfolio.as_of)}` })),
      hasRole('manager') ? h('button', { class: 'btn primary', onclick: openCreateProject }, '+ New project') : null),
    h('div', { class: 'grid kpis' }, kpi('Projects', t.projects), kpi('Open tasks', t.open_tasks), kpi('Overdue tasks', t.overdue_tasks, t.overdue_tasks ? 'bad' : ''), kpi('At risk / off track', risky, risky ? 'warn' : '')),
    h('div', { class: 'card flush', style: { marginTop: '16px' } }, portfolioTable(portfolio.projects)),
    h('div', { class: 'grid two', style: { marginTop: '16px' } }, attentionCard(digest), workloadCard(workload)));
}
function portfolioTable(projects) {
  if (!projects.length) return h('div', { class: 'empty', text: 'No projects yet. Create one to get started.' });
  return h('table', { class: 'table' }, h('thead', {}, h('tr', {}, ['Project', 'Health', 'Progress', 'Open', 'Overdue', 'Next milestone', 'Due'].map((x) => h('th', { text: x })))),
    h('tbody', {}, projects.map((p) => h('tr', { class: 'click', tabindex: 0, onclick: () => { location.hash = '#/p/' + p.key; }, onkeydown: (e) => { if (e.key === 'Enter') location.hash = '#/p/' + p.key; } },
      h('td', {}, h('strong', { text: p.name }), h('div', { class: 'small muted', text: `${p.key} \u00b7 ${PROJECT_STATUS_LABEL[p.status]} \u00b7 ${p.owner ? p.owner.display_name : 'no owner'}` })),
      h('td', {}, healthBadge(p.health)),
      h('td', { style: { minWidth: '150px' } }, h('div', { class: 'row' }, progressBar(p.progress.tasks_pct), h('span', { class: 'small nowrap', text: `${Math.round(p.progress.tasks_pct)}%` }))),
      h('td', { text: p.open_tasks }),
      h('td', { class: p.overdue ? 'overdue-text' : '', text: p.overdue }),
      h('td', {}, p.next_milestone ? h('span', {}, p.next_milestone.name, ' ', badge(p.next_milestone.status === 'overdue' ? 'overdue' : 'open', fmtDate(p.next_milestone.due_date))) : '\u2014'),
      h('td', { class: 'nowrap' }, p.due_date ? [fmtDate(p.due_date), p.days_remaining !== null ? h('div', { class: 'small ' + (p.days_remaining < 0 ? 'overdue-text' : 'muted'), text: p.days_remaining < 0 ? `${-p.days_remaining}d late` : `${p.days_remaining}d left` }) : null] : '\u2014')))));
}
function attentionCard(digest) {
  const items = digest.groups.flatMap((g) => [
    ...g.overdue.map((t) => ({ ...t, who: g.assignee, late: true })),
    ...g.due_soon.map((t) => ({ ...t, who: g.assignee, late: false }))]);
  items.sort((a, b) => (b.late - a.late) || a.due_date.localeCompare(b.due_date));
  const card = h('div', { class: 'card' }, h('h2', { text: 'Needs attention' }), h('p', { class: 'small muted', text: `${digest.overdue_count} overdue \u00b7 ${digest.due_soon_count} due within ${digest.days} days` }));
  if (!items.length) card.append(h('div', { class: 'empty', text: 'Nothing overdue or due soon \u2014 nice.' }));
  for (const t of items.slice(0, 10)) card.append(h('div', { class: 'item' }, avatar(t.who), h('a', { class: 'grow', href: '#/t/' + t.key }, h('strong', { text: t.key }), ' ', t.title),
    t.late ? h('span', { class: 'overdue-text small nowrap', text: `${t.days_overdue}d overdue` }) : h('span', { class: 'small muted nowrap', text: t.days_until_due === 0 ? 'due today' : `in ${t.days_until_due}d` })));
  if (items.length > 10) card.append(h('p', { class: 'small muted', text: `\u2026and ${items.length - 10} more` }));
  return card;
}
function utilCell(item) {
  const pct = item.utilization_pct;
  const kind = item.overallocated ? 'bad' : pct !== null && pct >= 85 ? 'warn' : 'ok';
  return h('div', { class: 'row util-cell' }, progressBar(Math.min(pct || 0, 100), kind),
    h('span', { class: 'small nowrap ' + (item.overallocated ? 'overdue-text' : ''), text: `${fmtHours(item.scheduled_hours)} / ${fmtHours(item.capacity_hours)}` }));
}
function workloadCard(workload) {
  const card = h('div', { class: 'card' }, h('h2', { text: 'Team workload' }), h('p', { class: 'small muted', text: `Estimated work due within ${workload.weeks} weeks vs capacity` }));
  const rows = workload.items.filter((i) => i.open_tasks || i.scheduled_hours);
  if (!rows.length) card.append(h('div', { class: 'empty', text: 'No assigned work in the window.' }));
  for (const i of rows) card.append(h('div', { class: 'item' }, avatar(i.user), h('span', { class: 'grow', text: i.user.display_name }), utilCell(i)));
  return card;
}

/* ============================== my tasks & team ============================== */
async function myTasksView(view, alive) {
  const data = await api('/tasks', { query: { assignee: 'me', open: 'true', sort: 'due_date,-priority', limit: 200 } });
  if (!alive()) return;
  clear(view);
  const today = state.today, week = addDays(today, 7);
  const groups = [['Overdue', (t) => t.is_overdue], ['Due this week', (t) => !t.is_overdue && t.due_date && t.due_date <= week],
    ['Later', (t) => t.due_date && t.due_date > week], ['No due date', (t) => !t.due_date]];
  view.append(h('div', { class: 'page-head' }, h('div', { class: 'titles' }, h('h1', { text: 'My tasks' }), h('p', { class: 'muted', text: `${plural(data.total, 'open task')} assigned to you` }))));
  if (!data.items.length) view.append(h('div', { class: 'card empty', text: 'You have no open tasks. Enjoy the quiet.' }));
  for (const [title, test] of groups) {
    const rows = data.items.filter(test);
    if (!rows.length) continue;
    view.append(h('div', { class: 'card flush', style: { marginBottom: '16px' } }, h('div', { style: { padding: '12px 16px 0' } }, h('h2', { text: `${title} (${rows.length})` })), taskTable(rows, { showProject: true })));
  }
}
async function teamView(view, alive) {
  const [workload, ts] = await Promise.all([api('/reports/workload', { query: { weeks: 4 } }), api('/reports/timesheet', { query: { from: addDays(state.today, -13), to: state.today } })]);
  if (!alive()) return;
  clear(view);
  view.append(h('div', { class: 'page-head' }, h('div', { class: 'titles' }, h('h1', { text: 'Team workload' }), h('p', { class: 'muted', text: 'Next four weeks, based on estimates and due dates of open tasks.' }))),
    h('div', { class: 'card flush' }, h('table', { class: 'table' },
      h('thead', {}, h('tr', {}, ['Person', 'Open', 'Overdue', 'Scheduled vs capacity', 'Unscheduled', 'Unestimated'].map((x) => h('th', { text: x })))),
      h('tbody', {}, workload.items.map((i) => h('tr', {}, h('td', {}, h('div', { class: 'row' }, avatar(i.user), i.user.display_name, i.overallocated ? badge('overdue', 'Overallocated') : null)),
        h('td', { text: i.open_tasks }), h('td', { class: i.overdue ? 'overdue-text' : '', text: i.overdue }), h('td', {}, utilCell(i)),
        h('td', { text: fmtHours(i.unscheduled_hours) }), h('td', { text: i.unestimated_tasks })))))),
    h('div', { class: 'card', style: { marginTop: '16px' } }, h('h2', { text: 'Time logged, last 14 days' }),
      h('p', { class: 'muted', text: hasRole('manager') ? `${fmtHours(ts.total_hours)} across the team` : `${fmtHours(ts.total_hours)} by you` }),
      ts.by_user.length ? ts.by_user.map((u) => h('div', { class: 'item' }, h('span', { class: 'grow', text: u.display_name }), h('strong', { text: fmtHours(u.hours) }))) : h('div', { class: 'empty', text: 'No time logged in this period.' })));
}

/* ============================== task table (shared) ============================== */
function taskTable(tasks, opts = {}) {
  const heads = [opts.showProject ? 'Task' : 'Key', 'Title', 'Status', 'Priority', 'Assignee', 'Due', 'Est / logged'];
  const th = (label) => {
    const sortable = opts.sort && opts.sortable && opts.sortable[label];
    if (!sortable) return h('th', { text: label });
    const active = opts.sort.replace('-', '') === sortable;
    return h('th', { class: 'sortable', tabindex: 0, 'aria-sort': active ? (opts.sort.startsWith('-') ? 'descending' : 'ascending') : 'none',
      onclick: () => opts.onSort(sortable), onkeydown: (e) => { if (e.key === 'Enter') opts.onSort(sortable); } }, label, active ? (opts.sort.startsWith('-') ? ' \u25BE' : ' \u25B4') : '');
  };
  if (!tasks.length) return h('div', { class: 'empty', text: 'No tasks match.' });
  return h('table', { class: 'table' }, h('thead', {}, h('tr', {}, heads.map(th))), h('tbody', {}, tasks.map((t) => h('tr', { class: 'click', tabindex: 0,
    onclick: () => openTask(t.key), onkeydown: (e) => { if (e.key === 'Enter') openTask(t.key); } },
    h('td', { class: 'nowrap' }, h('strong', { text: t.key })),
    h('td', {}, t.title, t.parent ? h('span', { class: 'chip', style: { marginLeft: '6px' }, text: 'sub of ' + t.parent }) : null,
      t.blocked_by_open ? h('span', { class: 'chip', style: { marginLeft: '6px' }, title: 'Waiting on open tasks', text: '\u{1F512} ' + t.blocked_by_open }) : null,
      t.labels.map((l) => h('span', { class: 'chip', style: { marginLeft: '6px' }, text: l }))),
    h('td', {}, statusBadge(t.status)), h('td', {}, priorityBadge(t.priority)),
    h('td', {}, h('div', { class: 'row' }, avatar(t.assignee), t.assignee ? h('span', { class: 'small', text: t.assignee.display_name }) : null)),
    h('td', { class: 'nowrap' }, dueText(t) || '\u2014'),
    h('td', { class: 'nowrap small', text: `${fmtHours(t.estimate_hours)} / ${fmtHours(t.logged_hours || null)}` })))));
}

/* ============================== project view ============================== */
const TABS = [['board', 'Board'], ['list', 'List'], ['timeline', 'Timeline'], ['milestones', 'Milestones'], ['reports', 'Reports'], ['activity', 'Activity'], ['settings', 'Settings']];

async function projectView(view, key, tab, alive) {
  const [project, summary] = await Promise.all([api('/projects/' + key), api(`/projects/${key}/summary`)]);
  state.projectCache[key] = project;
  if (!alive()) return;
  if (!TABS.some(([id]) => id === tab)) tab = 'board';
  clear(view);
  const headerBox = h('div');
  const renderHeader = (s) => {
    clear(headerBox);
    const m = s.metrics;
    headerBox.append(h('div', { class: 'page-head' },
      h('div', { class: 'titles' }, h('div', { class: 'row wrap' }, h('h1', { text: project.name }), badge(project.status, PROJECT_STATUS_LABEL[project.status]), healthBadge(s.health)),
        h('p', { class: 'muted' }, `${project.key} \u00b7 owner ${project.owner ? project.owner.display_name : '\u2014'} \u00b7 ${fmtDate(project.start_date)} \u2192 ${fmtDate(project.due_date)}`),
        project.description ? h('p', { class: 'small', text: project.description }) : null,
        s.health.reasons.length ? h('ul', { class: 'reasons' }, s.health.reasons.map((r) => h('li', { text: r }))) : null),
      h('div', { style: { minWidth: '220px' } }, h('div', { class: 'row' }, progressBar(s.progress.tasks_pct, 'ok'), h('strong', { text: `${Math.round(s.progress.tasks_pct)}%` })),
        h('div', { class: 'small muted', text: `${m.done}/${m.leaf_tasks} done \u00b7 ${m.overdue} overdue \u00b7 ${m.blocked} waiting/blocked` })),
      canWrite(project) ? h('button', { class: 'btn primary', onclick: () => openCreateTask(project) }, '+ New task') : null));
  };
  renderHeader(summary);
  const refreshHeader = async () => renderHeader(await api(`/projects/${key}/summary`));
  const body = h('div');
  view.append(headerBox, h('nav', { class: 'tabs', 'aria-label': 'Project sections' }, TABS.map(([id, label]) => h('a', { href: `#/p/${key}/${id}`, class: id === tab ? 'active' : '', 'aria-current': id === tab ? 'page' : null }, label))), body);
  const tabs = { board: boardTab, list: listTab, timeline: timelineTab, milestones: milestonesTab, reports: reportsTab, activity: activityTab, settings: settingsTab };
  await tabs[tab](body, { project, summary, key, refreshHeader, alive });
  if (alive() && state.pendingTask) { const k = state.pendingTask; state.pendingTask = null; openTask(k); }
}

/* ---------- board ---------- */
async function boardTab(root, ctx) {
  const { project, key } = ctx;
  const data = await api(`/projects/${key}/board`);
  if (!ctx.alive()) return;
  const filter = { assignee: '', q: '', showCancelled: false };
  const editable = canWrite(project);
  const board = h('div', { class: 'board' });
  const match = (t) => (!filter.assignee || (filter.assignee === 'me' ? t.assignee && t.assignee.username === state.me.username : filter.assignee === 'none' ? !t.assignee : t.assignee && t.assignee.username === filter.assignee))
    && (!filter.q || (t.key + ' ' + t.title + ' ' + t.labels.join(' ')).toLowerCase().includes(filter.q.toLowerCase()));
  let dragging = null;

  function card(t) {
    const el = h('article', { class: 'task-card ' + (t.priority === 'critical' ? 'crit' : t.priority === 'high' ? 'high' : ''), tabindex: 0, role: 'button', draggable: editable ? 'true' : null,
      'aria-label': `${t.key} ${t.title}`, onclick: () => openTask(t.key), onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openTask(t.key); } } },
      h('div', { class: 'row' }, h('span', { class: 'key', text: t.key }), h('span', { class: 'chip', text: TYPE_LABEL[t.type] }), h('span', { class: 'spacer' }), t.priority !== 'medium' ? priorityBadge(t.priority) : null),
      h('div', { class: 'title', text: t.title }),
      h('div', { class: 'meta' }, avatar(t.assignee), dueText(t),
        t.subtasks.total ? h('span', { title: 'Subtasks done', text: `\u2611 ${t.subtasks.done}/${t.subtasks.total}` }) : null,
        t.blocked_by_open ? h('span', { title: 'Waiting on open tasks', text: `\u{1F512} ${t.blocked_by_open}` }) : null,
        t.labels.slice(0, 2).map((l) => h('span', { class: 'chip', text: l }))));
    el.addEventListener('dragstart', (e) => {
      dragging = t; el.classList.add('dragging'); e.dataTransfer.setData('text/plain', t.key); e.dataTransfer.effectAllowed = 'move';
      const allowed = state.meta.transitions[t.status] || [];
      for (const c of board.children) c.classList.toggle('allowed', allowed.includes(c.dataset.status));
    });
    el.addEventListener('dragend', () => { dragging = null; el.classList.remove('dragging'); for (const c of board.children) c.classList.remove('allowed', 'over'); });
    return el;
  }

  async function moveTo(task, status) {
    if (task.status === status) return;
    try {
      const updated = await api('/tasks/' + task.key, { method: 'PATCH', body: { status } });
      for (const col of data.columns) col.tasks = col.tasks.filter((x) => x.key !== task.key);
      data.columns.find((c) => c.status === updated.status).tasks.push(updated);
      toast(`${task.key} moved to ${STATUS_LABEL[status]}`, 'ok');
      ctx.refreshHeader();
    } catch (e) { toast(e.message, 'error'); }
    render();
  }

  function column(col) {
    const tasks = col.tasks.filter(match);
    const list = h('div', { class: 'cards' }, tasks.map(card));
    const el = h('section', { class: 'column', dataset: { status: col.status }, 'aria-label': STATUS_LABEL[col.status] },
      h('header', {}, h('span', { class: 'dot ' + col.status }), STATUS_LABEL[col.status], h('span', { class: 'count', text: tasks.length }), h('span', { class: 'spacer' }),
        editable && ['todo', 'in_progress'].includes(col.status) ? h('button', { class: 'btn ghost small', 'aria-label': `Add task to ${STATUS_LABEL[col.status]}`, onclick: () => quickAdd(col, el, list) }, '+') : null),
      list, !tasks.length ? h('div', { class: 'small muted', text: 'No tasks' }) : null);
    el.addEventListener('dragover', (e) => { if (dragging) { e.preventDefault(); el.classList.add('over'); } });
    el.addEventListener('dragleave', (e) => { if (!el.contains(e.relatedTarget)) el.classList.remove('over'); });
    el.addEventListener('drop', (e) => { e.preventDefault(); el.classList.remove('over'); if (dragging) moveTo(dragging, col.status); });
    return el;
  }
  function quickAdd(col, colEl, list) {
    if ($('.quick-add', colEl)) return;
    const input = h('input', { type: 'text', placeholder: 'Task title, then Enter', 'aria-label': 'New task title', maxlength: 200 });
    const form = h('form', { class: 'quick-add', onsubmit: async (e) => {
      e.preventDefault();
      if (!input.value.trim()) return;
      try { await api(`/projects/${key}/tasks`, { method: 'POST', body: { title: input.value.trim(), status: col.status } }); route(); } catch (err) { toast(err.message, 'error'); }
    } }, input);
    input.addEventListener('keydown', (e) => { if (e.key === 'Escape') form.remove(); });
    list.before(form);
    input.focus();
  }
  function render() {
    clear(board);
    for (const col of data.columns) if (col.status !== 'cancelled' || col.tasks.length || filter.showCancelled) board.append(column(col));
  }

  const members = [...project.members];
  const toolbar = h('div', { class: 'toolbar' },
    h('select', { 'aria-label': 'Filter by assignee', value: filter.assignee, onchange: (e) => { filter.assignee = e.target.value; render(); } },
      optionList([['', 'Everyone'], ['me', 'Assigned to me'], ['none', 'Unassigned'], ...userPairs(members)])),
    h('input', { type: 'search', placeholder: 'Filter cards\u2026', 'aria-label': 'Filter cards', oninput: (e) => { filter.q = e.target.value; render(); } }),
    h('label', { class: 'row small' }, h('input', { type: 'checkbox', onchange: (e) => { filter.showCancelled = e.target.checked; render(); } }), 'Show cancelled'),
    h('span', { class: 'spacer' }),
    data.hidden_closed ? h('span', { class: 'small muted', text: `${plural(data.hidden_closed, 'older closed task')} hidden \u2014 see the List tab` }) : null,
    data.truncated ? h('span', { class: 'small overdue-text', text: 'Board truncated at 500 tasks \u2014 use the List tab' }) : null);
  root.append(toolbar, board);
  render();
}

/* ---------- list ---------- */
async function listTab(root, ctx) {
  const { project, key } = ctx;
  const f = { status: '', assignee: '', priority: '', q: '', open: false, sort: 'key', offset: 0 };
  const LIMIT = 25;
  const results = h('div', { class: 'card flush' });
  const pager = h('div', { class: 'row small muted', style: { marginTop: '10px' } });
  async function load() {
    const data = await api('/tasks', { query: { project: key, status: f.status, assignee: f.assignee, priority: f.priority, q: f.q, open: f.open ? 'true' : '', sort: f.sort, limit: LIMIT, offset: f.offset } });
    if (!ctx.alive()) return;
    clear(results);
    results.append(taskTable(data.items, { sort: f.sort, onSort: (field) => { f.sort = f.sort === field ? '-' + field : field; f.offset = 0; load(); },
      sortable: { Key: 'key', Title: 'title', Status: 'status', Priority: 'priority', Assignee: 'assignee', Due: 'due_date' } }));
    clear(pager);
    const end = Math.min(f.offset + LIMIT, data.total);
    pager.append(h('span', { text: data.total ? `${f.offset + 1}\u2013${end} of ${data.total}` : '0 tasks' }), h('span', { class: 'spacer' }),
      h('button', { class: 'btn small', disabled: f.offset === 0, onclick: () => { f.offset = Math.max(0, f.offset - LIMIT); load(); } }, '\u2039 Prev'),
      h('button', { class: 'btn small', disabled: end >= data.total, onclick: () => { f.offset += LIMIT; load(); } }, 'Next \u203A'));
  }
  const set = (name, transform) => (e) => { f[name] = transform ? transform(e) : e.target.value; f.offset = 0; load(); };
  let timer;
  root.append(h('div', { class: 'toolbar' },
    h('input', { type: 'search', placeholder: 'Search title, description or key\u2026', 'aria-label': 'Search', oninput: (e) => { clearTimeout(timer); const v = e.target.value; timer = setTimeout(() => { f.q = v; f.offset = 0; load(); }, 250); } }),
    h('select', { 'aria-label': 'Status', onchange: set('status') }, optionList([['', 'Any status'], ...state.meta.statuses.map((s) => [s, STATUS_LABEL[s]])])),
    h('select', { 'aria-label': 'Priority', onchange: set('priority') }, optionList([['', 'Any priority'], ...state.meta.priorities.map((p) => [p, PRIORITY_LABEL[p]])])),
    h('select', { 'aria-label': 'Assignee', onchange: set('assignee') }, optionList([['', 'Anyone'], ['me', 'Me'], ['none', 'Unassigned'], ...userPairs(project.members)])),
    h('label', { class: 'row small' }, h('input', { type: 'checkbox', onchange: set('open', (e) => e.target.checked) }), 'Open only'),
    h('span', { class: 'spacer' }),
    h('button', { class: 'btn', onclick: () => downloadCsv(key) }, 'Export CSV')), results, pager);
  await load();
}
async function downloadCsv(key) {
  try {
    const blob = await api(`/projects/${key}/export.csv`, { blob: true });
    const url = URL.createObjectURL(blob);
    const a = h('a', { href: url, download: `${key}-tasks.csv` });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  } catch (e) { toast(e.message, 'error'); }
}

/* ---------- timeline ---------- */
async function timelineTab(root, ctx) {
  const { project, key } = ctx;
  const [tasksResp, ms, cp] = await Promise.all([api('/tasks', { query: { project: key, limit: 200, sort: 'due_date,key', leaf: 'true' } }),
    api(`/projects/${key}/milestones`), api(`/projects/${key}/critical-path`)]);
  if (!ctx.alive()) return;
  const critical = new Set(cp.tasks.filter((t) => t.critical).map((t) => t.key));
  const scheduled = tasksResp.items.filter((t) => (t.start_date || t.due_date) && t.status !== 'cancelled');
  const unscheduled = tasksResp.items.filter((t) => !t.start_date && !t.due_date && t.status !== 'cancelled');
  const dates = [state.today, project.start_date, project.due_date, ...ms.items.map((m) => m.due_date), ...scheduled.flatMap((t) => [t.start_date, t.due_date])].filter(Boolean).sort();
  if (!scheduled.length && !ms.items.length) { root.append(h('div', { class: 'card empty', text: 'Give tasks start and due dates to see them on the timeline.' })); return; }
  const first = addDays(dates[0], -3), last = addDays(dates[dates.length - 1], 3);
  const days = dayDiff(first, last) + 1;
  const px = Math.max(9, Math.min(26, Math.floor(980 / days)));
  const labelW = 270, rowH = 30, headH = 52, msH = 26;
  const x = (d) => labelW + dayDiff(first, d) * px;
  const width = labelW + days * px + 130, height = headH + msH + scheduled.length * rowH + 16;
  const svg = sv('svg', { class: 'chart', width, height, viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': 'Project timeline' });
  // month ticks & week grid
  for (let i = 0; i < days; i++) {
    const d = addDays(first, i), date = parseDate(d);
    if (date.getDate() === 1 || i === 0) svg.append(sv('text', { x: x(d) + 3, y: 18 }, `${MONTHS[date.getMonth()]} ${date.getFullYear()}`), sv('line', { x1: x(d), x2: x(d), y1: 4, y2: height, class: 'grid-line' }));
    if (date.getDay() === 1) { svg.append(sv('line', { x1: x(d), x2: x(d), y1: headH - 14, y2: height, class: 'grid-line', opacity: 0.5 }), sv('text', { x: x(d) + 2, y: headH - 3 }, String(date.getDate()))); }
  }
  svg.append(sv('line', { x1: x(state.today), x2: x(state.today), y1: 2, y2: height, class: 'chart today' }), sv('text', { x: x(state.today) + 4, y: 32, fill: 'currentColor' }, 'Today'));
  ms.items.forEach((m) => {
    const cx = x(m.due_date);
    svg.append(sv('path', { d: `M${cx} ${headH + 4} l8 8 l-8 8 l-8 -8 z`, class: 'tl-ms' }, sv('title', {}, `${m.name} \u2014 ${fmtDate(m.due_date)} (${m.status}, ${Math.round(m.progress)}%)`)),
      sv('text', { x: cx + 12, y: headH + 17 }, m.name));
  });
  scheduled.forEach((t, i) => {
    const y = headH + msH + i * rowH;
    const s = t.start_date || t.due_date, e = t.due_date || t.start_date;
    const bx = x(s), bw = Math.max(px * (dayDiff(s, e) + 1), 8);
    const label = `${t.key}  ${t.title}`;
    const row = sv('g', { class: 'tl-row', tabindex: 0, role: 'button', 'aria-label': `${t.key} ${t.title}, ${STATUS_LABEL[t.status]}`, onclick: () => openTask(t.key), onkeydown: (ev) => { if (ev.key === 'Enter') openTask(t.key); } },
      sv('rect', { class: 'hit', x: 0, y, width, height: rowH }),
      sv('text', { x: 6, y: y + 19, class: 'tl-label' }, label.length > 40 ? label.slice(0, 39) + '\u2026' : label),
      sv('rect', { class: `tl-bar ${t.status} ${critical.has(t.key) ? 'critical' : ''}`, x: bx, y: y + 6, width: bw, height: rowH - 12, rx: 5 },
        sv('title', {}, `${t.key} ${t.title}\n${STATUS_LABEL[t.status]} \u00b7 ${t.assignee ? t.assignee.display_name : 'unassigned'}\n${fmtDate(t.start_date)} \u2192 ${fmtDate(t.due_date)}${critical.has(t.key) ? '\nOn the critical path' : ''}`)));
    svg.append(row);
  });
  root.append(h('div', { class: 'card' }, h('div', { class: 'row wrap', style: { marginBottom: '10px' } }, h('h2', { text: 'Timeline' }), h('span', { class: 'spacer' }),
    h('span', { class: 'legend' }, h('span', {}, h('span', { class: 'sw s-in_progress' }), 'In progress'), h('span', {}, h('span', { class: 'sw s-done' }), 'Done'), h('span', {}, h('span', { class: 'sw s-todo' }), 'To do'),
      h('span', {}, h('span', { class: 'sw s-blocked' }), 'Blocked'), h('span', {}, '\u25C6 Milestone'), h('span', {}, 'Red outline = critical path'))),
    h('div', { class: 'timeline-wrap' }, svg),
    unscheduled.length ? h('p', { class: 'small muted', style: { marginTop: '10px' }, text: `${plural(unscheduled.length, 'task')} without dates are not shown: ${unscheduled.slice(0, 8).map((t) => t.key).join(', ')}${unscheduled.length > 8 ? '\u2026' : ''}` }) : null));
}

/* ---------- milestones ---------- */
async function milestonesTab(root, ctx) {
  const { project, key } = ctx;
  const data = await api(`/projects/${key}/milestones`);
  if (!ctx.alive()) return;
  const manage = hasRole('manager') && project.status !== 'archived';
  const card = h('div', { class: 'card' }, h('div', { class: 'row' }, h('h2', { text: 'Milestones' }), h('span', { class: 'spacer' }),
    manage ? h('button', { class: 'btn primary small', onclick: () => openMilestoneForm(key) }, '+ Add milestone') : null));
  if (!data.items.length) card.append(h('div', { class: 'empty', text: 'No milestones yet. Milestones group tasks around dated goals.' }));
  for (const m of data.items) card.append(h('div', { class: 'item' }, h('div', { class: 'grow' }, h('strong', { text: m.name }), m.description ? h('div', { class: 'small muted', text: m.description }) : null),
    h('div', { style: { width: '170px' } }, h('div', { class: 'row' }, progressBar(m.progress, m.status === 'overdue' ? 'bad' : 'ok'), h('span', { class: 'small', text: `${m.tasks_done}/${m.tasks_total}` }))),
    badge(m.status, m.status === 'achieved' ? 'Achieved' : m.status === 'overdue' ? 'Overdue' : 'Open'), h('span', { class: 'small nowrap muted', text: fmtDate(m.due_date) }),
    manage ? h('button', { class: 'btn small', onclick: () => openMilestoneForm(key, m) }, 'Edit') : null));
  root.append(card);
}
function openMilestoneForm(key, existing) {
  const name = h('input', { type: 'text', value: existing ? existing.name : '', maxlength: 100, required: true });
  const due = h('input', { type: 'date', value: existing ? existing.due_date : '', required: true });
  const desc = h('textarea', { maxlength: 2000, value: existing ? existing.description : '' });
  const save = h('button', { class: 'btn primary', onclick: () => guarded(save, async () => {
    const body = { name: name.value, due_date: due.value, description: desc.value };
    if (existing) await api('/milestones/' + existing.id, { method: 'PATCH', body }); else await api(`/projects/${key}/milestones`, { method: 'POST', body });
    m.close(); route();
  }) }, 'Save');
  const remove = existing ? h('button', { class: 'btn danger', onclick: async () => { if (await confirmBox(`Delete milestone "${existing.name}"? Tasks stay, but lose the link.`, 'Delete', true)) { await guarded(remove, () => api('/milestones/' + existing.id, { method: 'DELETE' })); m.close(); route(); } } }, 'Delete') : null;
  const m = openModal({ title: existing ? 'Edit milestone' : 'New milestone', narrow: true, content: h('div', { class: 'stack' }, field('Name', name), field('Due date', due), field('Description', desc)), footer: [remove, h('span', { class: 'spacer' }), h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), save] });
}

/* ---------- reports ---------- */
async function reportsTab(root, ctx) {
  const { key, summary } = ctx;
  const [work, cp] = await Promise.all([api('/reports/workload', { query: { project: key, weeks: 2 } }), api(`/projects/${key}/critical-path`)]);
  if (!ctx.alive()) return;
  const m = summary.metrics, c = summary.counts;
  const total = c.total || 1;
  const burnBox = h('div');
  const metricSel = h('select', { class: 'inline', 'aria-label': 'Burndown metric', onchange: () => loadBurndown() }, optionList([['tasks', 'Tasks'], ['hours', 'Estimated hours']]));
  async function loadBurndown() {
    const data = await api(`/projects/${key}/burndown`, { query: { metric: metricSel.value } });
    if (!ctx.alive()) return;
    clear(burnBox);
    put(burnBox, burndownChart(data), data.unestimated_tasks && metricSel.value === 'hours' ? h('p', { class: 'small muted', text: `${plural(data.unestimated_tasks, 'task')} without an estimate count as 0 hours.` }) : null);
  }
  root.append(
    h('div', { class: 'grid kpis' }, kpi('Complete', `${Math.round(summary.progress.tasks_pct)}%`), kpi('Open tasks', m.open), kpi('Overdue', m.overdue, m.overdue ? 'bad' : ''), kpi('Due within 7 days', m.due_soon),
      kpi('Waiting / blocked', m.blocked, m.flagged_blocked ? 'warn' : ''), kpi('Unassigned', m.unassigned, m.unassigned ? 'warn' : ''),
      kpi('Hours logged', fmtHours(summary.hours.logged)), kpi('Est. remaining', fmtHours(summary.hours.remaining_estimate))),
    h('div', { class: 'card', style: { marginTop: '16px' } }, h('h2', { text: 'Tasks by status' }),
      h('div', { class: 'stacked', role: 'img', 'aria-label': 'Tasks by status' }, state.meta.statuses.map((s) => h('span', { class: 's-' + s, title: `${STATUS_LABEL[s]}: ${c.by_status[s]}`, style: { width: (100 * c.by_status[s] / total) + '%' } }))),
      h('div', { class: 'legend', style: { marginTop: '8px' } }, state.meta.statuses.map((s) => h('span', {}, h('span', { class: 'sw s-' + s }), `${STATUS_LABEL[s]} ${c.by_status[s]}`)))),
    h('div', { class: 'card', style: { marginTop: '16px' } }, h('div', { class: 'row' }, h('h2', { text: 'Burndown' }), h('span', { class: 'spacer' }), metricSel), burnBox),
    h('div', { class: 'grid two', style: { marginTop: '16px' } }, criticalPathCard(cp),
      h('div', { class: 'card' }, h('h2', { text: 'Workload for this project' }), h('p', { class: 'small muted', text: `Open work due in the next ${work.weeks} weeks vs capacity (across all projects)` }),
        work.items.filter((i) => i.open_tasks || i.scheduled_hours).map((i) => h('div', { class: 'item' }, avatar(i.user), h('span', { class: 'grow', text: i.user.display_name }), utilCell(i))))));
  await loadBurndown();
}
function burndownChart(data) {
  const W = 760, H = 270, L = 44, R = 16, T = 14, B = 34;
  const pts = data.days;
  const max = Math.max(1, ...pts.flatMap((d) => [d.remaining || 0, d.scope || 0, d.ideal || 0]));
  const x = (i) => L + (pts.length < 2 ? 0 : (i * (W - L - R)) / (pts.length - 1));
  const y = (v) => T + (H - T - B) * (1 - v / max);
  const svg = sv('svg', { class: 'chart', viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': `Burndown chart (${data.metric}) from ${data.from} to ${data.to}` });
  const ticks = 4;
  for (let i = 0; i <= ticks; i++) { const v = (max * i) / ticks; svg.append(sv('line', { x1: L, x2: W - R, y1: y(v), y2: y(v), class: 'grid-line' }), sv('text', { x: L - 6, y: y(v) + 4, 'text-anchor': 'end' }, String(Math.round(v * 10) / 10))); }
  const every = Math.max(1, Math.ceil(pts.length / 8));
  pts.forEach((d, i) => { const last = pts.length - 1; if ((i % every === 0 && last - i >= every * 0.6) || i === last) svg.append(sv('text', { x: x(i), y: H - 12, 'text-anchor': 'middle' }, fmtDate(d.date))); });
  const path = (key, step) => {
    let d = '', started = false, prev = null;
    pts.forEach((p, i) => { if (p[key] === null || p[key] === undefined) return; d += `${started ? (step ? `L${x(i)} ${y(prev)} ` : 'L') : 'M'}${x(i)} ${y(p[key])} `; started = true; prev = p[key]; });
    return d;
  };
  svg.append(sv('path', { d: path('ideal'), class: 'chart line ideal' }), sv('path', { d: path('scope', true), class: 'chart line scope' }), sv('path', { d: path('remaining'), class: 'chart line remaining' }));
  const todayIdx = pts.findIndex((p) => p.date === state.today);
  if (todayIdx >= 0) svg.append(sv('line', { x1: x(todayIdx), x2: x(todayIdx), y1: T, y2: H - B, class: 'chart today' }));
  pts.forEach((p, i) => { if (p.remaining !== null) svg.append(sv('circle', { cx: x(i), cy: y(p.remaining), r: 3.2, class: 'pt' }, sv('title', {}, `${fmtDate(p.date)}: ${p.remaining} remaining of ${p.scope} (${p.completed} completed)`))); });
  return h('div', {}, svg, h('div', { class: 'legend' }, h('span', {}, h('span', { class: 'sw s-in_progress' }), 'Remaining'), h('span', {}, h('span', { class: 'sw', style: { background: 'var(--muted)' } }), 'Ideal'),
    h('span', {}, h('span', { class: 'sw', style: { background: 'var(--warn)' } }), 'Scope (rises when tasks are added)'), h('span', { text: 'Dashed red = today' })));
}
function criticalPathCard(cp) {
  const card = h('div', { class: 'card' }, h('h2', { text: 'Critical path' }));
  if (!cp.path.length) { card.append(h('div', { class: 'empty', text: 'No open dependencies yet. Link tasks with "blocked by" to see the critical path.' })); return card; }
  card.append(h('p', { class: 'muted small', text: `Longest chain of dependent open tasks: ${fmtHours(cp.total_hours)} of effort (${cp.assumptions.unit}).` }),
    h('div', { class: 'row wrap', style: { marginBottom: '10px' } }, cp.path.flatMap((k, i) => [i ? h('span', { class: 'muted', text: '\u2192' }) : null, h('a', { href: '#/t/' + k, class: 'badge overdue', text: k })])));
  card.append(h('table', { class: 'table' }, h('thead', {}, h('tr', {}, ['Task', 'Effort', 'Slack'].map((x) => h('th', { text: x })))),
    h('tbody', {}, cp.tasks.map((t) => h('tr', {}, h('td', {}, h('a', { href: '#/t/' + t.key, text: t.key }), ' ', t.title, t.container ? h('span', { class: 'chip', style: { marginLeft: '6px' }, text: 'parent' }) : null),
      h('td', { class: 'nowrap', text: fmtHours(t.duration_hours) }), h('td', { class: 'nowrap' }, t.critical ? badge('overdue', 'critical') : fmtHours(t.slack_hours)))))),
    h('p', { class: 'small muted', text: cp.assumptions.notes }));
  return card;
}

/* ---------- activity ---------- */
function describeActivity(a) {
  const d = a.details || {};
  const t = a.task || '';
  const change = (c) => Object.entries(c || {}).map(([f, [o, n]]) => `${f.replace('_', ' ')}: ${Array.isArray(o) ? o.join(', ') || 'none' : o ?? 'none'} \u2192 ${Array.isArray(n) ? n.join(', ') || 'none' : n ?? 'none'}`).join('; ');
  switch (a.action) {
    case 'task.created': return `created ${t} \u201c${d.title}\u201d`;
    case 'task.updated': return `updated ${t} (${change(d.changes)})`;
    case 'task.status_changed': return `moved ${t}: ${change(d.changes)}`;
    case 'task.deleted': return `deleted ${t} \u201c${d.title}\u201d`;
    case 'task.dependency_added': return `made ${d.blocker} block ${d.blocked}`;
    case 'task.dependency_removed': return `removed the dependency between ${t} and ${d.other}`;
    case 'comment.added': return `commented on ${t}${d.mentions && d.mentions.length ? ' (mentioned ' + d.mentions.join(', ') + ')' : ''}`;
    case 'comment.edited': return `edited a comment on ${t}`;
    case 'comment.deleted': return `deleted a comment on ${t}`;
    case 'time.logged': return `logged ${d.hours}h on ${t} for ${d.work_date}`;
    case 'time.deleted': return `removed a ${d.hours}h time entry from ${t}`;
    case 'milestone.created': return `added milestone \u201c${d.name}\u201d due ${d.due_date}`;
    case 'milestone.updated': return `updated a milestone (${change(d.changes)})`;
    case 'milestone.deleted': return `deleted milestone \u201c${d.name}\u201d`;
    case 'project.created': return `created the project`;
    case 'project.updated': return `updated the project (${change(d.changes)})`;
    case 'project.member_added': return `added ${d.user} to the project`;
    case 'project.member_removed': return `removed ${d.user} from the project`;
    case 'import.completed': return `imported tasks from CSV: ${d.created} created, ${d.skipped_duplicates} skipped, ${d.errors} errors`;
    default: return a.action;
  }
}
function activityItem(a) {
  return h('div', { class: 'item' }, avatar(a.actor), h('div', { class: 'grow' }, h('strong', { text: a.actor ? a.actor.display_name : 'System' }), ' ', describeActivity(a)), h('span', { class: 'small muted nowrap', text: fmtAgo(a.created_at) }));
}
async function activityTab(root, ctx) {
  const first = await api(`/projects/${ctx.key}/activity`, { query: { limit: 40 } });
  if (!ctx.alive()) return;
  const list = h('div'), more = h('div', { style: { marginTop: '10px' } });
  const show = (page) => {
    page.items.forEach((a) => list.append(activityItem(a)));
    clear(more);
    if (page.next_before) more.append(h('button', { class: 'btn', onclick: async (e) => guarded(e.target, async () => show(await api(`/projects/${ctx.key}/activity`, { query: { limit: 40, before: page.next_before } }))) }, 'Load older activity'));
  };
  root.append(h('div', { class: 'card' }, h('h2', { text: 'Activity' }), first.items.length ? list : h('div', { class: 'empty', text: 'Nothing has happened yet.' }), more));
  show(first);
}

/* ---------- settings ---------- */
async function settingsTab(root, ctx) {
  const { project, key } = ctx;
  const manage = hasRole('manager');
  const inputs = {
    name: h('input', { type: 'text', value: project.name, maxlength: 100, disabled: !manage }),
    status: h('select', { value: project.status, disabled: !manage }, optionList(state.meta.project_statuses.map((s) => [s, PROJECT_STATUS_LABEL[s]]))),
    start_date: h('input', { type: 'date', value: project.start_date || '', disabled: !manage }),
    due_date: h('input', { type: 'date', value: project.due_date || '', disabled: !manage }),
    owner: h('select', { value: project.owner ? project.owner.username : '', disabled: !manage }, optionList(userPairs(project.members, '\u2014'))),
    description: h('textarea', { maxlength: 5000, value: project.description, disabled: !manage }),
  };
  const save = h('button', { class: 'btn primary', onclick: () => guarded(save, async () => {
    await api('/projects/' + key, { method: 'PATCH', body: { name: inputs.name.value, status: inputs.status.value, start_date: inputs.start_date.value || null, due_date: inputs.due_date.value || null, owner: inputs.owner.value || null, description: inputs.description.value } });
    toast('Project saved', 'ok'); await refreshProjects(); route();
  }) }, 'Save changes');
  const memberList = h('div');
  const renderMembers = () => {
    clear(memberList);
    for (const mem of project.members) memberList.append(h('div', { class: 'item' }, avatar(mem), h('span', { class: 'grow', text: `${mem.display_name} (${mem.username})` }), badge(mem.role, mem.role),
      project.owner && project.owner.username === mem.username ? badge('active', 'Owner') : null,
      manage ? h('button', { class: 'btn small danger', onclick: (e) => guarded(e.target, async () => { Object.assign(project, await api(`/projects/${key}/members/${mem.username}`, { method: 'DELETE' })); state.projectCache[key] = project; renderMembers(); }) }, 'Remove') : null));
  };
  const addSel = h('select', { 'aria-label': 'Add a member' }, optionList(userPairs(state.users.filter((u) => !project.members.some((m) => m.username === u.username)), 'Add a member\u2026')));
  renderMembers();
  put(root, h('div', { class: 'grid two' },
    h('div', { class: 'card stack' }, h('h2', { text: 'Project details' }), h('div', { class: 'form-grid' }, field('Name', inputs.name), field('Status', inputs.status), field('Start date', inputs.start_date), field('Due date', inputs.due_date), field('Owner', inputs.owner)),
      field('Description', inputs.description), manage ? h('div', {}, save) : h('p', { class: 'small muted', text: 'Only managers and admins can edit project details.' })),
    h('div', { class: 'card' }, h('h2', { text: 'Members' }), h('p', { class: 'small muted', text: 'Members can be assigned work and can edit tasks in this project.' }), memberList,
      manage ? h('div', { class: 'row', style: { marginTop: '10px' } }, addSel, h('button', { class: 'btn', onclick: (e) => guarded(e.target, async () => { if (!addSel.value) return; Object.assign(project, await api(`/projects/${key}/members`, { method: 'POST', body: { username: addSel.value } })); route(); }) }, 'Add')) : null)),
    manage ? importCard(key) : null,
    hasRole('admin') ? h('div', { class: 'card', style: { marginTop: '16px' } }, h('h2', { text: 'Danger zone' }), h('p', { class: 'small muted', text: 'Deleting a project permanently removes its tasks, comments, time entries and history.' }),
      h('button', { class: 'btn danger', onclick: () => deleteProjectDialog(project) }, 'Delete project\u2026')) : null);
}
function importCard(key) {
  const file = h('input', { type: 'file', accept: '.csv,text/csv', 'aria-label': 'CSV file' });
  const dry = h('input', { type: 'checkbox', checked: true });
  const addMem = h('input', { type: 'checkbox' });
  const out = h('div', { class: 'stack small', style: { marginTop: '10px' } });
  const run = h('button', { class: 'btn primary', onclick: () => guarded(run, async () => {
    if (!file.files[0]) { toast('Choose a CSV file first', 'error'); return; }
    const text = await file.files[0].text();
    const r = await api(`/projects/${key}/import`, { method: 'POST', body: text, contentType: 'text/csv', query: { dry_run: dry.checked ? 'true' : '', add_missing_members: addMem.checked ? 'true' : '' } });
    clear(out);
    out.append(h('div', {}, h('strong', { text: r.dry_run ? 'Dry run \u2014 nothing was saved. ' : 'Import finished. ' }), `${r.rows_read} rows read: ${r.created} ${r.dry_run ? 'would be created' : 'created'}, ${r.skipped_duplicates} duplicates skipped, ${r.errors.length} errors, ${r.warnings.length} warnings.`),
      r.errors.length ? h('div', {}, h('strong', { class: 'error-text', text: 'Errors' }), r.errors.slice(0, 20).map((e) => h('div', { text: `Row ${e.row}: ${e.message}` }))) : null,
      r.warnings.length ? h('div', {}, h('strong', { text: 'Warnings' }), r.warnings.slice(0, 20).map((w) => h('div', { class: 'muted', text: `Row ${w.row}: ${w.message}` }))) : null);
    if (!r.dry_run && r.created) { toast(`${plural(r.created, 'task')} imported`, 'ok'); }
  }) }, 'Run import');
  return h('div', { class: 'card', style: { marginTop: '16px' } }, h('h2', { text: 'Import tasks from CSV' }),
    h('p', { class: 'small muted', text: 'Columns recognised: title/summary, description, type, status, priority, assignee, reporter, start date, due date, estimate (hours), labels, key. Re-importing a file never duplicates tasks that have the same key.' }),
    h('div', { class: 'row wrap' }, file, h('label', { class: 'row small' }, dry, 'Dry run first'), h('label', { class: 'row small' }, addMem, 'Add missing assignees as members'), run), out);
}
function deleteProjectDialog(project) {
  const input = h('input', { type: 'text', placeholder: project.key, 'aria-label': 'Type the project key to confirm' });
  const go = h('button', { class: 'btn danger', disabled: true, onclick: () => guarded(go, async () => { await api(`/projects/${project.key}`, { method: 'DELETE', query: { confirm: project.key } }); m.close(); await refreshProjects(); location.hash = '#/dashboard'; toast('Project deleted', 'ok'); }) }, 'Delete forever');
  input.addEventListener('input', () => { go.disabled = input.value !== project.key; });
  const m = openModal({ title: `Delete ${project.name}?`, narrow: true, content: h('div', { class: 'stack' }, h('p', { text: `This cannot be undone. Type ${project.key} to confirm.` }), input), footer: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), go] });
}

/* ============================== create dialogs ============================== */
function openCreateTask(project, defaults = {}) {
  const f = {
    title: h('input', { type: 'text', maxlength: 200, required: true, placeholder: 'What needs doing?' }),
    type: h('select', {}, optionList(state.meta.task_types.map((t) => [t, TYPE_LABEL[t]]))),
    priority: h('select', { value: 'medium' }, optionList(state.meta.priorities.map((p) => [p, PRIORITY_LABEL[p]]))),
    assignee: h('select', {}, optionList(userPairs(project.members, 'Unassigned'))),
    due_date: h('input', { type: 'date' }), start_date: h('input', { type: 'date' }), estimate_hours: h('input', { type: 'number', min: 0, step: '0.25', placeholder: 'hours' }),
    labels: h('input', { type: 'text', placeholder: 'comma separated, e.g. frontend, bug' }),
  };
  const descEditor = mdEditor({ label: 'Description', rows: 5, maxLength: 20000, project: project.key, placeholder: 'Optional. Markdown works: **bold**, lists, `code`, task keys and @name' });
  f.description = descEditor.textarea;
  const create = h('button', { class: 'btn primary', onclick: () => guarded(create, async () => {
    const body = { title: f.title.value, type: f.type.value, priority: f.priority.value, description: f.description.value, ...defaults };
    if (f.assignee.value) body.assignee = f.assignee.value;
    for (const k of ['due_date', 'start_date']) if (f[k].value) body[k] = f[k].value;
    if (f.estimate_hours.value !== '') body.estimate_hours = Number(f.estimate_hours.value);
    const labels = f.labels.value.split(/[,\s]+/).filter(Boolean);
    if (labels.length) body.labels = labels;
    const t = await api(`/projects/${project.key}/tasks`, { method: 'POST', body });
    m.close(); toast(`${t.key} created`, 'ok'); route();
  }) }, 'Create task');
  const m = openModal({ title: `New task in ${project.key}`, content: h('div', { class: 'stack' }, field('Title', f.title),
    h('div', { class: 'form-grid' }, field('Type', f.type), field('Priority', f.priority), field('Assignee', f.assignee), field('Start date', f.start_date), field('Due date', f.due_date), field('Estimate (hours)', f.estimate_hours)),
    field('Labels', f.labels), h('div', { class: 'md-field' }, h('span', { text: 'Description' }), descEditor.node)), footer: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), create] });
}
function openCreateProject() {
  const f = {
    key: h('input', { type: 'text', maxlength: 10, placeholder: 'e.g. WEB', required: true, oninput: (e) => { e.target.value = e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, ''); } }),
    name: h('input', { type: 'text', maxlength: 100, required: true }),
    status: h('select', { value: 'active' }, optionList(state.meta.project_statuses.filter((s) => s !== 'archived').map((s) => [s, PROJECT_STATUS_LABEL[s]]))),
    start_date: h('input', { type: 'date' }), due_date: h('input', { type: 'date' }), description: h('textarea', {}),
  };
  const checks = state.users.filter((u) => u.username !== state.me.username).map((u) => [u, h('input', { type: 'checkbox' })]);
  const create = h('button', { class: 'btn primary', onclick: () => guarded(create, async () => {
    const body = { key: f.key.value, name: f.name.value, status: f.status.value, description: f.description.value, members: checks.filter(([, c]) => c.checked).map(([u]) => u.username) };
    for (const k of ['start_date', 'due_date']) if (f[k].value) body[k] = f[k].value;
    const p = await api('/projects', { method: 'POST', body });
    m.close(); await refreshProjects(); location.hash = '#/p/' + p.key; toast(`Project ${p.key} created`, 'ok');
  }) }, 'Create project');
  const m = openModal({ title: 'New project', content: h('div', { class: 'stack' }, h('div', { class: 'form-grid' }, field('Key', f.key, '2\u201310 letters or digits; prefixes task keys'), field('Name', f.name), field('Status', f.status), field('Start date', f.start_date), field('Due date', f.due_date)),
    field('Description', f.description), h('div', {}, h('div', { class: 'small muted', text: 'Members (you are added automatically)' }), h('div', { class: 'row wrap' }, checks.map(([u, c]) => h('label', { class: 'row small' }, c, u.display_name))))),
    footer: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), create] });
}

/* ============================== markdown ============================== */
// Task descriptions and comments are Markdown. The server parses it (POST /api/markdown/render) into a block tree with task
// references and @mentions already looked up; this file builds elements from the tree, so text can never become markup.
const mdCache = new Map(); // source text -> blocks; cleared whenever a task is reloaded so status chips never go stale
let mdQueue = [];
const MD_BATCH_CHARS = 150000;
async function mdFetch(texts) {
  const missing = [...new Set(texts)].filter((t) => t.trim() && !mdCache.has(t));
  for (let i = 0; i < missing.length;) {
    const chunk = [];
    let size = 0;
    while (i < missing.length && chunk.length < 50 && (size + missing[i].length <= MD_BATCH_CHARS || !chunk.length)) { size += missing[i].length; chunk.push(missing[i++]); }
    const res = await api('/markdown/render', { method: 'POST', body: { texts: chunk } });
    chunk.forEach((t, k) => mdCache.set(t, res.items[k].blocks));
  }
  return texts.map((t) => mdCache.get(t) || []);
}
const mdPlain = (nodes) => nodes.map((n) => (n.t === 'text' ? n.s : n.t === 'code' ? n.s : n.t === 'ref' ? n.key : n.t === 'mention' ? '@' + n.name : n.c ? mdPlain(n.c) : n.t === 'br' ? ' ' : '')).join('');
const mdBlockText = (blocks) => (blocks.length && blocks[0].c ? mdPlain(blocks[0].c) : '');

function mdInline(nodes, opts) {
  return nodes.map((n) => {
    switch (n.t) {
      case 'text': return n.s;
      case 'br': return h('br');
      case 'code': return h('code', { text: n.s });
      case 'b': return h('strong', {}, mdInline(n.c, opts));
      case 'i': return h('em', {}, mdInline(n.c, opts));
      case 's': return h('s', {}, mdInline(n.c, opts));
      case 'a': return h('a', { href: n.href, target: '_blank', rel: 'noopener noreferrer nofollow', class: 'md-link' }, mdInline(n.c, opts));
      case 'ref': return h('a', { class: 'md-ref', href: '#/t/' + n.key, title: `${n.key}: ${n.title} (${STATUS_LABEL[n.status] || n.status})`,
        onclick: (e) => { if (opts.openTask) { e.preventDefault(); opts.openTask(n.key); } } },
      h('span', { class: 'dot ' + n.status, 'aria-hidden': 'true' }), h('strong', { text: n.key }), ' ', h('span', { class: 'md-ref-title', text: n.title }));
      case 'mention': return h('span', { class: 'md-mention' + (state.me && n.username === state.me.username ? ' me' : ''), title: `${n.name} (@${n.username})`, text: '@' + n.name });
      default: return null;
    }
  });
}
function mdBlocks(blocks, opts) {
  return blocks.map((b) => {
    switch (b.t) {
      case 'p': return h('p', {}, mdInline(b.c, opts));
      case 'h': return h('h' + Math.min(6, b.level + 2), { class: 'md-h md-h' + b.level }, mdInline(b.c, opts));
      case 'quote': return h('blockquote', {}, mdBlocks(b.blocks, opts));
      case 'hr': return h('hr');
      case 'ul': case 'ol': return h(b.t, { start: b.t === 'ol' && b.start !== 1 ? b.start : null }, b.items.map((item) => h('li', { class: item.task === null ? null : 'md-task' },
        item.task === null ? null : h('input', { type: 'checkbox', checked: item.task, disabled: !opts.onToggle, 'aria-label': (item.task ? 'Done: ' : 'To do: ') + mdBlockText(item.blocks),
          onchange: (e) => opts.onToggle(item.line, e.target.checked, e.target) }),
        h('div', { class: 'md-li' }, mdBlocks(item.blocks, opts)))));
      case 'table': return h('div', { class: 'md-table' }, h('table', { class: 'table' },
        h('thead', {}, h('tr', {}, b.head.map((c, i) => h('th', { style: b.align[i] ? { textAlign: b.align[i] } : null }, mdInline(c, opts))))),
        h('tbody', {}, b.rows.map((r) => h('tr', {}, r.map((c, i) => h('td', { style: b.align[i] ? { textAlign: b.align[i] } : null }, mdInline(c, opts))))))));
      case 'code': return h('div', { class: 'md-code' }, h('div', { class: 'md-code-bar' }, h('span', { class: 'small muted', text: b.lang || 'code' }), h('span', { class: 'spacer' }),
        h('button', { type: 'button', class: 'btn ghost small', onclick: async () => { try { await navigator.clipboard.writeText(b.text); toast('Copied', 'ok'); } catch (e) { toast('Copy is not available here', 'error'); } } }, 'Copy')),
      h('pre', { tabindex: '0' }, h('code', { text: b.text })));
      default: return null;
    }
  });
}
// A rendered view of `text`. It shows the raw text at once and swaps in the rendered version when the (batched) answer arrives.
function mdView(text, opts = {}) {
  const box = h('div', { class: 'md' + (opts.compact ? ' compact' : '') });
  if (!text.trim()) return box;
  const cached = mdCache.get(text);
  if (cached) { put(box, mdBlocks(cached, opts)); return box; }
  box.classList.add('md-pending');
  box.textContent = text;
  mdQueue.push({ box, text, opts });
  if (mdQueue.length === 1) queueMicrotask(async () => {
    const batch = mdQueue;
    mdQueue = [];
    try {
      const trees = await mdFetch(batch.map((x) => x.text));
      batch.forEach((x, i) => { clear(x.box); x.box.classList.remove('md-pending'); put(x.box, mdBlocks(trees[i], x.opts)); });
    } catch (e) { /* the raw text stays: still readable */ }
  });
  return box;
}
// Tick or untick the task-list item that starts on source line `line`. Returns the new text, or null if that line is no longer a task item.
function mdToggleLine(source, line, checked) {
  const lines = source.replace(/\r\n?/g, '\n').split('\n');
  const re = /^((?:\s*>)*\s*(?:[-*+]|\d+[.)])\s+\[)[ xX](\])/;
  if (line >= lines.length || !re.test(lines[line])) return null;
  lines[line] = lines[line].replace(re, `$1${checked ? 'x' : ' '}$2`);
  return lines.join('\n');
}

// ---- the editor: Write / Preview, a toolbar, shortcuts, list continuation and @mention suggestions
// Cells copied from a spreadsheet (tab-separated rows of equal width) as a Markdown table, or null if the text is not that.
function mdTsvToTable(text) {
  const rows = text.replace(/\r\n?/g, '\n').replace(/\n+$/, '').split('\n').map((l) => l.split('\t'));
  if (rows.length < 2 || rows.length > 200 || rows[0].length < 2 || rows[0].length > 20 || !rows.every((r) => r.length === rows[0].length)) return null;
  const cell = (c) => c.trim().replace(/^"(.*)"$/, '$1').replace(/\|/g, '\\|').replace(/\s+/g, ' ') || ' ';
  const line = (r) => '| ' + r.map(cell).join(' | ') + ' |';
  return [line(rows[0]), '|' + rows[0].map(() => '---|').join(''), ...rows.slice(1).map(line)].join('\n') + '\n';
}
let mdTemplatesPromise = null;
const mdTemplates = () => (mdTemplatesPromise ||= api('/markdown/templates').then((r) => r.items).catch(() => { mdTemplatesPromise = null; return []; }));
const MD_GUIDE = [['/', 'Menu of headings, lists, a table, templates\u2026'], ['#login', 'Search tasks and link one'], ['paste a web address over selected text', 'Makes it a link'], ['paste cells from a spreadsheet', 'Becomes a table'], ['**bold**', 'Bold'], ['*italic*', 'Italic'], ['~~gone~~', 'Strike-through'], ['`code`', 'Inline code'], ['[text](https://\u2026)', 'Link'], ['- item', 'Bullet list'], ['1. item', 'Numbered list'],
  ['- [ ] todo', 'Checklist (tick it later without editing)'], ['> quote', 'Quote'], ['## Heading', 'Heading'], ['```  \u2026  ```', 'Code block'], ['WEB-12', 'Link to a task (shows its title and status)'], ['@username', 'Mention a person']];
let mdEditorSeq = 0;
function mdEditor({ value = '', label, placeholder = '', rows = 6, maxLength = 20000, onInput, onSubmit, submitHint, project = '' }) {
  const id = 'mde' + ++mdEditorSeq;
  const ta = h('textarea', { 'aria-label': label, placeholder, rows, maxlength: maxLength, value, spellcheck: 'true', role: 'combobox', 'aria-autocomplete': 'list', 'aria-expanded': 'false', 'aria-controls': id + '-list' });
  const suggest = h('div', { class: 'md-suggest hidden', role: 'listbox', id: id + '-list', 'aria-label': 'People to mention' });
  const preview = h('div', { class: 'md-preview hidden', 'aria-live': 'polite' });
  const counter = h('span', { class: 'small muted' });
  const guide = h('div', { class: 'md-guide hidden' }, h('table', { class: 'table' }, h('tbody', {}, MD_GUIDE.map(([syntax, what]) => h('tr', {}, h('td', {}, h('code', { text: syntax })), h('td', { class: 'small', text: what }))))));
  let mode = 'write';

  // -- editing helpers. execCommand keeps the browser's undo history; setRangeText is the fallback.
  function replaceRange(start, end, text, selStart, selEnd) {
    ta.focus();
    ta.setSelectionRange(start, end);
    let ok = false;
    try { ok = text === '' ? document.execCommand('delete') : document.execCommand('insertText', false, text); } catch (e) { ok = false; }
    if (!ok || ta.value.length > maxLength + 1) { ta.setRangeText(text, start, end, 'end'); ta.dispatchEvent(new Event('input', { bubbles: true })); }
    ta.setSelectionRange(selStart, selEnd);
  }
  function wrap(before, after, sample) {
    const v = ta.value;
    const s = ta.selectionStart;
    const e = ta.selectionEnd;
    const sel = v.slice(s, e);
    if (v.slice(s - before.length, s) === before && v.slice(e, e + after.length) === after && (before !== '*' || v[s - 2] !== '*')) { replaceRange(s - before.length, e + after.length, sel, s - before.length, s - before.length + sel.length); return; }
    if (sel.length >= before.length + after.length && sel.startsWith(before) && sel.endsWith(after)) { const inner = sel.slice(before.length, sel.length - after.length); replaceRange(s, e, inner, s, s + inner.length); return; }
    const text = sel || sample;
    replaceRange(s, e, before + text + after, s + before.length, s + before.length + text.length);
  }
  function link() {
    const s = ta.selectionStart;
    const e = ta.selectionEnd;
    const sel = ta.value.slice(s, e);
    if (/^https?:\/\/\S+$/.test(sel)) { replaceRange(s, e, `[link text](${sel})`, s + 1, s + 10); return; }
    const text = sel || 'link text';
    replaceRange(s, e, `[${text}](https://)`, s + text.length + 3, s + text.length + 11);
  }
  const STRIP = /^(\s*)(?:[-*+]\s+\[[ xX]\]\s+|[-*+]\s+|\d+[.)]\s+|>\s?|#{1,6}\s+)/;
  const HAS = { ul: /^\s*[-*+]\s+(?!\[[ xX]\])/, task: /^\s*[-*+]\s+\[[ xX]\]\s/, ol: /^\s*\d+[.)]\s/, quote: /^\s*>/, h: /^\s*#{1,6}\s/ };
  function prefixLines(kind) {
    const v = ta.value;
    const s = ta.selectionStart;
    let e = ta.selectionEnd;
    if (e > s && v[e - 1] === '\n') e -= 1;
    const from = v.lastIndexOf('\n', s - 1) + 1;
    let to = v.indexOf('\n', e);
    if (to < 0) to = v.length;
    const lines = v.slice(from, to).split('\n');
    const filled = lines.filter((l) => l.trim());
    const remove = filled.length > 0 && filled.every((l) => HAS[kind].test(l));
    let n = 0;
    const out = lines.map((l) => {
      if (!l.trim()) return l;
      const indent = l.match(/^\s*/)[0];
      const bare = l.replace(STRIP, '$1'); // the existing marker removed, the indent kept
      if (remove) return bare;
      n += 1;
      const marker = kind === 'ul' ? '- ' : kind === 'task' ? '- [ ] ' : kind === 'ol' ? n + '. ' : kind === 'quote' ? '> ' : '## ';
      return indent + marker + bare.slice(indent.length);
    });
    const text = out.join('\n');
    replaceRange(from, to, text, from, from + text.length);
  }
  function codeBlock() {
    const s = ta.selectionStart;
    const e = ta.selectionEnd;
    const sel = ta.value.slice(s, e);
    const lead = s > 0 && ta.value[s - 1] !== '\n' ? '\n' : '';
    const text = sel || 'code';
    replaceRange(s, e, `${lead}\`\`\`\n${text}\n\`\`\`\n`, s + lead.length + 4, s + lead.length + 4 + text.length);
  }
  const TOOLS = [
    ['B', 'Bold', 'Ctrl+B', () => wrap('**', '**', 'bold text'), 'md-b'], ['I', 'Italic', 'Ctrl+I', () => wrap('*', '*', 'italic text'), 'md-i'], ['S', 'Strike-through', null, () => wrap('~~', '~~', 'text'), 'md-s'],
    ['</>', 'Code', 'Ctrl+E', () => wrap('`', '`', 'code'), null], ['Link', 'Insert link', 'Ctrl+K', link, null], ['\u2022', 'Bullet list', null, () => prefixLines('ul'), null], ['1.', 'Numbered list', null, () => prefixLines('ol'), null],
    ['\u2611', 'Checklist', null, () => prefixLines('task'), null], ['\u275D', 'Quote', null, () => prefixLines('quote'), null], ['H', 'Heading', null, () => prefixLines('h'), null], ['{ }', 'Code block', null, codeBlock, null],
  ];
  const toolbar = h('div', { class: 'md-toolbar', role: 'toolbar', 'aria-label': 'Formatting' }, TOOLS.map(([glyph, name, key, run, cls]) => h('button', { type: 'button', class: 'md-tool ' + (cls || ''), 'aria-label': name, title: key ? `${name} (${key})` : name,
    onmousedown: (e) => e.preventDefault(), onclick: () => { run(); fire(); } }, glyph)));

  // -- the suggestion popup, one list for three triggers: "@" people, "#" tasks, "/" commands and templates
  const popup = { kind: null, items: [], index: 0, start: 0 };
  let dismissed = -1; // where Esc closed a list: it stays closed until that "@", "#" or "/" is gone, however late an answer from the server arrives
  let forceTask = false; // "Link a task" typed a bare # on purpose, so it is a search and not the start of a heading
  const tpl = { active: false }; // true while a template's blanks (\u2026) are being filled in
  const tplHint = h('span', { class: 'small md-tpl-hint hidden', text: 'Tab: next blank \u00b7 Esc: stop' });
  const closePopup = () => { popup.kind = null; popup.items = []; clear(suggest); suggest.classList.add('hidden'); ta.setAttribute('aria-expanded', 'false'); ta.removeAttribute('aria-activedescendant'); };
  function renderPopup() {
    clear(suggest);
    popup.items.forEach((it, i) => suggest.append(h('div', { role: 'option', id: `${id}-o${i}`, class: 'md-suggest-item' + (i === popup.index ? ' active' : ''), 'aria-selected': String(i === popup.index),
      onmousedown: (e) => { e.preventDefault(); pickPopup(i); } }, it.view())));
    suggest.classList.remove('hidden');
    // Open downward over the text when there is room, upward (over the toolbar) when the editor sits near the bottom of the screen.
    suggest.classList.toggle('up', window.innerHeight - ta.getBoundingClientRect().top < Math.min(300, popup.items.length * 46 + 16));
    ta.setAttribute('aria-expanded', 'true');
    ta.setAttribute('aria-activedescendant', `${id}-o${popup.index}`);
    const active = suggest.querySelector('.active');
    if (active && active.scrollIntoView) active.scrollIntoView({ block: 'nearest' });
  }
  function openPopup(kind, label, items, start) {
    if (!items.length || start === dismissed) { closePopup(); return; }
    const same = popup.kind === kind && popup.start === start;
    Object.assign(popup, { kind, items, start, index: same ? Math.min(popup.index, items.length - 1) : 0 });
    suggest.setAttribute('aria-label', label);
    renderPopup();
  }
  function pickPopup(i) {
    const it = popup.items[i];
    if (!it) return;
    const caret = ta.selectionStart;
    const start = popup.start;
    dismissed = -1;
    closePopup();
    it.run(start, caret);
    fire();
  }
  const words = (u) => u.display_name.toLowerCase().split(/\s+/);
  function peopleItems(q) {
    return state.users.filter((u) => u.active !== false && (!q || u.username.toLowerCase().startsWith(q) || words(u).some((w) => w.startsWith(q)))).slice(0, 6).map((u) => ({
      view: () => [avatar(u), h('strong', { text: u.display_name }), h('span', { class: 'small muted', text: '@' + u.username })],
      run: (start, caret) => { const t = `@${u.username} `; replaceRange(start, caret, t, start + t.length, start + t.length); },
    }));
  }
  // "#" + words searches tasks; a bare "#" (not at the start of a line, where it begins a heading) lists the project's latest.
  const taskCache = new Map();
  let taskTimer;
  function taskItems(q) {
    const key = q.trim();
    const found = taskCache.get(key);
    if (!found) {
      if (!key && !project) return [];
      clearTimeout(taskTimer);
      taskTimer = setTimeout(async () => {
        try {
          const data = await api('/tasks', { query: { q: key, project: key ? '' : project, limit: 6, sort: '-updated_at' } });
          taskCache.set(key, data.items);
          if (document.activeElement === ta) updatePopup();
        } catch (e) { /* the list simply does not appear */ }
      }, 150);
      return [];
    }
    return found.map((t) => ({
      view: () => [statusBadge(t.status), h('strong', { text: t.key }), h('span', { class: 'ellipsis md-suggest-title', text: t.title })],
      run: (start, caret) => { const text = t.key + ' '; replaceRange(start, caret, text, start + text.length, start + text.length); },
    }));
  }
  // "/" commands. Line commands set the prefix of the line the "/" was typed on (so "buy milk /check" becomes "- [ ] buy milk");
  // block commands insert a block of their own.
  function slashLine(start, caret, prefix) {
    const v = ta.value;
    const lineStart = v.lastIndexOf('\n', start - 1) + 1;
    let lineEnd = v.indexOf('\n', caret);
    if (lineEnd < 0) lineEnd = v.length;
    const text = (v.slice(lineStart, start).trim() + ' ' + v.slice(caret, lineEnd).trim()).trim().replace(STRIP, '$1');
    replaceRange(lineStart, lineEnd, prefix + text, lineStart + prefix.length + text.length, lineStart + prefix.length + text.length);
  }
  function slashBlock(start, caret, text, from, to) {
    const v = ta.value;
    const lineStart = v.lastIndexOf('\n', start - 1) + 1;
    const typed = v.slice(lineStart, start).trim() !== '';
    const at = typed ? start : lineStart;
    const lead = typed ? '\n' : '';
    replaceRange(at, caret, lead + text, at + lead.length + from, at + lead.length + to);
  }
  const lineCmd = (prefix) => (start, caret) => slashLine(start, caret, prefix);
  const blockCmd = (text, from, to) => (start, caret) => slashBlock(start, caret, text, from, to);
  const insertCmd = (text) => (start, caret) => replaceRange(start, caret, text, start + text.length, start + text.length);
  const COMMANDS = [
    { title: 'Heading 1', hint: 'Large section title', glyph: 'H1', words: 'heading title h1', run: lineCmd('# ') },
    { title: 'Heading 2', hint: 'Medium section title', glyph: 'H2', words: 'heading title h2', run: lineCmd('## ') },
    { title: 'Heading 3', hint: 'Small section title', glyph: 'H3', words: 'heading title h3', run: lineCmd('### ') },
    { title: 'Bulleted list', hint: 'A simple list', glyph: '\u2022', words: 'bullet list ul', run: lineCmd('- ') },
    { title: 'Numbered list', hint: 'Steps in order', glyph: '1.', words: 'number ordered list ol', run: lineCmd('1. ') },
    { title: 'Checklist', hint: 'Boxes you can tick', glyph: '\u2611', words: 'checklist todo task checkbox', run: lineCmd('- [ ] ') },
    { title: 'Quote', hint: 'Set text apart', glyph: '\u275d', words: 'quote blockquote', run: lineCmd('> ') },
    { title: 'Code block', hint: 'Monospaced, kept as typed', glyph: '{ }', words: 'code snippet fence', run: blockCmd('```\n\n```\n', 4, 4) },
    { title: 'Table', hint: 'Three columns to start', glyph: '\u25a6', words: 'table grid columns', run: blockCmd('| Column 1 | Column 2 | Column 3 |\n|---|---|---|\n| \u2026 | \u2026 | \u2026 |\n', 2, 10) },
    { title: 'Divider', hint: 'A horizontal rule', glyph: '\u2015', words: 'divider rule line hr separator', run: blockCmd('---\n', 4, 4) },
    { title: "Today's date", hint: () => state.today, glyph: '\u25f7', words: 'date today day', run: (start, caret) => insertCmd(state.today + ' ')(start, caret) },
    { title: 'Mention a person', hint: 'Pick from the team', glyph: '@', words: 'mention person people user at', run: insertCmd('@') },
    { title: 'Link a task', hint: 'Search tasks by title or key', glyph: '#', words: 'task link ticket issue reference', run: (start, caret) => { insertCmd('#')(start, caret); forceTask = true; } },
  ];
  let templates = null;
  // Fetched once the editor is focused, so they are there before "/" is typed. If the answer is late, the menu appears (or fills in) when it arrives, unless the user dismissed it.
  function loadTemplates() {
    if (templates !== null) return;
    templates = [];
    mdTemplates().then((list) => { templates = list; if (document.activeElement === ta) updatePopup(); });
  }
  ta.addEventListener('focus', loadTemplates);
  const slashCommands = () => {
    const all = COMMANDS.slice();
    for (const t of templates || []) {
      all.push({ title: 'Template: ' + t.title, hint: t.description, glyph: '\u2630', words: 'template ' + t.title.toLowerCase(), run: (start, caret) => {
        const text = t.body.endsWith('\n') ? t.body : t.body + '\n';
        const i = text.indexOf('\u2026');
        slashBlock(start, caret, text, i < 0 ? text.length : i, i < 0 ? text.length : i + 1);
        tpl.active = i >= 0;
        tplHint.classList.toggle('hidden', !tpl.active);
      } });
    }
    return all;
  };
  function commandItems(q) {
    const query = q.trim().toLowerCase();
    const hit = (c) => !query || c.title.toLowerCase().split(/[\s:]+/).some((w) => w.startsWith(query)) || c.words.split(/\s+/).some((w) => w.startsWith(query)) || c.title.toLowerCase().startsWith(query);
    return slashCommands().filter(hit).map((c) => ({
      view: () => [h('span', { class: 'md-glyph', 'aria-hidden': 'true', text: c.glyph }), h('span', { class: 'md-cmd' }, h('strong', { text: c.title }), h('span', { class: 'small muted', text: typeof c.hint === 'function' ? c.hint() : c.hint }))],
      run: c.run,
    }));
  }
  function updatePopup() {
    if (mode !== 'write' || ta.selectionStart !== ta.selectionEnd) { closePopup(); return; }
    const caret = ta.selectionStart;
    const upto = ta.value.slice(0, caret);
    const line = upto.slice(upto.lastIndexOf('\n') + 1);
    if (forceTask && !/#[^\n#]{0,39}$/.test(line)) forceTask = false;
    let m = /(^|[\s(])@([A-Za-z0-9._-]{0,32})$/.exec(line);
    if (m) { openPopup('person', 'People to mention', peopleItems(m[2].toLowerCase()), caret - m[2].length - 1); return; }
    m = /(^|[\s(])#(\S[^\n#]{0,39}|)$/.exec(line);
    if (m) {
      if (m[2] === '' && line === '#' && !forceTask) { closePopup(); return; } // the start of a heading, not a task search
      const items = taskItems(m[2]);
      if (items.length) openPopup('task', 'Tasks', items, caret - m[2].length - 1); else closePopup();
      return;
    }
    m = /(^|\s)\/([A-Za-z0-9 ]{0,20})$/.exec(line);
    if (m) {
      loadTemplates();
      openPopup('command', 'Commands', commandItems(m[2]), caret - m[2].length - 1);
      return;
    }
    dismissed = -1;
    closePopup();
  }
  const endTemplate = () => { tpl.active = false; tplHint.classList.add('hidden'); };
  function fire() { updateCounter(); updatePopup(); if (tpl.active && !ta.value.includes('\u2026')) endTemplate(); if (onInput) onInput(ta.value); }
  function updateCounter() { counter.textContent = ta.value.length > maxLength * 0.8 ? `${ta.value.length.toLocaleString()} / ${maxLength.toLocaleString()}` : ''; }

  // Smart paste: a web address pasted over selected text makes it a link; cells copied from a spreadsheet become a table.
  ta.addEventListener('paste', (e) => {
    const text = e.clipboardData ? e.clipboardData.getData('text/plain') : '';
    if (!text || mode !== 'write') return;
    const s = ta.selectionStart;
    const en = ta.selectionEnd;
    const sel = ta.value.slice(s, en);
    const url = text.trim();
    if (sel && !sel.includes('\n') && /^https?:\/\/[^\s<>"']+$/.test(url)) {
      e.preventDefault();
      const link = `[${sel}](${url})`;
      replaceRange(s, en, link, s + link.length, s + link.length);
      fire();
      return;
    }
    const table = mdTsvToTable(text);
    if (table) {
      e.preventDefault();
      const lead = s > 0 && ta.value[s - 1] !== '\n' ? '\n' : '';
      replaceRange(s, en, lead + table, s + lead.length + table.length, s + lead.length + table.length);
      toast('Pasted as a table. Ctrl+Z undoes it.', 'ok');
      fire();
    }
  });

  ta.addEventListener('input', fire);
  ta.addEventListener('click', updatePopup);
  ta.addEventListener('blur', () => setTimeout(() => { if (document.activeElement !== ta) closePopup(); }, 120)); // (a click on an item must not close it first; refocusing must keep it)
  ta.addEventListener('keydown', (e) => {
    const mod = e.ctrlKey || e.metaKey;
    if (popup.items.length && !suggest.classList.contains('hidden')) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); popup.index = (popup.index + (e.key === 'ArrowDown' ? 1 : popup.items.length - 1)) % popup.items.length; renderPopup(); return; }
      if (e.key === 'Enter' || e.key === 'Tab') { e.preventDefault(); pickPopup(popup.index); return; }
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); dismissed = popup.start; closePopup(); return; }
    }
    if (tpl.active && !mod && !e.altKey) {
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); endTemplate(); return; } // stop filling in; the next Esc closes the dialog as usual
      if (e.key === 'Tab') { // jump between the blanks of a template
        const v = ta.value;
        let i = e.shiftKey ? v.lastIndexOf('\u2026', ta.selectionStart - 1) : v.indexOf('\u2026', ta.selectionEnd);
        if (i < 0) i = e.shiftKey ? v.lastIndexOf('\u2026') : v.indexOf('\u2026');
        if (i < 0) { endTemplate(); return; }
        e.preventDefault();
        ta.setSelectionRange(i, i + 1);
        return;
      }
    }
    if (mod && e.key === 'Enter' && onSubmit) { e.preventDefault(); onSubmit(); return; }
    if (mod && !e.shiftKey && !e.altKey) {
      const k = e.key.toLowerCase();
      const hit = { b: 0, i: 1, e: 3, k: 4 }[k];
      if (hit !== undefined) { e.preventDefault(); TOOLS[hit][3](); fire(); return; }
    }
    if (e.key === 'Enter' && !e.shiftKey && !mod && !e.altKey && ta.selectionStart === ta.selectionEnd) continueList(e);
  });
  // Enter at the end of a list item starts the next item; Enter on an empty item ends the list.
  function continueList(e) {
    const v = ta.value;
    const s = ta.selectionStart;
    const from = v.lastIndexOf('\n', s - 1) + 1;
    let to = v.indexOf('\n', s);
    if (to < 0) to = v.length;
    if (v.slice(s, to).trim()) return;
    const m = /^(\s*)([-*+]|\d+[.)])(\s+)(\[[ xX]\]\s+)?(.*)$/.exec(v.slice(from, s));
    if (!m) return;
    e.preventDefault();
    if (!m[5].trim()) { replaceRange(from, s, '', from, from); fire(); return; }
    const marker = /\d/.test(m[2]) ? `${parseInt(m[2], 10) + 1}${m[2].slice(-1)}` : m[2];
    const text = `\n${m[1]}${marker}${m[3]}${m[4] ? '[ ] ' : ''}`;
    replaceRange(s, s, text, s + text.length, s + text.length);
    fire();
  }

  // -- Write / Preview
  const writeTab = h('button', { type: 'button', class: 'md-tab', 'aria-pressed': 'true', onclick: () => show('write') }, 'Write');
  const previewTab = h('button', { type: 'button', class: 'md-tab', 'aria-pressed': 'false', onclick: () => show('preview') }, 'Preview');
  const helpBtn = h('button', { type: 'button', class: 'btn ghost small', 'aria-expanded': 'false', onclick: () => { const open = guide.classList.toggle('hidden'); helpBtn.setAttribute('aria-expanded', String(!open)); } }, 'Markdown help');
  let previewSeq = 0;
  async function show(next) {
    mode = next;
    writeTab.setAttribute('aria-pressed', String(next === 'write'));
    previewTab.setAttribute('aria-pressed', String(next === 'preview'));
    wrapper.classList.toggle('previewing', next === 'preview');
    toolbar.classList.toggle('disabled', next === 'preview');
    for (const b of toolbar.children) b.disabled = next === 'preview';
    preview.classList.toggle('hidden', next !== 'preview');
    ta.classList.toggle('hidden', next === 'preview');
    closePopup();
    if (next === 'write') { ta.focus(); return; }
    const mine = ++previewSeq;
    const text = ta.value;
    clear(preview);
    if (!text.trim()) { preview.append(h('p', { class: 'muted small', text: 'Nothing to preview yet.' })); return; }
    preview.append(h('p', { class: 'muted small', text: 'Rendering\u2026' }));
    try {
      const [blocks] = await mdFetch([text]);
      if (mine !== previewSeq) return;
      clear(preview);
      put(preview, h('div', { class: 'md' }, mdBlocks(blocks, {})));
    } catch (err) { if (mine === previewSeq) { clear(preview); preview.append(h('p', { class: 'error-text', text: err.message })); } }
  }
  const wrapper = h('div', { class: 'md-editor' },
    h('div', { class: 'md-editor-head' }, h('div', { class: 'md-tabs', role: 'group', 'aria-label': 'Editor mode' }, writeTab, previewTab), toolbar, h('span', { class: 'spacer' }), helpBtn),
    guide, h('div', { class: 'md-editor-body' }, ta, preview, suggest),
    h('div', { class: 'row small' }, h('span', { class: 'muted', text: (submitHint ? submitHint + ' \u00b7 ' : '') + '/ commands \u00b7 # tasks \u00b7 @ people' }), tplHint, h('span', { class: 'spacer' }), counter));
  updateCounter();
  return { node: wrapper, textarea: ta, value: () => ta.value, focus: () => ta.focus() };
}

/* ============================== task dialog ============================== */
async function openTaskFromAnywhere(key) { location.hash = '#/t/' + key; }

async function openTask(key) {
  let task;
  try { task = await api('/tasks/' + key); } catch (e) { toast(e.message, 'error'); return; }
  const project = await getProject(task.project);
  const milestones = (await api(`/projects/${task.project}/milestones`)).items;
  const editable = canWrite(project);
  let dirty = false, comments = [], time = [], acts = [];
  // Typed-but-unsent text survives the re-render that follows every saved field change.
  const drafts = { description: null, editingDesc: false, focusDesc: false, comment: '', subtask: '', depKey: '', depDir: 'blocked_by', hours: '', day: state.today, note: '' };
  const track = (name) => (e) => { drafts[name] = e.target.value; };
  const body = h('div');
  const handle = openModal({ title: null, content: body, onClose: () => { if (dirty) route(); } });
  handle.el.setAttribute('aria-label', `${task.key} ${task.title}`);

  let loadSeq = 0;
  async function loadAll() {
    const mine = ++loadSeq;
    const fresh = await Promise.all([api('/tasks/' + key), api(`/tasks/${key}/comments`).then((r) => r.items), api(`/tasks/${key}/time`).then((r) => r.items), api(`/tasks/${key}/activity`, { query: { limit: 15 } }).then((r) => r.items)]);
    if (mine !== loadSeq) return; // a newer load is in flight: an older response must never overwrite newer state
    [task, comments, time, acts] = fresh;
    mdCache.clear(); // task chips show live status, so rendered text is fetched again after every reload
    render();
  }
  async function patch(change) {
    try { task = await api('/tasks/' + key, { method: 'PATCH', body: change }); dirty = true; await loadAll(); } catch (e) { toast(e.message, 'error'); render(); }
  }
  const act = (fn) => async (e) => { const btn = e && e.currentTarget; if (btn) btn.disabled = true; try { await fn(); } catch (err) { toast(err.message, 'error'); } finally { if (btn) btn.disabled = false; } };
  const reload = async () => { dirty = true; await loadAll(); };

  function render() {
    clear(body);
    const title = h('input', { class: 'title-input', type: 'text', value: task.title, maxlength: 200, disabled: !editable, 'aria-label': 'Title', onchange: (e) => patch({ title: e.target.value }) });
    const statusOpts = [task.status, ...task.allowed_transitions];
    const sel = (label, value, pairs, name, nullable) => field(label, h('select', { value: value ?? '', disabled: !editable, onchange: (e) => patch({ [name]: e.target.value === '' && nullable ? null : e.target.value }) }, optionList(pairs)));
    const date = (label, name) => field(label, h('input', { type: 'date', value: task[name] || '', disabled: !editable, onchange: (e) => patch({ [name]: e.target.value || null }) }));
    const side = h('div', { class: 'sidebox' },
      sel('Status', task.status, statusOpts.map((s) => [s, STATUS_LABEL[s]]), 'status'),
      sel('Priority', task.priority, state.meta.priorities.map((p) => [p, PRIORITY_LABEL[p]]), 'priority'),
      sel('Type', task.type, state.meta.task_types.map((t) => [t, TYPE_LABEL[t]]), 'type'),
      sel('Assignee', task.assignee ? task.assignee.username : '', userPairs(project.members, 'Unassigned'), 'assignee', true),
      sel('Milestone', task.milestone ? String(task.milestone.id) : '', [['', 'None'], ...milestones.map((m) => [String(m.id), m.name])], 'milestone', true),
      date('Start date', 'start_date'), date('Due date', 'due_date'),
      field('Estimate (hours)', h('input', { type: 'number', min: 0, step: '0.25', value: task.estimate_hours ?? '', disabled: !editable, onchange: (e) => patch({ estimate_hours: e.target.value === '' ? null : Number(e.target.value) }) })),
      field('Labels', h('input', { type: 'text', value: task.labels.join(', '), disabled: !editable, placeholder: 'comma separated', onchange: (e) => patch({ labels: e.target.value.split(/[,\s]+/).filter(Boolean) }) })),
      h('div', { class: 'small muted' }, h('div', { text: `Reporter: ${task.reporter ? task.reporter.display_name : '\u2014'}` }), h('div', { text: `Created ${fmtAgo(task.created_at)}` }), h('div', { text: `Updated ${fmtAgo(task.updated_at)}` }), task.completed_at ? h('div', { text: `Closed ${fmtAgo(task.completed_at)}` }) : null,
        task.external_ref ? h('div', { text: `Imported from ${task.external_ref}` }) : null, task.parent ? h('div', {}, 'Subtask of ', h('a', { href: '#', onclick: (e) => { e.preventDefault(); switchTo(task.parent); } }, task.parent)) : null),
      hasRole('manager') && project.status !== 'archived' ? h('button', { class: 'btn danger small', onclick: act(deleteTask) }, 'Delete task') : null);

    put(body,
      h('div', { class: 'row', style: { marginBottom: '6px' } }, h('strong', { class: 'muted', text: task.key }), badge(task.status, STATUS_LABEL[task.status]), task.is_overdue ? badge('overdue', 'Overdue') : null,
        task.blocked_by_open ? badge('blocked', `Waiting on ${task.blocked_by_open}`) : null, h('span', { class: 'spacer' }), h('button', { class: 'btn ghost', 'aria-label': 'Close', onclick: () => handle.close() }, '\u2715')),
      project.status === 'archived' ? h('p', { class: 'small muted', text: 'This project is archived, so its tasks are read-only.' }) : !editable ? h('p', { class: 'small muted', text: 'You have read-only access to this task.' }) : null,
      h('div', { class: 'task-layout' }, h('div', {}, title, h('div', { style: { marginTop: '8px' } }, descriptionBlock()),
        subtasksSection(), dependenciesSection(), timeSection(), commentsSection(), activitySection()), side));
  }

  async function switchTo(otherKey) { handle.close(); openTask(otherKey); }
  // The description is shown rendered. Editors get an Edit button (Markdown editor with preview) and can tick checklist items in place.
  function descriptionBlock() {
    // The whole text is saved, so it must be the text that is on screen: if anyone changed it since, show theirs instead of overwriting it.
    const toggle = async (line, checked, box) => {
      box.disabled = true;
      let next = null;
      try { const latest = await api('/tasks/' + key); next = latest.description === task.description ? mdToggleLine(task.description, line, checked) : null; } catch (e) { toast(e.message, 'error'); await loadAll(); return; }
      if (next === null) { toast('The description changed meanwhile. Showing the latest version.', 'error'); await loadAll(); return; }
      await patch({ description: next });
    };
    if (drafts.editingDesc) {
      const ed = mdEditor({ value: drafts.description ?? task.description, label: 'Description', rows: 8, maxLength: 20000, submitHint: 'Ctrl+Enter to save', project: task.project,
        placeholder: 'Add a description\u2026 Markdown works: **bold**, lists, `code`, task keys like ' + task.project + '-1 and @name',
        onInput: (v) => { drafts.description = v; }, onSubmit: () => save.click() });
      const save = h('button', { class: 'btn small primary', onclick: act(async () => {
        await api('/tasks/' + key, { method: 'PATCH', body: { description: ed.value() } });
        drafts.editingDesc = false; drafts.description = null; dirty = true; await loadAll();
      }) }, 'Save description');
      const cancel = h('button', { class: 'btn small', onclick: () => { drafts.editingDesc = false; drafts.description = null; render(); } }, 'Cancel');
      if (drafts.focusDesc) { drafts.focusDesc = false; queueMicrotask(() => ed.focus()); }
      return h('div', { class: 'stack' }, ed.node, h('div', { class: 'row' }, save, cancel));
    }
    const has = task.description.trim() !== '';
    return h('div', { class: 'stack' }, has ? mdView(task.description, { openTask: switchTo, onToggle: editable ? toggle : null }) : (editable ? null : h('p', { class: 'muted small', text: 'No description' })),
      editable ? h('div', {}, h('button', { class: 'btn small', onclick: () => { drafts.editingDesc = true; drafts.focusDesc = true; render(); } }, has ? 'Edit description' : 'Add a description\u2026')) : null);
  }
  async function deleteTask() {
    if (!(await confirmBox(`Delete ${task.key} permanently? Its comments, time and history go with it.`, 'Delete task', true))) return;
    try { await api('/tasks/' + key, { method: 'DELETE' }); }
    catch (e) {
      if (e.code === 'has_subtasks' && (await confirmBox(`${e.message} Delete the subtasks too?`, 'Delete all', true))) await api('/tasks/' + key, { method: 'DELETE', query: { cascade: 'true' } });
      else throw e;
    }
    dirty = true; handle.close(); toast(`${task.key} deleted`, 'ok');
  }

  function subtasksSection() {
    const input = h('input', { type: 'text', placeholder: 'Add a subtask\u2026', maxlength: 200, 'aria-label': 'New subtask title', value: drafts.subtask, oninput: track('subtask') });
    const add = h('button', { class: 'btn small', onclick: act(async () => { if (!input.value.trim()) return; await api(`/projects/${task.project}/tasks`, { method: 'POST', body: { title: input.value.trim(), parent: key } }); drafts.subtask = ''; await reload(); }) }, 'Add');
    return h('div', { class: 'section' }, h('h3', { text: `Subtasks ${task.subtasks.total ? `(${task.subtasks.done}/${task.subtasks.total} done)` : ''}` }),
      task.subtask_list.map((s) => h('div', { class: 'item' }, statusBadge(s.status), h('a', { href: '#', class: 'grow', onclick: (e) => { e.preventDefault(); switchTo(s.key); } }, h('strong', { text: s.key }), ' ', s.title), h('span', { class: 'small muted', text: s.assignee || '' }))),
      editable ? h('div', { class: 'row', style: { marginTop: '6px' } }, input, add) : null);
  }
  function dependenciesSection() {
    const input = h('input', { type: 'text', placeholder: 'Task key, e.g. ' + task.project + '-1', 'aria-label': 'Related task key', value: drafts.depKey, oninput: track('depKey') });
    const dir = h('select', { 'aria-label': 'Relationship', value: drafts.depDir, onchange: track('depDir') }, optionList([['blocked_by', 'is blocked by'], ['blocks', 'blocks']]));
    const add = h('button', { class: 'btn small', onclick: act(async () => { if (!input.value.trim()) return; await api(`/tasks/${key}/dependencies`, { method: 'POST', body: { [dir.value]: input.value.trim().toUpperCase() } }); drafts.depKey = ''; await reload(); }) }, 'Link');
    const rows = (list, label) => list.map((d) => h('div', { class: 'item' }, h('span', { class: 'small muted nowrap', text: label }), statusBadge(d.status), h('a', { href: '#', class: 'grow', onclick: (e) => { e.preventDefault(); switchTo(d.key); } }, h('strong', { text: d.key }), ' ', d.title),
      editable ? h('button', { class: 'btn ghost small', 'aria-label': `Remove link to ${d.key}`, onclick: act(async () => { await api(`/tasks/${key}/dependencies/${d.key}`, { method: 'DELETE' }); await reload(); }) }, '\u2715') : null));
    return h('div', { class: 'section' }, h('h3', { text: 'Dependencies' }), rows(task.blocked_by, 'blocked by'), rows(task.blocks, 'blocks'),
      !task.blocked_by.length && !task.blocks.length ? h('div', { class: 'small muted', text: 'No dependencies.' }) : null,
      editable ? h('div', { class: 'row', style: { marginTop: '6px' } }, dir, input, add) : null);
  }
  function timeSection() {
    const hours = h('input', { type: 'number', min: 0.25, max: 24, step: '0.25', placeholder: 'hours', 'aria-label': 'Hours', style: { width: '100px' }, value: drafts.hours, oninput: track('hours') });
    const day = h('input', { type: 'date', value: drafts.day, 'aria-label': 'Date worked', style: { width: '150px' }, oninput: track('day') });
    const note = h('input', { type: 'text', placeholder: 'What did you do? (optional)', maxlength: 500, 'aria-label': 'Note', value: drafts.note, oninput: track('note') });
    const log = h('button', { class: 'btn small', onclick: act(async () => { await api(`/tasks/${key}/time`, { method: 'POST', body: { hours: Number(hours.value), work_date: day.value, note: note.value } }); drafts.hours = ''; drafts.note = ''; await reload(); }) }, 'Log time');
    const pct = task.estimate_hours ? (100 * task.logged_hours) / task.estimate_hours : 0;
    return h('div', { class: 'section' }, h('h3', { text: 'Time' }),
      h('div', { class: 'row' }, task.estimate_hours ? progressBar(pct, pct > 100 ? 'bad' : 'ok') : null, h('span', { class: 'small nowrap', text: `${fmtHours(task.logged_hours)} logged${task.estimate_hours ? ` of ${fmtHours(task.estimate_hours)} estimated` : ''}` })),
      time.map((e) => h('div', { class: 'item' }, avatar(e.user), h('span', { class: 'grow' }, h('strong', { text: fmtHours(e.hours) }), ` on ${fmtDate(e.work_date)} \u2014 ${e.user.display_name}`, e.note ? h('span', { class: 'muted', text: ` \u00b7 ${e.note}` }) : null),
        (e.user.username === state.me.username || hasRole('manager')) && editable ? h('button', { class: 'btn ghost small', 'aria-label': 'Delete time entry', onclick: act(async () => { await api('/time/' + e.id, { method: 'DELETE' }); await reload(); }) }, '\u2715') : null)),
      editable ? h('div', { class: 'row wrap', style: { marginTop: '6px' } }, hours, day, note, log) : null);
  }
  function commentsSection() {
    const composer = mdEditor({ value: drafts.comment, label: 'New comment', rows: 3, maxLength: 10000, submitHint: 'Ctrl+Enter to post', project: task.project, onInput: (v) => { drafts.comment = v; }, onSubmit: () => post.click(),
      placeholder: 'Write a comment\u2026 Markdown works; use @username to mention someone, or a task key like ' + task.project + '-1' });
    const post = h('button', { class: 'btn small primary', onclick: act(async () => { const text = composer.value(); if (!text.trim()) return; await api(`/tasks/${key}/comments`, { method: 'POST', body: { body: text } }); drafts.comment = ''; await reload(); }) }, 'Comment');
    return h('div', { class: 'section' }, h('h3', { text: `Comments (${comments.length})` }),
      comments.map((c) => h('div', { class: 'comment' }, h('div', { class: 'row' }, avatar(c.author), h('strong', { text: c.author.display_name }), h('span', { class: 'small muted', text: fmtAgo(c.created_at) + (c.edited_at ? ' (edited)' : '') }), h('span', { class: 'spacer' }),
        c.author.username === state.me.username && editable ? h('button', { class: 'btn ghost small', onclick: () => editComment(c) }, 'Edit') : null,
        (c.author.username === state.me.username || hasRole('manager')) && editable ? h('button', { class: 'btn ghost small', onclick: act(async () => { if (await confirmBox('Delete this comment?', 'Delete', true)) { await api('/comments/' + c.id, { method: 'DELETE' }); await reload(); } }) }, 'Delete') : null),
        h('div', { class: 'body' }, mdView(c.body, { openTask: switchTo, onToggle: c.author.username === state.me.username && editable ? async (line, checked, box) => {
          box.disabled = true;
          try {
            const latest = (await api(`/tasks/${key}/comments`)).items.find((x) => x.id === c.id);
            const next = latest && latest.body === c.body ? mdToggleLine(c.body, line, checked) : null;
            if (next === null) toast('The comment changed meanwhile. Showing the latest version.', 'error');
            else await api('/comments/' + c.id, { method: 'PATCH', body: { body: next } });
          } catch (err) { toast(err.message, 'error'); }
          await reload();
        } : null })))),
      editable ? h('div', { class: 'stack', style: { marginTop: '8px' } }, composer.node, h('div', {}, post)) : null);
  }
  function editComment(c) {
    const ed = mdEditor({ value: c.body, label: 'Edit comment', rows: 8, maxLength: 10000, onSubmit: () => save.click(), submitHint: 'Ctrl+Enter to save', project: task.project });
    const save = h('button', { class: 'btn primary', onclick: () => guarded(save, async () => { await api('/comments/' + c.id, { method: 'PATCH', body: { body: ed.value() } }); m.close(); await reload(); }) }, 'Save');
    const m = openModal({ title: 'Edit comment', content: ed.node, footer: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), save] });
  }
  function activitySection() {
    return h('div', { class: 'section' }, h('h3', { text: 'History' }), acts.length ? acts.map(activityItem) : h('div', { class: 'small muted', text: 'No history yet.' }));
  }

  await loadAll();
}

/* ============================== users (admin) ============================== */
async function usersView(view, alive) {
  const data = await api('/users', { query: { include_inactive: 'true' } });
  if (!alive()) return;
  clear(view);
  const roleSel = (u) => h('select', { value: u.role, 'aria-label': `Role of ${u.username}`, onchange: (e) => updateUser(u, { role: e.target.value }) }, optionList(ROLES.map((r) => [r, r])));
  async function updateUser(u, change) { try { await api('/users/' + u.id, { method: 'PATCH', body: change }); toast('User updated', 'ok'); } catch (e) { toast(e.message, 'error'); } route(); }
  view.append(h('div', { class: 'page-head' }, h('div', { class: 'titles' }, h('h1', { text: 'Users & access' }), h('p', { class: 'muted', text: 'Viewers read, members edit tasks in their projects, managers run projects, admins manage people. Tokens are shown once.' })),
    h('button', { class: 'btn primary', onclick: openCreateUser }, '+ New user')),
    h('div', { class: 'card flush' }, h('table', { class: 'table' }, h('thead', {}, h('tr', {}, ['User', 'Role', 'Capacity / week', 'Status', ''].map((x) => h('th', { text: x })))),
      h('tbody', {}, data.items.map((u) => h('tr', {}, h('td', {}, h('div', { class: 'row' }, avatar(u), h('div', {}, h('strong', { text: u.display_name }), h('div', { class: 'small muted', text: `${u.username}${u.email ? ' \u00b7 ' + u.email : ''}` })))),
        h('td', {}, roleSel(u)), h('td', { text: fmtHours(u.weekly_capacity_hours) }), h('td', {}, badge(u.active ? 'active' : 'archived', u.active ? 'Active' : 'Deactivated')),
        h('td', { class: 'right nowrap' }, h('button', { class: 'btn small', onclick: async (e) => guarded(e.target, async () => { if (await confirmBox(`Issue a new token for ${u.display_name}? Their current token stops working immediately.`, 'Issue new token')) showToken(u.username, (await api(`/users/${u.id}/rotate-token`, { method: 'POST' })).token); }) }, 'New token'), ' ',
          h('button', { class: 'btn small ' + (u.active ? 'danger' : ''), onclick: () => updateUser(u, { active: !u.active }) }, u.active ? 'Deactivate' : 'Reactivate'))))))));
}
function showToken(username, token) {
  const m = openModal({ title: `Token for ${username}`, narrow: true, content: h('div', { class: 'stack' }, h('p', { text: 'Copy this now \u2014 it will not be shown again.' }), h('div', { class: 'token-box', text: token }),
    h('button', { class: 'btn', onclick: async (e) => { try { await navigator.clipboard.writeText(token); e.target.textContent = 'Copied \u2713'; } catch (err) { toast('Select the token and copy it manually', 'error'); } } }, 'Copy to clipboard')), footer: [h('button', { class: 'btn primary', onclick: () => m.close() }, 'Done')] });
}
function openCreateUser() {
  const f = { username: h('input', { type: 'text', maxlength: 32, required: true, placeholder: 'lowercase, e.g. dana' }), display_name: h('input', { type: 'text', maxlength: 100, required: true }), email: h('input', { type: 'email' }),
    role: h('select', { value: 'member' }, optionList(ROLES.map((r) => [r, r]))), weekly_capacity_hours: h('input', { type: 'number', min: 0, max: 168, value: 40 }) };
  const create = h('button', { class: 'btn primary', onclick: () => guarded(create, async () => {
    const body = { username: f.username.value, display_name: f.display_name.value, role: f.role.value, weekly_capacity_hours: Number(f.weekly_capacity_hours.value) };
    if (f.email.value) body.email = f.email.value;
    const r = await api('/users', { method: 'POST', body });
    m.close(); state.users = (await api('/users')).items; showToken(r.user.username, r.token); route();
  }) }, 'Create user');
  const m = openModal({ title: 'New user', narrow: true, content: h('div', { class: 'stack' }, field('Username', f.username), field('Display name', f.display_name), field('E-mail (optional)', f.email), h('div', { class: 'form-grid' }, field('Role', f.role), field('Weekly capacity (h)', f.weekly_capacity_hours))), footer: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), create] });
}

/* ============================== boot ============================== */
async function boot() {
  const token = sessionStorage.getItem('zpm_token') || localStorage.getItem('zpm_token');
  if (!token) return showLogin();
  state.token = token;
  try { await loadSession(); } catch (e) { state.token = null; return showLogin(e.status === 401 ? 'Your saved token is no longer valid.' : e.message); }
  renderShell();
  route();
}
boot();
})();
