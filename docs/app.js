import { watch, signIn, signOut, details, rejected, mark } from './store.js';

const $ = (id) => document.getElementById(id);
const DAY = 864e5;

// Builds an element. Text always goes in as text, never as HTML, because
// job posts come from all over the web.
function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value == null || value === false) continue;
    if (key.startsWith('on')) el.addEventListener(key.slice(2), value);
    else el.setAttribute(key, value === true ? '' : value);
  }
  el.append(...children.flat(Infinity).filter((c) => c != null && c !== false && c !== ''));
  return el;
}

const SOURCES = { greenhouse: 'Company site', lever: 'Company site', ashby: 'Company site', smartrecruiters: 'Company site', workday: 'Company site', apple: 'Company site', page: 'Company site', linkedin: 'LinkedIn', indeed: 'Indeed', google: 'Google', zip_recruiter: 'ZipRecruiter', glassdoor: 'Glassdoor', adzuna: 'Adzuna' };
const TABS = { review: 'To review', saved: 'Saved', applied: 'Applied', hidden: 'Hidden', rejected: 'Filtered out' };
const MODES = { remote: 'Remote', hybrid: 'Hybrid', onsite: 'Onsite' };
const TYPES = { fulltime: 'Full-time', parttime: 'Part-time', contract: 'Contract', temporary: 'Temporary', internship: 'Internship' };
const KINDS = { title: 'Title', place: 'Location', mode: 'Work mode', salary: 'Salary', level: 'Level', type: 'Job type', age: 'Too old', words: 'Keywords', company: 'Blocked company', layoffs: 'Layoffs', startup: 'Startup', years: 'Experience', drugs: 'Drug test' };

let jobs = [];
let triage = {};
let run = {};
let lastVisit = 0;
let shown = []; // ids in the order on screen
let tab = 'review';
let undo = null;

/* ---- words and numbers ---- */

const localDay = (text) => new Date(text.length === 10 ? `${text}T12:00` : text);
const daysAgo = (text) => Math.round((new Date().setHours(12, 0, 0, 0) - localDay(text).setHours(12, 0, 0, 0)) / DAY);
function ago(text) {
  if (!text) return '';
  const n = daysAgo(text);
  return n <= 0 ? 'Today' : n === 1 ? 'Yesterday' : n < 14 ? `${n} days ago` : localDay(text).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: n > 300 ? 'numeric' : undefined });
}
function pay({ low, high, currency = 'USD' }) {
  if (!low && !high) return '';
  const sign = { USD: '$', GBP: '£', EUR: '€', CAD: 'CA$' }[currency] ?? `${currency} `;
  const k = (n) => `${sign}${Math.round(n / 1000)}k`;
  return low && high && k(low) !== k(high) ? `${k(low)}–${Math.round(high / 1000)}k` : k(high || low);
}
// "San Francisco, California, United States; Chicago, IL" → "San Francisco, CA +1"
function place(text, all) {
  const cities = [...new Set((text ?? '').split(/;|•|\s\|\s/).map((c) => c.replace(/\b(?:fully )?(?:remote|hybrid|on-?site|in-office)\b(?: (?:in|within))?/gi, '').replace(/\(\s*\)/g, '').replace(/^[\s,–-]+|[\s,–-]+$/g, '')
    .replace(/,\s*(?:United States|USA|US)$/, '').replace(/^(?:United States|USA|US)$/, 'US')).filter(Boolean))];
  return all ? cities.join('; ') : cities.length > 1 ? `${cities[0]} +${cities.length - 1}` : cities[0] ?? '';
}
const sourceNames = (job) => [...new Set(Object.keys(job.sources ?? {}).map((s) => SOURCES[s] ?? s))];
const statusOf = (id) => triage[id]?.status ?? 'new';
const tabOf = (id) => ({ new: 'review', seen: 'review' })[statusOf(id)] ?? statusOf(id);
const arrived = (job) => lastVisit > 0 && Date.parse(job.found) > lastVisit; // stays put once opened, so the list doesn't shuffle
const isNew = (job) => statusOf(job.id) === 'new' && arrived(job);
const outOfTen = (job) => (job.match == null ? null : Math.round(job.match / 10));
const stillOpen = (job) => job.open && !job.closed && daysAgo(job.posted ?? job.found) > 30;
const safeLink = (url) => (/^https?:\/\//i.test(url ?? '') ? url : null);

/* ---- filters ---- */

const FIELDS = ['search', 'mode', 'salary', 'score', 'source', 'posted', 'sort'];
for (let n = 100; n <= 300; n += 20) $('salary').append(h('option', { value: n * 1000 }, `$${n}k and up`));
for (let n = 9; n >= 4; n--) $('score').append(h('option', { value: n }, `Match ${n} and up`));
for (const name of new Set(Object.values(SOURCES))) $('source').append(h('option', { value: name }, name));

const UNSAID = 'Not stated';
let chosen = new Set(); // locations. None means all of them
const areasOf = (job) => Object.values(job.areas ?? {}).length ? Object.values(job.areas) : [UNSAID];

function remember() {
  const now = { unlisted: $('unlisted').checked, places: [...chosen] };
  for (const f of FIELDS) if (f !== 'search') now[f] = $(f).value;
  try { localStorage.setItem('job-board-filters', JSON.stringify(now)); } catch { /* private window */ }
}
function recall() {
  try {
    const then = JSON.parse(localStorage.getItem('job-board-filters')) ?? {};
    for (const f of FIELDS) if (then[f] && [...($(f).options ?? [])].some((o) => o.value === then[f])) $(f).value = then[f];
    $('unlisted').checked = then.unlisted ?? true;
    chosen = new Set(then.places ?? []);
  } catch { /* nothing saved */ }
}
const activeFilters = () => FIELDS.filter((f) => f !== 'sort' && f !== 'search' && $(f).value).length;

function matches(job) {
  const words = $('search').value.trim().toLowerCase();
  if (words && !`${job.title} ${job.company} ${job.location ?? ''}`.toLowerCase().includes(words)) return false;
  if (chosen.size && !areasOf(job).some((a) => chosen.has(a))) return false;
  const mode = $('mode').value;
  if (mode && (mode === 'none' ? job.mode : job.mode !== mode)) return false;
  const top = job.high || job.low;
  if ($('salary').value && (top ? top < +$('salary').value : !$('unlisted').checked)) return false;
  if ($('score').value && !(outOfTen(job) >= +$('score').value)) return false;
  if ($('source').value && !sourceNames(job).includes($('source').value)) return false;
  return !($('posted').value && daysAgo(job.posted ?? job.found) > +$('posted').value);
}
// Counts follow the other filters and the open tab, so they say what ticking one would show.
function drawPlaces() {
  const counts = new Map([...chosen].map((a) => [a, 0]));
  const kept = chosen;
  chosen = new Set();
  for (const job of jobs) if (tabOf(job.id) === tab && matches(job)) for (const a of areasOf(job)) counts.set(a, (counts.get(a) ?? 0) + 1);
  chosen = kept;
  const names = [...chosen];
  $('places').querySelector('summary').textContent = !names.length ? 'Any location' : names.length < 3 ? names.join(', ') : `${names.slice(0, 2).join(', ')} +${names.length - 2}`;
  $('places').classList.toggle('on', names.length > 0);
  $('anywhere').hidden = !names.length;
  const last = (a) => a === UNSAID;
  const sorted = [...counts].sort(([a, n], [b, m]) => last(a) - last(b) || m - n || a.localeCompare(b));
  const list = $('places').querySelector('ul');
  const focused = document.activeElement?.closest('#places li') ? document.activeElement.value : null;
  list.replaceChildren(...sorted.map(([a, n]) => h('li', {}, h('label', {}, h('input', { type: 'checkbox', value: a, checked: chosen.has(a), onchange: (e) => {
    chosen[e.target.checked ? 'add' : 'delete'](a);
    remember();
    draw();
  } }), h('span', {}, a), h('span', { class: 'n' }, n)))));
  if (focused != null) [...list.querySelectorAll('input')].find((i) => i.value === focused)?.focus({ preventScroll: true });
}
function compare(a, b) {
  const by = $('sort').value;
  const newest = (b.posted ?? b.found ?? '').localeCompare(a.posted ?? a.found ?? '');
  const score = (b.match ?? -1) - (a.match ?? -1) || (b.score ?? -1) - (a.score ?? -1);
  return by === 'posted' ? newest || score : by === 'salary' ? (b.high || b.low || 0) - (a.high || a.low || 0) || score : score || newest;
}

/* ---- the list ---- */

function draw() {
  const counts = { review: 0, saved: 0, applied: 0, hidden: 0 };
  for (const job of jobs) counts[tabOf(job.id)]++;
  $('tabs').replaceChildren(...Object.entries(TABS).map(([key, name]) => h('button', { type: 'button', 'aria-current': key === tab ? 'page' : null, onclick: () => go(key) },
    name, counts[key] ? h('span', {}, counts[key]) : '')));

  const fresh = jobs.filter(isNew).length;
  $('headline').textContent = fresh ? `${fresh} new ${fresh === 1 ? 'job' : 'jobs'}` : counts.review ? `${counts.review} to review` : 'All caught up';
  document.body.classList.toggle('no-scores', !jobs.some((j) => j.match != null));
  const active = activeFilters();
  $('more').textContent = active ? `Filters (${active})` : 'Filters';
  $('clear').hidden = !active;
  $('unlisted-label').hidden = !$('salary').value;
  $('filters').classList.toggle('rejects', tab === 'rejected');
  drawRun();
  drawPlaces();
  if (tab === 'rejected') return drawRejected();

  const here = jobs.filter((j) => tabOf(j.id) === tab && matches(j)).sort(compare);
  const best = tab === 'review' && $('sort').value === 'posted' ? recommended(here) : [];
  // The rest stays strictly by date. The marker shows which ones just arrived.
  const groups = best.length ? [['Recommended for you', best], ['Newest', here.filter((j) => !best.includes(j))]]
    : tab === 'review' && $('sort').value !== 'posted' && here.some(arrived) ? [[`New since ${sinceLast()}`, here.filter(arrived)], ['Earlier', here.filter((j) => !arrived(j))]] : [['', here]];
  shown = groups.flatMap(([, g]) => g.map((j) => j.id));
  $('list').replaceChildren(...groups.filter(([, g]) => g.length).map(([name, group]) => h('div', { class: 'group' }, name && h('h2', {}, name), h('ul', {}, group.map((j) => row(j, group === best))))));
  if (!here.length) $('list').append(empty(counts[tab]));
  markOpen();
}
const sinceLast = () => { const d = new Date(lastVisit); return daysAgo(d.toISOString()) < 1 ? d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' }) : ago(d.toISOString()).toLowerCase().replace(/^[a-z]{3} \d/, (m) => m[0].toUpperCase() + m.slice(1)); };

function empty(total) {
  if (total) return h('p', { class: 'empty' }, 'Nothing here matches your filters.');
  return h('p', { class: 'empty' }, { review: jobs.length ? 'Nothing left to review.' : 'No jobs yet. They show up after the collector runs on your Mac.', saved: 'No saved jobs yet.', applied: "No applications yet.", hidden: 'Nothing hidden.' }[tab]);
}
// A good match overall whose work also fits, not one that's only in the right place.
const recommended = (list) => list.filter((j) => j.match >= 60 && j.score >= 5 && !j.closed)
  .sort((a, b) => b.match - a.match || b.score - a.score || (b.posted ?? b.found).localeCompare(a.posted ?? a.found)).slice(0, 20);

function row(job, because) {
  return h('li', {}, h('a', { href: `#${job.id}`, class: `row${isNew(job) ? ' new' : ''}${statusOf(job.id) === 'seen' && tab === 'review' ? ' seen' : ''}`, 'data-id': job.id },
    h('span', { class: `score${outOfTen(job) >= 6 ? ' high' : ''}`, 'aria-label': job.match == null ? 'No match rating' : `Match ${outOfTen(job)} out of 10` }, outOfTen(job) ?? '–'),
    h('span', { class: 'what' }, h('span', { class: 'title' }, h('span', {}, job.title)), h('span', { class: 'company' }, job.company)),
    h('span', { class: 'where' }, [MODES[job.mode], place(job.location)].filter(Boolean).join(', ')),
    h('span', { class: 'pay' }, pay(job)),
    h('span', { class: 'when' }, job.closed ? 'Probably closed' : `${ago(job.posted ?? job.found)}${stillOpen(job) ? ', still open' : ''}`),
    h('span', { class: 'from' }, sourceNames(job).join(', ')),
    job.flag && h('span', { class: 'flag' }, job.flag),
    because && h('span', { class: 'because' }, [job.industry && `${job.industry}.`, job.why].filter(Boolean).join(' '))));
}

let kind = '';
async function drawRejected() {
  shown = [];
  let all;
  try { all = Object.entries(await rejected()); } catch { return $('list').replaceChildren(h('p', { class: 'empty' }, "Couldn't load these. Check your connection.")); }
  if (tab !== 'rejected') return;
  const counts = {};
  for (const [, j] of all) counts[j.kind] = (counts[j.kind] ?? 0) + 1;
  const words = $('search').value.trim().toLowerCase();
  const here = all.map(([, j]) => j).filter((j) => (!kind || j.kind === kind) && (!words || `${j.title} ${j.company} ${j.why}`.toLowerCase().includes(words)))
    .sort((a, b) => (b.posted ?? '').localeCompare(a.posted ?? ''));
  const pick = h('select', { id: 'kind', onchange: (e) => { kind = e.target.value; drawRejected(); } }, h('option', { value: '' }, `All reasons (${all.length})`),
    Object.entries(counts).sort((a, b) => b[1] - a[1]).map(([k, n]) => h('option', { value: k, selected: k === kind }, `${KINDS[k] ?? k} (${n})`)));
  $('list').replaceChildren(
    h('div', { class: 'intro' }, h('p', {}, 'Jobs your filters turned down. If good ones are in here, loosen preferences.yaml.'), h('label', {}, 'Reason ', pick)),
    h('ul', {}, here.slice(0, 300).map((j) => h('li', {}, h('a', { class: 'row reject', href: safeLink(j.url), target: '_blank', rel: 'noopener noreferrer' },
      h('span', { class: 'what' }, h('span', { class: 'title' }, h('span', {}, j.title)), h('span', { class: 'company' }, j.company)),
      h('span', { class: 'why' }, j.why), h('span', { class: 'when' }, ago(j.posted)))))));
  if (!here.length) $('list').append(h('p', { class: 'empty' }, 'Nothing here.'));
}

function drawRun() {
  const [head, body] = $('run').children;
  $('run').hidden = !run.at;
  if (!run.at) return;
  const troubled = Object.entries(run.sources ?? {}).filter(([, s]) => s.problems);
  const old = Date.now() - Date.parse(run.at) > 1.5 * DAY;
  const when = new Date(run.at);
  head.textContent = `Collected ${ago(run.at).toLowerCase()}${daysAgo(run.at) < 2 ? ` at ${when.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })}` : ''}`
    + (troubled.length ? `, trouble with ${troubled.length} ${troubled.length === 1 ? 'source' : 'sources'}` : '');
  body.replaceChildren(
    old ? h('p', {}, "The collector hasn't run lately. Check that your Mac is on.") : '',
    run.email ? h('p', {}, `${run.email}.`) : '',
    run.scoring?.note ? h('p', {}, `Scores: ${run.scoring.note}.`) : '',
    h('dl', {}, Object.entries(run.sources ?? {}).map(([name, s]) => [h('dt', {}, { greenhouse: 'Greenhouse', lever: 'Lever', ashby: 'Ashby', smartrecruiters: 'SmartRecruiters', workday: 'Workday', apple: 'Apple', page: 'Single pages' }[name] ?? SOURCES[name] ?? name),
      h('dd', {}, `${s.found.toLocaleString()} found, ${s.new.toLocaleString()} new`, Object.values(s.problems ?? {}).map((p) => h('small', {}, p)))])));
}

/* ---- one job ---- */

const openId = () => decodeURIComponent(location.hash.slice(1));
const find = (id) => jobs.find((j) => j.id === id);
const wide = matchMedia('(min-width: 900px)');
let drawn = null;

function markOpen() {
  const id = openId();
  for (const a of $('list').querySelectorAll('a[data-id]')) a.toggleAttribute('aria-current', a.dataset.id === id);
}
async function openPanel() {
  const id = openId();
  const job = find(id);
  markOpen();
  document.body.classList.toggle('open', !!job);
  $('panel').hidden = !job;
  if (!job) { drawn = null; return; }
  if (drawn === id) return drawActions();
  saveNotes();
  drawn = id;
  const score = job.match != null && h('p', { class: 'verdict' }, h('b', { class: outOfTen(job) >= 6 ? 'high' : '' }, outOfTen(job)),
    h('span', {}, job.why ?? "Claude hasn't rated this one yet, so this only counts where it is and the industry."));
  const facts = [['Where', [MODES[job.mode], place(job.location, true)].filter(Boolean).join(', ')], ['Pay', pay(job) || 'Not listed'], ['Industry', job.industry], ['Level', job.level && job.level[0].toUpperCase() + job.level.slice(1)],
    ['Type', TYPES[job.type]], ['Posted', stillOpen(job) ? `${ago(job.posted ?? job.found)}. Still on the company's site ${ago(run.at).toLowerCase()}` : ago(job.posted)], ['Found', ago(job.found)]].filter(([, v]) => v);
  const notes = h('textarea', { id: 'notes', rows: 2, maxlength: 5000, onchange: saveNotes });
  notes.value = triage[id]?.notes ?? '';
  $('panel').replaceChildren(
    h('div', { class: 'bar' }, h('button', { type: 'button', class: 'quiet', onclick: close }, wide.matches ? 'Close' : 'Back'),
      h('button', { type: 'button', class: 'quiet', onclick: () => step(-1), 'aria-label': 'Previous job' }, 'Previous'), h('button', { type: 'button', class: 'quiet', onclick: () => step(1), 'aria-label': 'Next job' }, 'Next')),
    h('div', { class: 'body' },
      h('h2', { tabindex: -1 }, job.title), h('p', { class: 'company' }, job.company), job.closed && h('p', { class: 'closed' }, "This is probably closed. The company took it down, or it hasn't been seen anywhere for two weeks."),
      job.flag && h('p', { class: 'flag' }, `${job.flag}.`), score, h('ul', { id: 'flags', hidden: true }), h('dl', {}, facts.map(([k, v]) => [h('dt', {}, k), h('dd', {}, v)])),
      h('p', { id: 'links' }), h('label', { for: 'notes' }, 'Notes'), notes, h('div', { id: 'description' }, h('p', {}, 'Loading…'))),
    h('div', { id: 'actions' }));
  drawActions();
  $('panel').scrollTop = 0;
  $('panel').querySelector('.body').scrollTop = 0;
  if (!wide.matches) $('panel').querySelector('h2').focus({ preventScroll: true });
  if (statusOf(id) === 'new') setTimeout(() => { if (openId() === id && statusOf(id) === 'new') send(id, 'seen'); }, 600);
  let more;
  try { more = await details(id); } catch { if (openId() === id) $('description').replaceChildren(h('p', {}, "Couldn't load the description. Check your connection, then open this job again.")); return; }
  if (openId() !== id || !$('description')) return;
  const flags = Object.values(more.flags ?? {});
  $('flags').hidden = !flags.length;
  $('flags').replaceChildren(...flags.map((f) => h('li', {}, f)));
  const links = Object.values(more.links ?? {}).filter((l) => safeLink(l.url)).sort((a, b) => (SOURCES[b.source] === 'Company site') - (SOURCES[a.source] === 'Company site'));
  const seen = {};
  $('links').replaceChildren(...links.map((l, i) => {
    const name = SOURCES[l.source] ?? l.source;
    seen[name] = (seen[name] ?? 0) + 1;
    return h('a', { href: l.url, target: '_blank', rel: 'noopener noreferrer', class: i ? '' : 'solid' }, `${i ? '' : 'Open on '}${i || name !== 'Company site' ? name : 'company site'}${seen[name] > 1 ? ` ${seen[name]}` : ''}`);
  }));
  $('description').replaceChildren(...prose(more.description));
}

// The collector sends plain text, with "## " before headings and "• " before bullets.
function prose(text) {
  const out = [];
  let list = null;
  for (const line of (text ?? '').split('\n')) {
    if (!line.trim()) continue;
    if (line.startsWith('• ')) {
      if (!list) out.push(list = h('ul'));
      list.append(h('li', {}, line.slice(2)));
      continue;
    }
    list = null;
    out.push(line.startsWith('## ') ? h('h3', {}, line.slice(3)) : h('p', {}, line));
  }
  return out.length ? out : [h('p', {}, 'No description came with this one. Open the posting to read it.')];
}

function drawActions() {
  const id = openId();
  const now = statusOf(id);
  $('actions')?.replaceChildren(...[['saved', 'Save', 'Saved'], ['applied', 'Applied', 'Applied'], ['hidden', 'Hide', 'Hidden']].map(([status, name, done]) =>
    h('button', { type: 'button', 'aria-pressed': String(now === status), onclick: () => triageTo(status) }, now === status ? done : name)));
}
function close() {
  saveNotes();
  history.replaceState(null, '', location.pathname + location.search);
  openPanel();
}
function open(id) {
  const there = !!find(openId());
  if (there) history.replaceState(null, '', `#${id}`); else history.pushState(null, '', `#${id}`);
  openPanel();
  $('list').querySelector(`a[data-id="${id}"]`)?.scrollIntoView({ block: 'nearest' });
}
function step(by) {
  const at = shown.indexOf(openId());
  const next = shown[at < 0 ? 0 : at + by];
  if (next) open(next);
}

/* ---- marking ---- */

async function send(id, status) {
  const before = triage[id];
  triage[id] = { ...before, status };
  draw();
  if (openId() === id) drawActions();
  try { await mark(id, { status }); return true; } catch (err) {
    triage[id] = before;
    draw();
    drawActions();
    toast(err.message);
    return false;
  }
}
async function triageTo(status) {
  const id = openId();
  const job = find(id);
  if (!job) return;
  const before = statusOf(id);
  const to = before === status ? 'seen' : status; // pressing it again takes it back
  const at = shown.indexOf(id);
  const next = shown[at + 1] ?? shown[at - 1];
  const leaves = tabOf(id) === tab;
  const saving = send(id, to);
  if (leaves && tabOf(id) !== tab) { if (next) open(next); else close(); }
  if (await saving) {
    undo = () => send(id, before).then((ok) => ok && open(id));
    toast(`${{ saved: 'Saved', applied: 'Marked as applied', hidden: 'Hidden', seen: 'Moved back to review' }[to]}: ${job.title}, ${job.company}`, true);
  }
}
async function saveNotes() {
  const box = $('notes');
  if (!box || !drawn) return;
  const id = drawn;
  const notes = box.value.trim();
  if (notes === (triage[id]?.notes ?? '')) return;
  const before = triage[id];
  triage[id] = { ...before, status: statusOf(id), notes };
  try { await mark(id, { status: statusOf(id), notes }); } catch (err) { triage[id] = before; toast(err.message); }
}

let hiding;
function toast(text, canUndo) {
  $('toast').querySelector('span').textContent = text;
  $('toast').querySelector('button').hidden = !canUndo;
  $('toast').hidden = false;
  clearTimeout(hiding);
  hiding = setTimeout(() => { $('toast').hidden = true; }, 6000);
}
function takeBack() {
  if (!undo) return;
  undo();
  undo = null;
  $('toast').hidden = true;
}

/* ---- controls ---- */

function go(key) {
  if (tab === key) return;
  tab = key;
  if (openId()) close();
  draw();
  $('tabs').querySelector('[aria-current]').scrollIntoView({ inline: 'nearest', block: 'nearest' });
  scrollTo(0, 0);
  $('list').scrollTop = 0;
}
for (const f of [...FIELDS, 'unlisted']) $(f).addEventListener('input', () => { remember(); draw(); });
$('clear').addEventListener('click', () => { for (const f of FIELDS) if (f !== 'sort') $(f).value = ''; $('unlisted').checked = true; remember(); draw(); });
$('more').addEventListener('click', () => { const on = $('filters').classList.toggle('expanded'); $('more').setAttribute('aria-expanded', on); });
$('toast').querySelector('button').addEventListener('click', takeBack);
$('list').addEventListener('click', (e) => {
  const a = e.target.closest('a[data-id]');
  if (!a || e.metaKey || e.ctrlKey || e.shiftKey) return;
  e.preventDefault();
  open(a.dataset.id);
});
$('anywhere').addEventListener('click', () => { chosen.clear(); remember(); draw(); $('places').open = false; });
addEventListener('click', (e) => { if (!e.target.closest('#places') && e.target.isConnected) $('places').open = false; });
$('places').addEventListener('keydown', (e) => { if (e.key === 'Escape') { $('places').open = false; $('places').querySelector('summary').focus(); } });
addEventListener('popstate', openPanel);
addEventListener('pagehide', saveNotes);
addEventListener('keydown', (e) => {
  if (e.metaKey || e.ctrlKey || e.altKey || document.body.classList.contains('locked')) return;
  if (e.target.matches('input, textarea, select')) { if (e.key === 'Escape') e.target.blur(); return; }
  const act = { j: () => step(1), k: () => step(-1), s: () => triageTo('saved'), a: () => triageTo('applied'), h: () => triageTo('hidden'), u: takeBack, Escape: () => openId() && close(), '/': () => $('search').focus() }[e.key];
  if (act) { e.preventDefault(); act(); }
});

/* ---- getting in ---- */

for (const id of ['sign-in', 'switch']) $(id).addEventListener('click', async () => { try { await signIn(); } catch (err) { $('gate-text').textContent = err.message; } });
$('sign-out').addEventListener('click', signOut);
recall();
watch((now) => {
  document.body.classList.toggle('locked', now.status !== 'ready');
  $('sign-in').hidden = now.status !== 'out';
  $('switch').hidden = now.status !== 'denied';
  if (now.status !== 'ready') {
    $('gate-text').textContent = { out: 'Sign in to see your jobs.', denied: `${now.email} doesn't have access to this board.`, error: "Couldn't load your jobs. Check your connection and reload the page." }[now.status];
    jobs = []; triage = {}; run = {};
    $('list').replaceChildren(); $('panel').replaceChildren(); drawn = null;
    return;
  }
  jobs = Object.entries(now.jobs).map(([id, j]) => ({ id, ...j }));
  ({ triage, run, lastVisit } = now);
  draw();
  openPanel();
});
