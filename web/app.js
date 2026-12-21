// Leveling log: one page, no build step, no outside scripts. Every value
// that came from the game (player names, zones, guide names) goes in with
// textContent, never as HTML: other people choose their names.
//
// The whole file is one function: its names (`$` above all) stay out of
// the page's global scope, which other scripts on the full page share.
(() => {
'use strict';

const SVGNS = 'http://www.w3.org/2000/svg';
const $ = (sel) => document.querySelector(sel);
const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  setAttrs(el, attrs);
  append(el, kids);
  return el;
}
function s(tag, attrs, ...kids) {
  const el = document.createElementNS(SVGNS, tag);
  setAttrs(el, attrs);
  append(el, kids);
  return el;
}
function setAttrs(el, attrs) {
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'text') el.textContent = v;
    else if (k === 'class') el.setAttribute('class', v);
    else if (k === 'width%') el.style.width = v + '%';
    else if (k === 'left%') el.style.left = v + '%';
    else el.setAttribute(k, v === true ? '' : v);
  }
}
function append(el, kids) {
  for (const k of kids.flat(Infinity)) {  // nested lists of parts read as one
    if (k === null || k === undefined || k === false) continue;
    el.append(k instanceof Node ? k : document.createTextNode(String(k)));
  }
}

// ------------------------------------------------------------ formatting

const nf = new Intl.NumberFormat('en-GB');
const fmtNum = (n) => (n === null || n === undefined ? '?' : nf.format(Math.round(n)));
// The Pace tile on the leveling clock (header.pace_level): a level's leveling
// time, then its played time with what the rest went to, so it reads one pace
// with Next level's: "2h 05m played, incl. 0.2 h professions, 0.1 h town".
function paceLevel(pl) {
  const rest = [['profession', 'professions'], ['town', 'town'], ['afk', 'AFK']]
    .filter(([k]) => pl[k] >= 0.1).map(([k, w]) => `${pl[k]} h ${w}`);
  return [h('span', { class: 'sub', text: pl.levels > 1 ? `a level leveling, over the last ${pl.levels}` : 'leveling, the one finished level' }),
    h('span', { class: 'sub', text: `${dur(pl.played_s)} played${rest.length ? ', incl. ' + rest.join(', ') : ''}` })];
}

function fmtK(n) {
  if (n === null || n === undefined) return '?';
  return n >= 10000 ? (n / 1000).toFixed(1).replace(/\.0$/, '') + 'k' : fmtNum(n);
}
function dur(sec) {
  if (sec === null || sec === undefined) return '?';
  sec = Math.round(sec);
  if (sec < 60) return sec + 's';
  const m = Math.round(sec / 60);
  if (m < 60) return m + 'm';
  const hh = Math.floor(m / 60);
  const mm = m % 60;
  return mm ? `${hh}h ${String(mm).padStart(2, '0')}m` : `${hh}h`;
}
const dayFmt = new Intl.DateTimeFormat('en-GB', { weekday: 'short', day: 'numeric', month: 'short' });
const timeFmt = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' });
const shortDay = new Intl.DateTimeFormat('en-GB', { weekday: 'short', day: 'numeric' });
const toDate = (t) => (t ? new Date(t) : null);
function when(t) {
  const d = toDate(t);
  return d ? `${dayFmt.format(d)}, ${timeFmt.format(d)}` : '?';
}
function day(t) {
  const d = toDate(t);
  return d ? dayFmt.format(d) : '?';
}
function ago(t) {
  const d = toDate(t);
  if (!d) return '';
  const min = (Date.now() - d.getTime()) / 60000;
  if (min < 2) return 'just now';
  if (min < 60) return `${Math.round(min)} min ago`;
  if (min < 24 * 60) return `${Math.round(min / 60)} h ago`;
  if (min < 48 * 60) return 'yesterday';
  return `${Math.round(min / 1440)} days ago`;
}
function coins(copper) {
  if (copper === null || copper === undefined) return h('span', { class: 'coins', text: 'unknown' });
  const g = Math.floor(copper / 10000);
  const sv = Math.floor((copper % 10000) / 100);
  const c = Math.round(copper % 100);
  const label = `${g} gold, ${sv} silver, ${c} copper`;
  return h('span', { class: 'coins', 'aria-label': label, title: label },
    g ? h('span', { class: 'coin g', text: fmtNum(g) }) : null,
    g || sv ? h('span', { class: 'coin s', text: sv }) : null,
    h('span', { class: 'coin c', text: c }));
}

// ------------------------------------------------------------ state

const state = { chars: [], char: null, data: null, market: null, config: { view: 'public' }, tab: 'overview', journal: null, advice: null, adviceOrder: 'gain' };
// One outstanding draw per panel. Changing character invalidates all of them,
// even if the reader switches straight back to the first character.
const requests = new Map();
function latestRequest(panel) {
  const token = Symbol();
  requests.set(panel, token);
  return () => requests.get(panel) === token;
}
const feat = (k) => Boolean(state.config && state.config[k]);
// The public view: the card, the climb, the dungeons and the level snapshots,
// nothing else (wowstats/redact.py). Its answers carry only those fields.
const PUBLIC = document.documentElement.dataset.view === 'public';

// The public site is a static bundle (wow-stats publish): the same page,
// with every answer saved as a file at /data/<what>/<name>[/<level>].json.
const STATIC = document.documentElement.dataset.static === '1';
function api(what, params) {
  const p = Object.fromEntries(Object.entries(params || {}).filter(([, v]) => v !== null && v !== undefined && v !== ''));
  if (!STATIC) {
    const q = new URLSearchParams(p).toString();
    return '/api/' + what + (q ? '?' + q : '');
  }
  const parts = [what, ...['name', 'level'].filter((k) => k in p).map((k) => encodeURIComponent(p[k]))];
  return 'data/' + parts.join('/') + '.json';  // relative: the bundle may live under a prefix
}
window.wowApi = api;

// The full-content bundle seals its data (AES-256-GCM, wowstats/publish.py):
// the key is the link's fragment (#...), which the browser never sends. It
// stays in the address bar so the link can be bookmarked and shared.
const SEALED = document.documentElement.dataset.sealed === '1';
const KEY = SEALED ? location.hash.slice(1) : '';
// A pasted link that only changes the fragment doesn't reload the page.
if (SEALED) window.addEventListener('hashchange', () => location.reload());
// The section links (#levels, #fights...) go by script: the target may sit
// on another tab (goTo opens it), and on the sealed page following one would
// put "levels" where the key was, and the reload above would then lock the
// page ("Nothing here.") on a plain click.
document.addEventListener('click', (ev) => {
  const a = ev.target.closest && ev.target.closest('a[href^="#"]');
  if (!a || ev.defaultPrevented) return;  // a move's link: goTo already went
  const href = a.getAttribute('href');
  if (href.length < 2) return;
  ev.preventDefault();  // never followed: see above
  if (destination(href)) goTo(href);
});
// ------------------------------------------------------------ settled

// One signal for "the page is done": every answer it asked for is in and
// drawn, its fonts are in, and no section jump is still on its way. Until
// then the root carries data-busy (index.html starts with it). The page
// shows before most of it: the gear advice, the findings and the news land
// after the first paint, and the fonts swap in (font-display: swap). What
// acts before that point, a reader's script or a test, sees the page
// mid-change: the 0.7.0 release gate failed three runs in a row on a
// loaded runner, each time on a different section.
let loads = 0;  // answers asked for and not drawn yet (getJSON, fetchSealed)
let checking = false;
let jumping = false;
const drawnWaiters = [];
function busyMark() {
  document.documentElement.toggleAttribute('data-busy', loads > 0 || checking || jumping);
}
function hold() {
  loads += 1;
  busyMark();
  let held = true;
  return () => {
    if (!held) return;
    held = false;
    loads -= 1;
    if (!loads) checkDrawn();
  };
}
// An answer is drawn by the code that awaited it, after its fetch is done:
// the check runs in the next task, by when that code has drawn it, or has
// asked for the next answer it needs (the Overview's news).
function checkDrawn() {
  if (checking) return;
  checking = true;
  setTimeout(async () => {
    // A face the new text needs starts loading at layout: lay out first.
    void document.documentElement.offsetHeight;
    if (!loads && document.fonts && document.fonts.status === 'loading') await document.fonts.ready;
    checking = false;
    if (loads) return;  // its own release checks again
    for (const f of drawnWaiters.splice(0)) f();
    busyMark();
  });
}
// Resolves once every answer asked for so far is in and drawn.
function whenDrawn() {
  return loads || checking ? new Promise((r) => drawnWaiters.push(r)) : Promise.resolve();
}

// A jump by script ends with its target in place once the page is drawn, as
// a browser does for a fragment link it follows itself. The late sections,
// icons and fonts land above the targets (the gear advice in #gear, a
// screen tall) and move them. The browser's scroll anchoring then holds
// what is on screen in place, and WebKit stops a smooth scroll the anchoring
// moves: the 0.7.0 release gate found #levels where the click had left it,
// 459 px short, in Linux WebKit only. So the jump owns the scroll while it
// is on (no anchoring), goes again whenever its target moves or a scroll
// stops short, and is over only when the page is drawn and the target sits
// where it was sent. The reader scrolling, tapping or typing takes over.
const LET_GO = ['wheel', 'touchstart', 'keydown', 'mousedown'];
const SMOOTH = !reduceMotion && 'onscrollend' in window;  // without scrollend, nothing says a smooth scroll is over
let unpin = null;
function jumpTo(el, block) {
  if (unpin) unpin();
  // The scroll that puts the target at `block`, under the sticky bar
  // (scroll-padding-top), within what the page can scroll.
  const dest = () => {
    const root = document.documentElement;
    const r = el.getBoundingClientRect();
    const pad = parseFloat(getComputedStyle(root).scrollPaddingTop) || 0;
    const y = block === 'center' ? r.top - pad - (root.clientHeight - pad - r.height) / 2 : r.top - pad;
    return Math.round(Math.max(0, Math.min(root.scrollHeight - root.clientHeight, window.scrollY + y)));
  };
  const there = () => Math.abs(window.scrollY - dest()) <= 1;
  let to = null;
  let moving = false;
  let all = false;
  const go = (smooth = SMOOTH) => {
    to = dest();
    if (there()) return;
    moving = smooth;
    window.scrollTo({ top: to, behavior: smooth ? 'smooth' : 'auto' });
  };
  const ro = window.ResizeObserver ? new ResizeObserver(() => { if (el.isConnected && dest() !== to) go(); }) : null;
  const done = () => {
    if (ro) ro.disconnect();
    window.removeEventListener('scrollend', ended);
    for (const t of LET_GO) window.removeEventListener(t, done, true);
    if (unpin === done) unpin = null;
    jumping = false;
    document.documentElement.style.overflowAnchor = '';
    busyMark();
  };
  const settle = () => {
    if (!el.isConnected) { done(); return; }
    if (moving) return;  // its scrollend comes back here
    // Stopped short: again while the page still draws; once it is drawn,
    // straight there, so the jump ends.
    if (!there()) go(!all && SMOOTH);
    if (all) done();
  };
  function ended() { moving = false; settle(); }
  if (ro) ro.observe(document.body);
  window.addEventListener('scrollend', ended);
  for (const t of LET_GO) window.addEventListener(t, done, { capture: true, passive: true });
  unpin = done;
  jumping = true;
  document.documentElement.style.overflowAnchor = 'none';
  busyMark();
  go();
  whenDrawn().then(() => {
    if (unpin !== done) return;
    all = true;
    settle();
  });
}
let cryptoKey = null;
let nameKey = null;
function keyBytes() {
  return Uint8Array.from(atob(KEY.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0));
}
async function openBytes(path, buf) {
  if (!cryptoKey) cryptoKey = await crypto.subtle.importKey('raw', keyBytes(), 'AES-GCM', false, ['decrypt']);
  const b = new Uint8Array(buf);
  return new Uint8Array(await crypto.subtle.decrypt(
    { name: 'AES-GCM', iv: b.slice(0, 12), additionalData: new TextEncoder().encode(path) }, cryptoKey, b.slice(12)));
}
// A sealed file's name is a keyed hash of its path (wowstats/publish.py
// sealed_name), so the folder doesn't say which characters exist: the same
// HMAC-SHA256 under a key derived from the link's key.
const HMAC = { name: 'HMAC', hash: 'SHA-256' };
async function sealedUrl(path) {
  if (!nameKey) {
    const k = await crypto.subtle.importKey('raw', keyBytes(), HMAC, false, ['sign']);
    const nk = await crypto.subtle.sign('HMAC', k, new TextEncoder().encode('wow-stats zogzog file names v1'));
    nameKey = await crypto.subtle.importKey('raw', nk, HMAC, false, ['sign']);
  }
  const mac = new Uint8Array(await crypto.subtle.sign('HMAC', nameKey, new TextEncoder().encode(path)));
  let bin = '';
  for (const b of mac) bin += String.fromCharCode(b);
  return 'data/' + btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '') + '.enc';
}
// The decrypted bytes of the bundle's data/<path>; throws when it isn't there.
async function fetchSealed(path) {
  const release = hold();
  try {
    const r = await fetch(await sealedUrl(path), { credentials: 'same-origin' });
    if (!r.ok) throw httpError(r, null);
    return await openBytes(path, await r.arrayBuffer());
  } finally {
    release();
  }
}
// The item icons (web/items.js) are sealed data files too.
window.wowFetchSealed = fetchSealed;
function locked() {
  document.body.replaceChildren(h('main', { class: 'locked' }, h('p', { text: 'Nothing here.' })));
  document.title = 'Leveling log';
}

// A failed answer: the server's own words when it has some, and the status
// on the error, so a caller can tell a missing file (404) from a failure.
// The status text is for the console: a page says it in its own words.
function httpError(r, body) {
  const e = new Error((body && body.error) || `${r.status} ${r.statusText}`);
  e.status = r.status;
  return e;
}
// An answer worked out on its first request that outlasts the server's wait
// (wowstats.prebuilt.LAZY_WAIT_S): 202 "working", the work going on. Every
// caller waits for it in place, asking again, and never gets an error.
function working(r, body) {
  return r.status === 202 && !!body?.rebuilding;
}
// A panel whose answer is not in after a second shows the Loading box in its
// place and says what is being worked out (owner, 2026-12-21: first opens
// left panels blank for 14 to 20 s, and a blank page looks broken). The box
// goes in at once, hidden for its first second by its CSS (.panelwait), so a
// quick answer never flashes it; the answer's own drawing replaces it.
// It takes the place of a "Reading…" line (.loading) or of an empty host;
// a host that already shows something keeps it (a quiet refresh), unless
// `top` puts the box above it (the character's first read, which every
// panel waits on). done() puts back what the box replaced if nothing drew
// over it. The public and static pages read local files: no box there.
let panelWaitGone = 0;
function panelWait(host, what, { top = false } = {}) {
  if (!host || PUBLIC || STATIC) return () => {};
  const holder = host.querySelector('.loading, .panelwait');
  if (!holder && host.firstElementChild && !top) return () => {};
  const box = h('div', { class: 'plate banner rebuildbox panelwait', role: 'status', 'aria-live': 'polite' },
    h('h2', { text: 'Loading' }), h('p', { text: `Working out ${what}. The first open of the day takes up to a minute.` }));
  // The panel's next wait, right after one that showed: no second of blank between them.
  if (performance.now() - panelWaitGone < 300) box.classList.add('now');
  const since = performance.now();
  if (holder) holder.replaceWith(box);
  else if (host.firstElementChild) host.prepend(box);
  else fill(host, box);
  return () => {
    if (!box.isConnected) return;
    if (box.classList.contains('now') || performance.now() - since >= 1000) panelWaitGone = performance.now();
    if (holder && !holder.classList.contains('panelwait')) box.replaceWith(holder); else box.remove();
  };
}
async function getJSON(url, { current, waiting, panel, what, top } = {}) {
  if (SEALED) return JSON.parse(new TextDecoder().decode(await fetchSealed(url)));
  const release = hold();
  const done = panel ? panelWait(panel, what, { top }) : null;
  let boxed = false;
  try {
    let delay = 0;
    for (;;) {
      const r = await fetch(url, { headers: { Accept: 'application/json' }, credentials: 'same-origin' });
      let body = null;
      try { body = await r.json(); } catch (e) { body = null; }
      if (r.ok && !working(r, body)) return body;
      if (working(r, body) || (current && r.status === 503 && body?.rebuilding)) {
        if (current && !current()) return null;
        if (waiting) waiting(body.line);
        else if (!current && !boxed) { boxed = true; loadingShow(body); }
        delay = Math.max(Number(r.headers.get('Retry-After')) || 5, Math.min(30, delay * 2));
        await new Promise(resolve => setTimeout(resolve, Math.max(1, delay) * 1000));
        if (current && !current()) return null;
        continue;
      }
      // A login in front (reverse proxy, OIDC) answers a lapsed session with a
      // redirect fetch can't follow across origins: reload so the browser logs in.
      if (r.type === 'opaqueredirect' || r.status === 0) location.reload();
      if (r.status === 503 && body && body.rebuilding) rebuilding(body, r, url);
      throw httpError(r, body);
    }
  } finally {
    if (boxed) loadingDone();
    if (done) done();
    release();
  }
}
window.wowGetJSON = getJSON;

// The server is building this person's page (wowstats.prebuilt.Rebuilding,
// a 503 with Retry-After): one placeholder in place of the tabs' content,
// the server's own line, asked again after Retry-After, and the page drawn
// again once the answers are in. The header and the tabs stay.
const rebuild = { el: null, timer: null, release: null, pending: new Set(), loading: 0 };
function rebuildBox() {
  if (!rebuild.el) {
    rebuild.el = h('section', { id: 'rebuilding', class: 'plate banner rebuildbox', role: 'status', 'aria-live': 'polite' });
    const first = $('#home') || $('#main');
    first.parentNode.insertBefore(rebuild.el, first);
    rebuild.release = hold();  // the page isn't settled while it waits
  }
  document.body.classList.add('rebuilding');
}
// The same box while getJSON waits for a "working" answer its caller draws
// itself once it is in: no redraw after, the box goes with the last one.
function loadingShow(body) {
  rebuild.loading += 1;
  rebuildBox();
  if (!rebuild.pending.size) fill(rebuild.el, h('h1', { text: 'Loading' }), h('p', { text: body.line }));
}
function loadingDone() {
  rebuild.loading -= 1;
  if (rebuild.loading || rebuild.pending.size || !rebuild.el) return;
  rebuild.el.remove();
  rebuild.el = null;
  document.body.classList.remove('rebuilding');
  const release = rebuild.release;
  rebuild.release = null;
  release();
}
function rebuilding(body, r, url) {
  rebuild.pending.add(url);
  rebuildBox();
  const since = body.since ? ` Started at ${timeFmt.format(new Date(body.since))}.` : '';
  // "working": an answer worked out on this first request (the server's lazy answers), not a rebuild.
  fill(rebuild.el, h('h1', { text: body.why === 'working' ? 'Loading' : 'Rebuilding' }), h('p', { text: body.line + since }));
  const wait = Math.max(1, Number(r.headers.get('Retry-After')) || 5);
  if (rebuild.timer === null) rebuild.timer = setTimeout(rebuildCheck, wait * 1000);
}
async function rebuildCheck() {
  let r = null;
  let body = null;
  // The saved spec, character and other panels can finish at different
  // stages. Only a response for the URL that failed clears that wait.
  const url = rebuild.pending.values().next().value;
  try {
    r = await fetch(url, { headers: { Accept: 'application/json' }, credentials: 'same-origin' });
    try { body = await r.json(); } catch (e) { body = null; }
  } catch (e) { r = null; }
  rebuild.timer = null;
  if (r && (r.status === 503 || working(r, body)) && body && body.rebuilding) return rebuilding(body, r, url);
  if (!r || !r.ok) {  // offline, or the server's own failure: asked again, the page says the rest
    rebuild.timer = setTimeout(rebuildCheck, 5000);
    return;
  }
  rebuild.pending.delete(url);
  if (rebuild.pending.size) {
    rebuild.timer = setTimeout(rebuildCheck, 0);
    return;
  }
  // A getJSON still waiting on a "working" answer keeps the box (loadingDone ends it).
  const own = !rebuild.loading;
  const release = rebuild.release;
  if (own) {
    rebuild.el.remove();
    rebuild.el = null;
    document.body.classList.remove('rebuilding');
    rebuild.release = null;
  }
  try {
    await openChars();  // the roster again (a first upload's character is new), then the page
  } finally {
    if (own) release();
  }
}

// replaceChildren, minus the nulls left by conditional pieces.
function fill(el, ...kids) {
  el.replaceChildren();
  append(el, kids);
}
const fill_ = fill;

// A character Polestar doesn't track (only another addon or its WTF folder know
// it): every Polestar section says so, instead of "wait for the next run".
function untrackedNote(body) {
  const name = state.data ? state.data.header.name : 'This character';
  fill(body, h('p', { class: 'empty' }, h('strong', { text: 'Polestar doesn’t track ' + name + '.' }), ' ',
    'Tick Polestar and Polestar Recorder for this character in AddOns at character select, play, then /reload.'));
}

// An empty section says what to do next, never where its data comes from
// (owner, 2026-11-19: nobody needs to read that; /help/ and the docs have it).
const RECORDER_ON = 'Turn Polestar Recorder on (/psrec on in game), play, then /reload.';

// ------------------------------------------------------------ coverage

// What an answer stood on (wowstats/coverage.py): shown only where it
// changes what a number means. A count from the Recorder is a floor once it
// missed play, and "no deaths" stops meaning none.
function recorderGap(d) {
  const r = ((d && d.coverage) || {}).recorder;
  if (!r || r.state !== 'partial') return null;
  const gaps = r.gaps || [];
  if (!gaps.length) return `The Recorder is off now, so new deaths won’t show. ${r.fix}`;
  const off = gaps.reduce((a, g) => a + g.off_s, 0);
  const lv = gaps.map((g) => g.level).join(', ');
  return `The Recorder missed about ${dur(off)} of play (level${gaps.length > 1 ? 's' : ''} ${lv}): deaths from then aren’t counted.`;
}

// Battle.net's equipment read older than one refresh (2 h) and a bit, or
// shown from the last complete read after a failed one. The public view gets
// the state alone, judged when its bundle was built (wowstats/coverage.py
// public): a line that says neither when nor how long (owner, 2026-11-22).
function bnetStale(d) {
  const b = ((d && d.coverage) || {}).battlenet;
  if (typeof b === 'string') return b === 'partial' ? 'Equipment may be out of date.' : null;
  if (!b || !b.as_of) return null;
  const old = Date.now() - new Date(b.as_of).getTime() > 3 * 3600e3;
  return old || b.state === 'partial' ? `Equipment last read ${ago(b.as_of)}: what you wear now may differ.` : null;
}

function emptyNote(body, strong, rest) {
  if (state.data && state.data.header.polestar === false) return untrackedNote(body);
  fill(body, h('p', { class: 'empty' }, h('strong', { text: strong }), rest ? ' ' + rest : null));
}

// ------------------------------------------------------------ the block rules

// Three rules for every block (owner's call, 30 Nov 2026: "the UI is too
// busy"). Closed, a block shows one sentence and at most three numbers, with
// what to do; the rest opens with "Details". Sources, coverage and method sit
// in one closed line at the block's foot, never in a paragraph above the
// content. A status line sits under the title only when there is something
// to do about it. A block with nothing to do says it is an observation.
function headline(...kids) {
  return h('p', { class: 'headline' }, ...kids);
}
// [[value, label, sub?]], three at most: a fourth is a bug, not a layout.
function figures(list) {
  const xs = (list || []).filter(Boolean);
  if (xs.length > 3) console.error('figures: more than three numbers', xs);
  return xs.length ? h('dl', { class: 'figures' }, xs.slice(0, 3).map(([value, label, sub]) => h('div', {},
    h('dt', { text: label }), h('dd', {}, value, sub ? h('small', { text: sub }) : null)))) : null;
}
// What to do, one line. Without one, the block says it is an observation.
function doLine(...kids) {
  return h('p', { class: 'doline' }, h('span', { class: 'dotag', text: 'To do' }), ' ', ...kids);
}
function obsLine(text) {
  return h('p', { class: 'obsline', text: text || 'An observation: nothing to change from it.' });
}
// The block's own status (out of date, sources disagree): only when there
// is something to do about it.
function blockStatus(...kids) {
  return h('p', { class: 'bstatus', role: 'status' }, ...kids);
}
// The rest of the block, closed.
function more(...kids) {
  const body = kids.flat().filter(Boolean);
  return body.length ? h('details', { class: 'more' }, h('summary', { text: 'Details' }), h('div', { class: 'morebody' }, body)) : null;
}
// Sources, coverage and method: one closed line at the foot.
function sourcesLine(...kids) {
  const body = kids.flat().filter(Boolean).map((k) => (typeof k === 'string' ? h('p', { text: k }) : k));
  return body.length ? h('details', { class: 'srcs' }, h('summary', { text: 'Sources and method' }), h('div', { class: 'srcbody' }, body)) : null;
}

// ------------------------------------------------------------ charts

// One kit for every chart on the page (owner, 1 Dec 2026: "a lot of text
// without real meaning, and tables look ugly"). Inline SVG drawn at the
// width the chart gets, from numbers the server computed: the page places
// and formats them, it never decides one. Hairline grid, thin marks with a
// 4px rounded data end, a tooltip on hover and keyboard focus, and a table
// twin for screen readers. Colours are base.css's --c1 (yours), --c2 (the
// cool side) and --c3 (the warm side), chosen by a category the server
// named (a pace tone), never by a cut-off here; a number or a label always
// sits beside a colour.
const TONE = { good: 'c2', mid: 'c1', bad: 'c3' };
// Draws `draw(width)` into `host` once it has a width, again when the width
// moves by more than 8 px (a hidden tab is 0 wide: it draws when shown).
function sized(host, draw) {
  host._draw = draw;
  host._w = 0;
  const run = () => {
    const w = Math.round(host.clientWidth);
    if (!w || (host._w && Math.abs(host._w - w) <= 8)) return;
    host._w = w;
    fill(host, host._draw(w));
  };
  if (!host._ro && window.ResizeObserver) {
    host._ro = new ResizeObserver(run);
    host._ro.observe(host);
  }
  requestAnimationFrame(run);
  return host;
}
function chartHost(cls, draw) { return sized(h('div', { class: 'chart ' + (cls || '') }), draw); }
// A column with its 4 px rounded end away from the baseline (up or down).
function colPath(x, w, base, top) {
  const up = top <= base;
  const r = Math.min(4, Math.abs(base - top) / 2, w / 2);
  if (Math.abs(base - top) < 0.5) return '';
  return up
    ? `M${x} ${base}V${top + r}Q${x} ${top} ${x + r} ${top}H${x + w - r}Q${x + w} ${top} ${x + w} ${top + r}V${base}Z`
    : `M${x} ${base}V${top - r}Q${x} ${top} ${x + r} ${top}H${x + w - r}Q${x + w} ${top} ${x + w} ${top - r}V${base}Z`;
}
// A bar from the left, its 4 px rounded end on the right.
function barPath(x0, x1, y, hgt) {
  const r = Math.min(4, (x1 - x0) / 2, hgt / 2);
  if (x1 - x0 < 0.5) return '';
  return `M${x0} ${y}H${x1 - r}Q${x1} ${y} ${x1} ${y + r}V${y + hgt - r}Q${x1} ${y + hgt} ${x1 - r} ${y + hgt}H${x0}Z`;
}
// The plot with its tooltip: bind(mark, lines, x) shows `lines` (the value
// first, strong) above the mark on hover and focus.
function plot(svg, W) {
  const tip = h('div', { class: 'ctip', hidden: true, role: 'status' });
  const wrap = h('div', { class: 'cplot' }, svg, tip);
  const bind = (mark, lines, cx) => {
    mark.setAttribute('tabindex', '0');
    const show = () => {
      tip.hidden = false;
      fill(tip, lines.filter(Boolean).map((l, i) => h(i ? 'span' : 'b', { text: l })));
      tip.style.left = `${(Math.min(Math.max(cx, 70), W - 70) / W) * 100}%`;
      mark.classList.add('on');
    };
    const hide = () => { tip.hidden = true; mark.classList.remove('on'); };
    for (const ev of ['pointerenter', 'focus']) mark.addEventListener(ev, show);
    for (const ev of ['pointerleave', 'blur']) mark.addEventListener(ev, hide);
  };
  return { wrap, bind };
}
function svgOf(W, H, label) {
  return s('svg', { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: 'img', 'aria-label': label });
}
// The table twin of a chart, for screen readers.
function twin(caption, head, rows) {
  // In a hidden box: a table lays out at its content's width whatever its own.
  return h('div', { class: 'sr' }, h('table', {}, h('caption', { text: caption }),
    h('thead', {}, h('tr', {}, head.map((t) => h('th', { text: t })))),
    h('tbody', {}, rows.map((r) => h('tr', {}, r.map((v) => h('td', { text: v ?? '' })))))));
}
// Round ticks for 0..max: about `n` of them.
function ticks(max, n, steps) {
  const st = (steps || [1, 2, 5, 10, 20, 25, 50, 100, 200, 500, 1000, 2000, 5000, 10000]).find((x) => max / x <= n) || max;
  const out = [];
  for (let v = 0; v <= max + 1e-9; v += st) out.push(v);
  if (out[out.length - 1] < max) out.push(out[out.length - 1] + st);
  return out;
}
// The largest round value (1, 2 or 5 times a power of ten) not over v:
// an axis tick that reads as a number a player would say.
function roundBelow(v) {
  if (!(v > 0)) return 0;
  const p = 10 ** Math.floor(Math.log10(v));
  return [5, 2, 1].map((x) => x * p).find((x) => x <= v);
}
const HOUR_STEPS = [600, 1200, 1800, 3600, 7200, 10800, 14400, 21600, 43200];
const hoursTick = (v) => (v === 0 ? '0' : v < 3600 ? `${Math.round(v / 60)}m` : `${+(v / 3600).toFixed(1)}h`);
// A legend: [[class of the swatch, label]], a line key for a line mark.
function legend(items) {
  return h('ul', { class: 'clegend' }, items.filter(Boolean).map(([k, t]) => h('li', {}, h('i', { class: 'sw ' + k }), t)));
}
// A meter: a share of a whole on a same-hue track, the figure beside it.
function meter(share, cls, label) {
  const pctv = share == null ? 0 : Math.max(0, Math.min(1, share)) * 100;
  return h('span', { class: 'meter ' + (cls || ''), role: 'img', 'aria-label': label || `${Math.round(pctv)}%` },
    h('i', { 'width%': pctv }));
}

// ------------------------------------------------------------ missing data

// What this character's pages can't show yet because a source is missing
// (the full view's `missing`, from steps.json's one list): one line at the
// top of each section it empties or thins, with the fix and the addon's
// link; none once the data is there. Sections redraw themselves (every
// minute, the async loaders), so the lines are put back after each change.
const MISSING_AT = { advice: '#advice', moves: '#home .ovmoves' };
const missingTarget = (sec) => document.querySelector(MISSING_AT[sec] || `#${sec}`);

function missingLine(m) {
  // The fix names its addons ("Add Altoholic."): each name links to the addon's page.
  let rest = m.fix;
  const fix = [];
  for (;;) {
    const hits = (m.addons || []).filter((a) => a.url && rest.includes(a.name));
    if (!hits.length) break;
    const a = hits.reduce((x, y) => (rest.indexOf(y.name) < rest.indexOf(x.name) ? y : x));
    const i = rest.indexOf(a.name);
    fix.push(rest.slice(0, i), h('a', { href: a.url, target: '_blank', rel: 'noopener noreferrer', referrerpolicy: 'no-referrer', text: a.name }));
    rest = rest.slice(i + a.name.length);
  }
  fix.push(rest);
  return h('p', { class: 'missing', 'data-kind': m.id }, h('strong', { text: `Missing: ${m.what}.` }), ' ', fix);
}

function markMissing() {
  const list = (state.data && state.data.missing) || [];
  const want = new Map();
  for (const m of list) {
    for (const sec of m.sections || []) {
      const el = missingTarget(sec);
      if (el && !want.has(el)) want.set(el, m);  // once per section: the first kind that names it
    }
  }
  document.querySelectorAll('p.missing').forEach((p) => {
    const host = p.closest('[data-missing-host]');
    const m = host && want.get(host);
    if (!m || m.id !== p.dataset.kind) p.remove();
  });
  document.querySelectorAll('[data-missing-host]').forEach((el) => {
    if (!want.has(el)) { delete el.dataset.missingHost; el.classList.remove('has-missing'); }
  });
  for (const [el, m] of want) {
    el.dataset.missingHost = '';
    el.classList.toggle('has-missing', !m.partial);  // an emptied section: the line replaces its own empty note
    if (el.querySelector(`p.missing[data-kind="${m.id}"]`)) continue;
    const head = el.querySelector('h2, h3');
    const line = missingLine(m);
    if (head) head.after(line); else el.prepend(line);
  }
}
// Put back in the observer's own callback, which runs as soon as the
// redrawing script ends: one frame later (requestAnimationFrame until
// 0.7.0), anything that ran in between, a click, a reader, the release
// gate's tests, found the section without its line. Its own changes call
// it once more, with nothing left to do.
new MutationObserver(markMissing).observe(document.body, { childList: true, subtree: true });

// ------------------------------------------------------------ hero

// The class colours every WoW add-on uses (RAID_CLASS_COLORS).
const CLASS_COLOURS = {
  warrior: '#C69B6D', paladin: '#F48CBA', hunter: '#AAD372', rogue: '#FFF468', priest: '#FFFFFF',
  shaman: '#0070DD', mage: '#3FC7EB', warlock: '#8788EE', druid: '#FF7C0A', 'death knight': '#C41E3A',
};
const classColour = (c) => (c ? CLASS_COLOURS[String(c).toLowerCase()] || null : null);

// A heater shield drawn here, not any game emblem: blue with a chevron and a
// star for the Alliance, red with a saltire for the Horde, plain stone else.
function crest(faction) {
  const f = String(faction || '').toLowerCase();
  const field = f === 'alliance' ? ['#2A5BA8', '#132C57'] : f === 'horde' ? ['#A82A1E', '#4E0E09'] : ['#5A4B3A', '#2A2118'];
  const id = 'cf' + Math.random().toString(36).slice(2, 8);
  const outer = 'M6 6H68V40C68 62 52 76 37 84C22 76 6 62 6 40Z';
  const inner = 'M12 12H62V40C62 58 49 70 37 77C25 70 12 58 12 40Z';
  const gold = '#E2B957';
  const charge = f === 'alliance'
    ? [s('path', { d: 'M20 62L37 45L54 62', fill: 'none', stroke: gold, 'stroke-width': 6, 'stroke-linejoin': 'miter' }),
      s('path', { d: 'M37 17L40 26L49 29L40 32L37 41L34 32L25 29L34 26Z', fill: gold })]
    : f === 'horde'
      ? [s('path', { d: 'M22 22L52 64M52 22L22 64', stroke: gold, 'stroke-width': 6, 'stroke-linecap': 'square' }),
        s('circle', { cx: 37, cy: 43, r: 6, fill: '#4E0E09', stroke: gold, 'stroke-width': 2.5 })]
      : [s('path', { d: 'M37 24L41 37L54 41L41 45L37 58L33 45L20 41L33 37Z', fill: gold })];
  return s('svg', { class: 'crest', viewBox: '0 0 74 88', role: 'img', 'aria-label': faction ? `${faction} crest` : 'Crest' },
    s('defs', {}, s('linearGradient', { id, x1: 0, y1: 0, x2: 0, y2: 1 },
      s('stop', { offset: 0, 'stop-color': field[0] }), s('stop', { offset: 1, 'stop-color': field[1] }))),
    s('path', { d: outer, fill: '#120D09', stroke: '#000', 'stroke-width': 2 }),
    s('path', { d: outer, fill: 'none', stroke: gold, 'stroke-width': 2.5, transform: 'translate(37 45) scale(.94) translate(-37 -45)' }),
    s('path', { d: inner, fill: `url(#${id})`, stroke: '#7A5A22', 'stroke-width': 1.5 }),
    charge,
    s('path', { d: 'M14 14H60V24C46 20 28 20 14 24Z', fill: '#fff', opacity: 0.08 }));
}

// The public card's numbers: time played, item level, and the climb against
// Polestar's route over the finished levels it has a time for.
function routeTotals(d) {
  const lv = (d.levels || []).filter((l) => !l.partial && l.route_s && l.seconds);
  return { n: lv.length, played: lv.reduce((a, b) => a + b.seconds, 0), route: lv.reduce((a, b) => a + b.route_s, 0) };
}
function publicFacts(d) {
  const hd = d.header;
  const played = hd.played_total_s || hd.played_s;
  const r = routeTotals(d);
  const ilvl = d.gear && d.gear.item_level;
  return h('dl', { class: 'facts three' },
    h('div', {}, h('dt', { text: 'Played' }), h('dd', {}, played ? dur(played) : 'not yet',
      h('span', { class: 'sub', text: hd.played_total_s ? 'since level 1' : hd.played_s ? `since level ${hd.first_level}` : 'no split yet' }))),
    h('div', {}, h('dt', { text: 'Item level' }), h('dd', {}, ilvl ? ilvl.toFixed(1) : 'not yet',
      h('span', { class: 'sub', text: ilvl ? 'average of what it wears' : 'no equipment saved' }))),
    h('div', {}, h('dt', { text: 'Against the route' }), h('dd', {}, r.n ? `${(r.played / r.route).toFixed(1)}×` : 'not yet',
      h('span', { class: 'sub', text: r.n ? `Polestar’s time, over ${r.n} level${r.n === 1 ? '' : 's'}` : 'needs a finished level' }))));
}

function renderHero(d, hero = $('#hero')) {
  const hd = d.header;
  const pct = hd.xp_max > 0 && hd.xp != null ? Math.max(0, Math.min(1, hd.xp / hd.xp_max)) : null;
  const rested = hd.rested_xp && pct !== null ? Math.min(hd.rested_xp, hd.xp_max - (hd.xp || 0)) : 0;
  const colour = classColour(hd.class);
  if (colour) hero.style.setProperty('--class', colour); else hero.style.removeProperty('--class');

  // The one title line (views.card_title): class, dominant tree and split,
  // what the gear is levelling for; the class alone without talents.
  const cls = (talentsExpired(d) ? '' : hd.title) || hd.class || '';
  const where = [];
  if (hd.zone) where.push(hd.zone);
  if (hd.seen) where.push(`${when(hd.seen)} (${ago(hd.seen)})`);

  const fill = h('i', { class: 'fill' });
  const rest = rested > 0 ? h('i', { class: 'rest' }) : null;
  const bar = h('div', {
    class: 'xpbar' + (rested > 0 ? ' rested' : ''), role: 'progressbar', 'aria-label': 'Experience this level',
    'aria-valuemin': 0, 'aria-valuemax': hd.xp_max || 0, 'aria-valuenow': hd.xp || 0,
  }, rest, fill, h('i', { class: 'ticks' }));

  const facts = PUBLIC ? publicFacts(d) : h('dl', { class: 'facts' + ('money_copper' in hd ? '' : ' three') },
    'money_copper' in hd ? h('div', { title: hd.money_at ? `Saved by the game at logout, ${when(hd.money_at)}` : '' },
      h('dt', { text: 'Gold' }), h('dd', {}, coins(hd.money_copper))) : null,
    h('div', {}, h('dt', { text: 'In this level' }),
      h('dd', {}, hd.time_in_level_s !== null ? dur(hd.time_in_level_s) : 'not yet',
        h('span', { class: 'sub', text: hd.time_in_level_s !== null ? 'played, offline time not counted' : 'no split for this level yet' }))),
    h('div', {}, h('dt', { text: 'Pace' }),
      hd.pace_level ? h('dd', {}, dur(hd.pace_level.leveling_s), ...paceLevel(hd.pace_level)) :
      h('dd', {}, hd.avg_level_s ? dur(hd.avg_level_s) : 'not yet',
        h('span', { class: 'sub', text: hd.avg_level_s ? (hd.avg_levels > 1 ? `a level, over the last ${hd.avg_levels}` : 'for the one finished level') : 'needs a finished level' }))),
    !hd.at_level_cap && h('div', {}, h('dt', { text: 'Next level' }),
      h('dd', {}, hd.eta_s ? 'in ' + dur(hd.eta_s) : 'not yet',
        h('span', { class: 'sub', text: hd.xp_per_hour ? `at ${fmtK(hd.xp_per_hour)} XP an hour${hd.pace_level ? ' leveling' : ''}` : 'needs XP and a pace' }))));

  fill_(hero,
    h('div', { class: 'ident' },
      crest(hd.faction),
      h('div', { class: 'who' },
        h('h1', { text: hd.name, title: hd.full_name || hd.name }),
        h('p', { class: 'line' }, hd.race ? `${hd.race} ` : '', cls ? h('b', { text: cls }) : null,
          !hd.race && !cls && hd.polestar !== false ? 'Race and class unknown yet' : null),
        !hd.race && !cls && hd.polestar === false ? h('p', { class: 'where', text:
          'Only its WTF folder knows this character. Log in once with Polestar enabled, then log out or /reload: race, class and gold fill in.' }) : null,
        hd.guild ? h('p', { class: 'guild', text: `<${hd.guild}>` }) : null,
        where.length ? h('p', { class: 'where', text: where.join(', ') + (hd.resting ? '. Logged out resting.' : '') }) : null),
      h('p', { class: 'lvring', 'aria-label': `Level ${hd.level ?? 'unknown'}` },
        h('b', { text: hd.level ?? '?' }), h('small', { text: 'Level' }))),
    hd.at_level_cap ? h('p', { class: 'xpline', text: 'Level cap reached' }) : h('div', { class: 'xpwrap' }, pct !== null ? bar : null,
      h('div', { class: 'xpline' },
        h('span', {}, pct !== null ? [h('strong', { text: fmtNum(hd.xp) }), ` / ${fmtNum(hd.xp_max)} XP`] : 'No XP reading yet',
          rested > 0 ? h('span', { class: 'restnote', text: `, ${fmtNum(hd.rested_xp)} rested` }) : null),
        h('span', { text: pct !== null ? `${Math.floor(pct * 100)}% of level ${hd.level}` : '' }))),
    facts);

  // The one moment of motion: the bar fills, then the rested run beyond it.
  const w = pct === null ? 0 : pct * 100;
  const rw = pct === null || !rest ? 0 : Math.min(100, w + (rested / hd.xp_max) * 100);
  const set = () => { fill.style.width = w + '%'; if (rest) rest.style.width = rw + '%'; };
  if (reduceMotion) set(); else requestAnimationFrame(() => requestAnimationFrame(set));
  if (rest) rest.title = `${fmtNum(hd.rested_xp)} rested XP: kills give double until it runs out`;
}

// ------------------------------------------------------------ gear

// Small glyphs per slot, drawn for this page (24x24, stroked in the
// item's quality colour): an empty slot, and the fallback while (or when)
// an item has no icon. The icons themselves are the game's (web/items.js).
const SLOT_GLYPH = { 1: 'head', 2: 'neck', 3: 'shoulder', 4: 'shirt', 5: 'chest', 6: 'waist', 7: 'legs', 8: 'feet',
  9: 'wrist', 10: 'hands', 11: 'finger', 12: 'finger', 13: 'trinket', 14: 'trinket', 15: 'back', 16: 'main', 17: 'off',
  18: 'ranged', 19: 'tabard' };
const SLOT_NAME = { 1: 'Head', 2: 'Neck', 3: 'Shoulder', 4: 'Shirt', 5: 'Chest', 6: 'Waist', 7: 'Legs', 8: 'Feet',
  9: 'Wrist', 10: 'Hands', 11: 'Finger', 12: 'Finger', 13: 'Trinket', 14: 'Trinket', 15: 'Back', 16: 'Main hand',
  17: 'Off hand', 18: 'Ranged', 19: 'Tabard' };
const QUALITY = ['Poor', 'Common', 'Uncommon', 'Rare', 'Epic', 'Legendary'];

function glyph(name) {
  return s('svg', { viewBox: '0 0 24 24', 'aria-hidden': 'true', fill: 'none', stroke: 'currentColor',
    'stroke-width': 1.6, 'stroke-linejoin': 'round', 'stroke-linecap': 'round' }, s('path', { d: window.wowGlyphPaths[name] }));
}

// One equipment slot: the item's icon (56 px, the game's) in a dark frame
// with its quality's border and the in-game tooltip on hover, tap or Enter.
function slotRow(slot, item) {
  const q = item && item.quality !== null && item.quality !== undefined ? Math.max(0, Math.min(5, item.quality)) : null;
  const meta = [SLOT_NAME[slot]];
  if (item && item.item_level) meta.push(`item level ${item.item_level}`);
  if (item && item.enchant) meta.push(item.enchant);
  if (!item) {
    return h('li', { class: 'slot empty', title: `${SLOT_NAME[slot]}: nothing equipped`, 'data-slot': slot },
      h('span', { class: 'ifr large' }, glyph(SLOT_GLYPH[slot])),
      h('span', { class: 'ilabel' }, h('span', { class: 'iname', text: 'Empty' }), h('span', { class: 'imeta', text: meta.join(', ') })));
  }
  return h('li', { class: 'slot' + (q !== null ? ` q${q}` : '') + (item.enchant_id > 0 ? ' enchanted' : ''), 'data-slot': slot },
    window.wowItem(item, { size: 'large', glyph: glyph(SLOT_GLYPH[slot]), cls: 'slotitm', sub: meta.join(', ') }));
}

// An item anywhere else (lists, advice, dungeons, moves, loot, snapshots):
// the 36 px icon and its name, the same tooltip, and the item's BiS badge
// (badgeFor) on the icon whenever its answer carries one.
function itemChip(i, opts) {
  const chip = window.wowItem(i, { size: 'medium', ...(opts || {}) });
  const b = badgeFor(i);
  const frame = chip.querySelector('.ifr');
  if (b && frame) {
    frame.append(h('span', { class: 'ibis' + (b.tier ? ' t-' + b.tier : ''), text: b.short, 'aria-hidden': 'true' }));
    chip.setAttribute('aria-label', `${chip.getAttribute('aria-label')}, ${b.label}`);
  }
  return chip;
}

// A plain standing figure for the middle of the paperdoll.
function figure() {
  return s('svg', { class: 'figure', viewBox: '0 0 120 230', 'aria-hidden': 'true' },
    s('defs', {}, s('linearGradient', { id: 'fig', x1: 0, y1: 0, x2: 0, y2: 1 },
      s('stop', { offset: 0, 'stop-color': '#4A3B2C' }), s('stop', { offset: 1, 'stop-color': '#1E1610' }))),
    s('g', { fill: 'url(#fig)', stroke: '#8A6A34', 'stroke-width': 1.2, 'stroke-linejoin': 'round' },
      s('circle', { cx: 60, cy: 32, r: 17 }),
      s('path', { d: 'M52 49h16l2 9H50z' }),
      s('path', { d: 'M28 70c6-10 18-14 32-14s26 4 32 14l-6 66c-8 4-17 6-26 6s-18-2-26-6z' }),
      s('path', { d: 'M28 72l-10 62 8 4 10-50z M92 72l10 62-8 4-10-50z' }),
      s('path', { d: 'M38 140l-6 74h22l6-60 6 60h22l-6-74c-7 3-15 4-22 4s-15-1-22-4z' })),
    s('path', { d: 'M40 88c12 5 28 5 40 0', fill: 'none', stroke: '#C99A3B', 'stroke-width': 1, opacity: 0.5 }));
}

window.wowFigure = figure;

// An image the server or the bundle holds: the live server's /<rel>, or the
// bundle's data/<rel> (sealed in /zogzog/, shown as a data: URL: the CSP's
// img-src).
async function bundleImage(rel, mime) {
  if (!STATIC) return '/' + rel;
  const path = 'data/' + rel;
  if (!SEALED) return path;
  let bytes;
  try { bytes = await fetchSealed(path); } catch (e) { return null; }
  let bin = '';
  for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  return `data:${mime};base64,` + btoa(bin);
}
// The character's picture (wowstats/armory.py): our renderer's still of the
// same 3D model the toggle shows, /render/<char>.webp live,
// data/render/<char>.webp in a bundle. Never Blizzard's armory render: it
// once showed a stranger in the character's place. None, or not drawn yet:
// the silhouette and the 3D toggle.
function renderSrc(char) {
  return bundleImage(`render/${encodeURIComponent(char)}.webp`, 'image/webp');
}
// The still is a landscape canvas with the character in a box in its
// middle (as Battle.net's renders were, 0.3.0): scaled to fit a portrait
// stage it came out ~100 px tall at the bottom. So the character's own
// box (the opaque pixels, read once from a small copy on a canvas) is framed
// like the 3D viewer frames its model: about half the stage high, centred,
// feet a little above the toggle (app.css .still.framed), never past one
// image pixel per CSS pixel. A canvas that can't be read keeps the old fit.
function opaqueBox(img) {
  const w = 200;
  const hgt = Math.max(1, Math.round((img.naturalHeight / img.naturalWidth) * w));
  const c = document.createElement('canvas');
  c.width = w; c.height = hgt;
  const cx = c.getContext('2d', { willReadFrequently: true });
  cx.drawImage(img, 0, 0, w, hgt);
  const px = cx.getImageData(0, 0, w, hgt).data;
  let x0 = w, y0 = hgt, x1 = -1, y1 = -1;
  for (let y = 0; y < hgt; y++) {
    for (let x = 0; x < w; x++) {
      if (px[(y * w + x) * 4 + 3] > 16) {
        if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y;
      }
    }
  }
  if (x1 < 0) return null;
  return { x0: x0 / w, x1: (x1 + 1) / w, y0: y0 / hgt, y1: (y1 + 1) / hgt };
}
function frameRender(box, img) {
  let b = null;
  try { b = opaqueBox(img); } catch (e) { b = null; }  // a tainted canvas: the plain fit
  if (!b || b.y1 - b.y0 < 0.05) return;
  const st = box.style;
  st.setProperty('--bw', (b.x1 - b.x0).toFixed(4));
  st.setProperty('--bh', (b.y1 - b.y0).toFixed(4));
  st.setProperty('--bcx', ((b.x0 + b.x1) / 2).toFixed(4));
  st.setProperty('--bb', b.y1.toFixed(4));
  st.setProperty('--ar', (img.naturalWidth / img.naturalHeight).toFixed(4));
  st.setProperty('--nh', `${img.naturalHeight}px`);
  box.classList.add('framed');
}
function still(char, g) {
  const box = h('div', { class: 'still' }, figure());
  const r = g && g.render;
  if (r && r.pending) {
    box.classList.add('pending');
    const text = window.wowPastLevel ? 'Picture on its way. View it in 3D meanwhile.' : 'Picture on its way.';
    box.append(h('p', { class: 'stillnote', text }));
  } else if (r && r.ext === 'webp') {
    renderSrc(char).then((src) => {
      if (!src) return;
      const img = h('img', { class: 'render', alt: `${char.replace(/-.*$/, '')}, as the 3D view shows them`, src, decoding: 'async' });
      img.addEventListener('load', () => { frameRender(box, img); box.replaceChildren(img); box.classList.add('has-render'); });
    }).catch(() => {});
  }
  return box;
}

// A past level's picture (wowstats/pictures.py): the bundle's
// data/picture/<char>/<level>.webp, framed like the paperdoll's still, drawn
// into `box` (the stage's .still, kept from level to level: the 3D script's
// wowPastLevel). Not drawn yet: the silhouette, and the 3D toggle under it.
function levelStill(box, char, level, pic) {
  const want = `${char}|${level}`;
  box.dataset.want = want;
  box.className = 'still';
  box.removeAttribute('style');
  box.replaceChildren(figure());
  if (!pic || !pic.ext) {
    box.classList.add('pending');
    box.append(h('p', { class: 'stillnote', text: 'Picture on its way. View it in 3D meanwhile.' }));
    return box;
  }
  bundleImage(`picture/${encodeURIComponent(char)}/${level}.${pic.ext}`, 'image/webp').then((src) => {
    if (!src || box.dataset.want !== want) return;
    const img = h('img', { class: 'render', alt: `${char.replace(/-.*$/, '')} at level ${level}`, src, decoding: 'async' });
    img.addEventListener('load', () => {
      if (box.dataset.want !== want) return;
      frameRender(box, img);
      box.replaceChildren(img);
      box.classList.add('has-render');
    });
  }).catch(() => {});
  return box;
}
window.wowLevelStill = levelStill;

// Tells whoever listens that the equipment panel was drawn (or hidden).
function gearDrawn(gear) {
  document.dispatchEvent(new CustomEvent('wow:gear', { detail: { char: state.char, gear } }));
}

// "Georgio Bolero, Stormwind City 53, 81": the trainer the next rank is trained at.
function trainerAt(t) {
  if (!t) return '';
  const spot = t.x != null ? ` ${Math.round(t.x)}, ${Math.round(t.y)}` : '';
  return `${t.name}${t.zone ? `, ${t.zone}${spot}` : ''}`;
}

function renderProfessions(d) {
  // One line per profession (owner, 9 Dec: not a wall of lines): the next step, its cost, where to train;
  // the hard-to-reach trainer in red; the crafts, the cost's parts and the known recipes folded under it.
  let unscanned = false;
  const profs = (d.gear?.professions || []).map((p) => {
    const max = p.max_rank;
    const goal = p.next_rank;
    const craft = p.next_craft;
    const recipes = p.known_recipes;
    const train = p.train_next;
    // To the next rank (App.craft_next: the MCP professions answer's route, the same prepared answer): what to
    // craft and its cost, materials bought or crafted with the bags and bank counted first.
    const next = (d.craft_next || []).find((c) => c.profession === p.name);
    const inferred = p.max_rank_from === 'tiers';
    if (p.recipes_unscanned) unscanned = true;
    const step = next && next.crafts.length ? `${next.crafts[0].count} × ${next.crafts[0].craft}${next.crafts.length > 1 ? ` +${next.crafts.length - 1}` : ''}`
      : craft ? `${craft.crafts} × ${craft.name}${craft.known === false ? ' (learn it first)' : ''}` : null;
    const to = next ? next.to : craft ? craft.to : null;
    const rank = goal ? `${inferred ? 'if this cap is current, ' : ''}${goal.name} at ${goal.need_skill}${goal.need_level ? `, level ${goal.need_level}` : ''}`
      : train ? `${train.name} (${train.cap})` : null;
    const line = [
      to != null ? h('span', {}, `To ${to}: `, next ? h('b', { text: next.total_copper != null ? priceText(next.total_copper) + (next.unpriced && next.unpriced.length ? ' + unpriced' : '') : 'cost unknown' }) : null,
        step ? `${next ? ' · ' : ''}${step}` : null) : null,
      rank ? h('span', { class: 'sub', text: `train ${rank}${train ? ` · ${trainerAt(train.trainer)}` : ''}` }) : null,
    ].filter(Boolean).flatMap((x, i) => (i ? [' · ', x] : [x]));
    const fold = [
      next && h('ol', { class: 'craft-steps' }, next.crafts.map((c) => h('li', {
        text: `${c.count} × ${c.craft} (${c.skill_from}–${c.skill_to})` + (c.materials_copper != null ? ` · ${priceText(c.materials_copper)}` : '')
          + (c.known === false ? ' · learn it first' : '') }))),
      next && h('p', { class: 'sub', text: [next.mats_copper ? `materials ${priceText(next.mats_copper)}` : null,
        next.recipes_copper ? `recipes ${priceText(next.recipes_copper)}` : null,
        next.training_copper ? `training ${priceText(next.training_copper)}` : null,
        next.unpriced && next.unpriced.length ? noPrice(next.unpriced) : null, 'your bags and bank count first'].filter(Boolean).join(' · ') }),
      Array.isArray(recipes) && (recipes.length ? h('ul', { class: 'recipe-book', 'aria-label': `Known recipes (${recipes.length})` },
        recipes.map((name) => h('li', { text: name }))) : h('p', { class: 'sub', text: 'No recipes in the saved book.' })),
    ].filter(Boolean);
    const seen = p.last_skill?.at && p.last_skill.rank > 0 ? `Last skill reading ${p.last_skill.rank} on ${day(p.last_skill.at)}` : null;
    return h('li', { class: 'prof' },
      h('strong', { class: 'pn', text: p.name }),
      h('span', { class: 'pr', title: seen, text: max ? `${p.rank ?? '?'} / ${max}${inferred ? ' (inferred cap)' : ''}` : String(p.rank ?? '?') }),
      max && p.rank != null ? h('span', { class: 'track', role: 'img', title: seen, 'aria-label': `${p.name} ${p.rank} of ${max}` },
        h('i', { 'width%': Math.min(100, p.rank / max * 100) })) : null,
      line.length ? (fold.length ? h('details', { class: 'prof-detail' }, h('summary', {}, ...line), ...fold)
        : h('p', { class: 'prof-detail' }, ...line)) : null,
      // Where to train (wowstats.trainers.train_next, the professions tool's own): said plainly when the only
      // trainer is hard to reach (Annora inside Uldaman, a hostile town, another continent).
      train && train.hard && h('p', { class: 'prof-detail warn', text: train.say }));
  });
  fill($('#professions'), h('h2', { class: 'rule-title', text: 'Professions' }),
    profs.length ? h('ul', { class: 'profs', 'aria-label': 'Professions' }, profs)
      : h('p', { class: 'empty', text: 'No professions saved for this character yet.' }),
    unscanned ? h('p', { class: 'cnote', text: 'Open each profession in game with Altoholic enabled, then /reload: its known recipes join the card.' }) : null);
}

// The Favor gear plan (wowstats/favorplan.py, in the gear advice): the
// Merchant's Favor patterns to buy for gear, a bar for the standing and one
// for the Favor, the two ways to pay, then the steps in order. Owner,
// 2026-12-08: "I can craft a lot of BiS using the merchant favor".
// A missing price is named, never only counted (owner, 2026-12-08): four, then "+N more".
function noPrice(names, most = 4) {
  const more = names.length - most;
  return 'no price: ' + names.slice(0, most).join(', ') + (more > 0 ? ` +${more} more` : '');
}

function favorBar(label, now, max, ticks, right, why) {
  const pct = (v) => Math.max(0, Math.min(100, max ? v / max * 100 : 0));
  return h('div', { class: 'fp-bar' },
    h('span', { class: 'fp-l', text: label }), h('span', { class: 'fp-r', text: right, title: why || null }),
    h('span', { class: 'fp-track', role: 'img', 'aria-label': `${label}: ${right}` },
      h('i', { class: 'fp-fill', 'width%': pct(now) }),
      ticks.map((t) => h('b', { class: 'fp-tick', 'left%': pct(t.at), title: t.title }))),
    h('span', { class: 'fp-marks' }, ticks.map((t) => h('small', { 'left%': pct(t.at), text: t.label }))));
}

function renderFavorPlan(a) {
  const box = $('#favor-plan');
  if (!box) return;
  const p = a && a.available && a.favor_plan;
  box.hidden = !p;
  if (!p) { box.replaceChildren(); return; }
  const top = p.milestones.length ? p.milestones[p.milestones.length - 1] : null;
  const repMax = top ? top.rep_at : 0;
  const short = (x) => (x.standing_words || '').replace(' (the vendor shows which)', '').replace(' (from its price tier)', '').replace(' or ', '/');
  const bars = [
    top ? favorBar('Reputation', p.rep_now, repMax, p.milestones.map((m) => ({ at: m.rep_at, label: m.standing, title: `${m.standing} at ${fmtNum(m.rep_at)}` })),
      `${fmtNum(p.rep_now)} / ${fmtNum(repMax)}${p.rep_recorded ? '' : ' (not recorded)'}`) : null,
    // The game doesn't save the Favor you hold (favorplan.py favor_held): "180 to earn", never a
    // "0 / 180" that reads as a reading of 0.
    favorBar('Favor', p.favor_held || 0, p.favor_total, p.picks.map((x) => ({ at: x.favor_cumulative, label: x.item, title: `${x.pattern}: ${x.favor} Favor` })),
      p.favor_held == null ? `${fmtNum(p.favor_total)} to earn` : `${fmtNum(p.favor_held)} / ${fmtNum(p.favor_total)}`, p.favor_held_why),
  ];
  const r = p.routes;
  const tile = (head, big, small, list) => h('div', { class: 'fp-route' }, h('span', { class: 'fp-rh', text: head }),
    h('b', { text: big }), h('small', { text: small }), list && list.length ? h('small', { class: 'fp-buy', text: list.join(' · ') }) : null);
  const only = r.gold_only;
  const routes = h('div', { class: 'fp-routes' },
    tile('All bought', priceText(only.copper), [`${plural(only.crates, 'crate')}`,
      only.short_favor ? `${only.short_favor} Favor short` : null].filter(Boolean).join(' · '),
    only.fills.map((f) => `${fmtNum(f.buy)} ${f.material} (${f.price_from === 'vendor' ? 'vendor' : 'AH'})`)),
    tile('Free', '0g', r.free.gather_favor ? `gather for ${r.free.gather_favor} Favor` : 'what you hold covers it'));
  const steps = [];
  const fc = p.first_crate;
  if (!fc.done && (fc.rep || fc.favor)) {
    const f = fc.fill;
    steps.push([`First crate${f ? `: ${f.per_crate} ${f.material}${f.held ? ' (held)' : ` (${priceText(f.copper)})`}` : ''}`,
      `+${fmtNum(fc.rep)} rep, +${fc.favor} Favor`]);
  }
  for (const c of p.held_crates) steps.push([`${c.count} × ${c.crate.replace('Waylaid Crate: ', '')} crate: ${fmtNum(c.count * c.per_crate)} ${c.material} (held)`, `+${c.favor} Favor`]);
  for (const f of r.gold.fills) steps.push([`Buy ${fmtNum(f.buy)} ${f.material} (${priceText(f.copper)}), ${f.count} × ${f.crate.replace('Waylaid Crate: ', '')} crate`, `+${f.favor} Favor`]);
  // The writs (favorplan.py _writs): one-time quests since the 2026-12-08 hotfix, so a count and its gold, never
  // days. You're Hired! and Special Deliveries (once each) come first; a writ's rank isn't in the data: a range.
  const w = p.writs;
  for (const q of (w && w.chain) || []) {
    steps.push([`${q.quest}: ${q.asks}`, `+${fmtNum(q.rep)} rep, +${q.favor} Favor`, q.status]);
  }
  for (const x of (w && w.held) || []) {
    steps.push([h('span', {}, 'Hand in ', wh('item', x.writ_item, x.writ), ` (${x.have.replace('in your ', '')})`),
      x.rep ? `+${fmtNum(x.rep)} rep` : x.rep_range ? `+${x.rep_range[0]}–${x.rep_range[1]} rep` : '',
      [`${x.count} × ${x.item}` + (x.item_copper ? ` (${priceText(x.item_copper)})` : ''), x.npc && x.turn_in ? `${x.npc}, ${x.turn_in}` : x.turn_in].filter(Boolean).join(' · ')]);
  }
  if (w && w.rep && w.count != null && w.writs_rep !== 0) {
    const range = (lo, hi) => (lo && lo !== hi ? `${lo}–${hi}` : String(hi));
    const hon = p.if_honored;
    const cost = w.ah ? `cheapest ${w.ah.writs} on the AH ${priceText(w.ah.copper)} (writ + item)` + (w.ah.short ? `, ${w.ah.short} more not listed` : '') : w.ah_why;
    // Said plainly (owner, 9 Dec): how many writs, the standing and rep they reach, then the pattern whose tier
    // may ask Honored and the writs that would add.
    steps.push([`${range(w.count_min, w.count)} Craftsman's Writs → ${p.standing_needed} (${fmtNum(w.writs_rep ?? w.rep)} rep)`
      + (hon ? `; ${hon.item} may need Honored: ${range(hon.extra_writs_min, hon.extra_writs)} more writs` : ''),
      `+${fmtNum(w.writs_rep ?? w.rep)} rep → ${p.standing_needed}`,
      [w.source === 'measured' ? `your measured ${w.per_writ} rep a writ` : w.rank_why, cost,
        w.ah && w.ah.cheapest && w.ah.cheapest.length ? 'cheapest: ' + w.ah.cheapest.map((o) => `${o.writ.replace(/^Craftsman's Writ - /, '')} ${priceText(o.copper)}`
          + (o.rep ? ` (${priceText(Math.round(o.copper / o.rep))}/rep)` : '') + (o.turn_in ? `, ${o.turn_in}` : '') + (o.may_be_again ? ', done before: may be available again' : '')).join('; ') : null].filter(Boolean).join(' · '),
      w.travel_why]);
  }
  for (const x of p.picks) {
    const mats = [x.materials_copper ? `materials ${priceText(x.materials_copper)}` : null,
      x.unpriced.length ? noPrice(x.unpriced) : null].filter(Boolean).join(' · ');
    steps.push([h('span', {}, `${short(x)}: ${x.pattern.replace(/^(Pattern|Formula|Plans|Schematic|Recipe|Design): /, '')} pattern, ${x.favor} Favor → `,
      wh('item', x.item_id, x.item)), `+${x.gain} ${x.slot.toLowerCase()}`, mats, x.unpriced.join(', ')]);
  }
  fill(box, h('h2', { class: 'rule-title', text: 'Favor gear plan' }),
    h('p', { class: 'sub', text: `${plural(p.picks.length, 'pattern')} · ${fmtNum(p.favor_total)} Favor · ${p.standing_needed || 'no standing'} with ${p.camp.name}` }),
    h('div', { class: 'fp-bars' }, bars), routes,
    h('ol', { class: 'fp-steps' }, steps.map(([what, gain, sub, why], i) => h('li', {},
      h('span', { class: 'fp-n', text: String(i + 1), 'aria-hidden': 'true' }), h('span', { class: 'fp-what' }, what), h('span', { class: 'fp-gain', text: gain }),
      sub ? h('small', { text: sub, title: why || null }) : null))));
}

function renderTrackedUpgrades(d) {
  const box = $('#tracked-upgrades');
  if (!box) return;
  const g = d.gear || {};
  const wanted = (g.wanted || []).map((w) => {
    const q = w.quality ?? null;
    return h('li', {}, `${w.slot_name}: `, itemChip({ ...w, quality: q }), w.level ? ` at level ${w.level}` : '');
  });
  fill(box, wanted.length ? h('div', { class: 'block wanted' }, h('h2', { text: 'Tracked upgrades' }), h('ul', {}, wanted)) : null);
}

function renderGear(d) {
  const box = $('#gear');
  const g = d.gear;
  if (!g || (!(g.items || []).length && !(g.professions || []).length)) {
    // Every character gets the panel: empty, it says which addon fills it.
    box.hidden = false;
    // items_note (wowstats/views.py): when Battle.net's copy comes too.
    fill_(box, h('h2', { class: 'rule-title', text: 'Equipment' }),
      g && g.items_note
        ? h('p', { class: 'empty' }, g.items_note)
        : h('p', { class: 'empty' }, h('strong', { text: 'No equipment saved yet.' }), ' ',
          'Turn Altoholic on in AddOns, log in with ' + d.header.name + ', then /reload.'));
    gearDrawn(null);
    return;
  }
  box.hidden = false;
  // The 3D model open on the same sheet: a redraw for new data ("Show")
  // leaves the paperdoll as it is (rebuilding it would reload the viewer).
  const open3d = box.querySelector('.doll > .stage.in3d');
  if (open3d && open3d.dataset.char === d.char && open3d.dataset.at === String(g.at || '')) {
    if (state.advice && state.advice.char === d.char) renderAdvice(state.advice);
    if (PUBLIC) publicBadges(g);
    return;
  }
  const by = Object.fromEntries((g.items || []).map((i) => [i.slot, i]));
  const col = (slots, cls) => h('ul', { class: 'slots ' + cls }, slots.map((sl) => slotRow(sl, by[sl])));
  // One number, said plainly: the average item level of what is worn. The
  // armory's figure (every slot, an empty one 0) stood above it until
  // 2026-11-19, "23 item level" over "27.6 average": its empty slots are
  // already on the paperdoll (an empty slot), and Classic's armory
  // counts the off hand a two-hander leaves empty as 0, so it never reaches
  // the gear's level. It stays in the answer and the MCP; the page shows it
  // only when the sheet has no average.
  const armory = g.armory_item_level;
  const ilvl = g.item_level
    ? h('p', { class: 'ilvl' }, h('b', { text: g.item_level.toFixed(1) }), h('span', { text: 'item level' }),
      h('small', { text: 'average of the items you wear' }))
    : armory !== null && armory !== undefined
      ? h('p', { class: 'ilvl' }, h('b', { text: String(armory) }), h('span', { text: 'item level' }),
        h('small', { text: 'empty slots count as 0' }))
      : null;
  fill_(box,
    h('h2', { class: 'rule-title', text: 'Equipment' }),
    // The armory's paperdoll: the character in the middle (its render, or
    // the 3D model on its toggle), the slots around it.
    h('div', { class: 'doll' },
      h('div', { class: 'stage', 'data-char': d.char, 'data-at': String(g.at || '') }, still(d.char, g)),
      col([1, 2, 3, 15, 5, 4, 19, 9], 'left'),
      col([10, 6, 7, 8, 11, 12, 13, 14], 'right'),
      h('ul', { class: 'slots weapons' }, [16, 17, 18].map((sl) => slotRow(sl, by[sl])))),
    h('div', { class: 'dollfoot' },
      // Where the worn items come from when no addon sent any (Battle.net), or when they will.
      g.items_note ? h('p', { class: 'empty' }, g.items_note) : null,
      g.items_from === 'battle.net' && bnetStale(d) ? h('p', { class: 'sub covnote', text: bnetStale(d) }) : null,
      // Two addons' newest worn items differ on a slot (wowstats/gear.py items_differ): both, never one hidden.
      (g.items_differ || []).length ? h('p', { class: 'sub covnote gdiffer', text: 'The addons differ now: '
        + g.items_differ.map((x) => `${x.slot_name || 'slot ' + x.slot} (${x.values.map((v) => `${v.name} ${v.item || (v.item_id ? 'item ' + v.item_id : 'empty')}`).join(', ')})`).join('; ') + '.' }) : null,
      ilvl));
  gearDrawn(g);
  if (state.advice && state.advice.char === d.char) renderAdvice(state.advice);
  if (PUBLIC) publicBadges(g);
  twoHanded(box, by[16], by[17]);
}

// A two-hander takes the off hand too: the slot shows it greyed, as the
// game's character pane does, never "Empty". The answer says so
// (two_hand, from the server's item tables: wowstats/views.py
// mark_two_hander); the item's card ("Two-Hand") stays the fallback for
// a main hand those tables don't have.
function twoHanded(box, main, off) {
  if (!main || off) return;
  const doll = box.querySelector('.doll');
  const draw = () => {
    if (!doll.isConnected) return;
    const li = doll.querySelector('.weapons .slot[data-slot="17"]');
    if (!li || !li.classList.contains('empty')) return;
    const q = main.quality !== null && main.quality !== undefined ? Math.max(0, Math.min(5, main.quality)) : null;
    li.replaceWith(h('li', { class: 'slot twohand' + (q !== null ? ` q${q}` : ''), 'data-slot': 17 },
      window.wowItem({ ...main, enchant: null, enchant_id: 0 },
        { size: 'large', glyph: glyph(SLOT_GLYPH[17]), cls: 'slotitm', sub: 'Off hand, held by the two-hander' })));
  };
  if (main.two_hand) { draw(); return; }
  if (window.wowCard) window.wowCard(main.item_id).then((c) => { if (c && c.s === 'Two-Hand') draw(); });
}

// The public view's doll badges: the character answer carries each worn
// slot's standing (gear.standing: rank, percent, label; wowstats/redact.py)
// and no advice, so there is no comparison to open.
function publicBadges(g) {
  dollBadges((g.standing || []).map((st) => ({ slot: st.slot, standing: st })), null, null, g.badges);
}

// ------------------------------------------------------------ talents and Legacy points

// The card's talents (wowstats/talents.py): Forever's talent frame for the
// class, filled in from Battle.net's API (its daily read), the spec and
// points per tree, and the Legacy points the log proves. Icons come through window.wowIcon when the page has it; a public
// bundle also holds them at data/icon/<size>/<name>.png.

async function talentIcon(name) {
  if (!name) return null;
  if (window.wowIcon) {
    try { return await window.wowIcon(name, 'medium'); } catch (e) { return null; }
  }
  const rel = `data/icon/medium/${encodeURIComponent(name)}.png`;
  if (STATIC && !SEALED) return rel;
  if (SEALED) {  // sealed like the answers: decrypted here, shown as a data: URL (the CSP's img-src)
    try {
      const bytes = await fetchSealed(rel);
      let bin = '';
      for (const b of bytes) bin += String.fromCharCode(b);
      const type = bytes[0] === 0x89 && bytes[1] === 0x50 ? 'image/png' : 'image/jpeg';  // the demo's are JPEGs
      return `data:${type};base64,` + btoa(bin);
    } catch (e) { return null; }
  }
  return null;  // the live view's strict CSP: no outside images without wowIcon
}

function talentTip(n) {
  const rank = n.max ? `Rank ${n.rank} of ${n.max}` : null;
  return [n.name, rank, n.desc].filter(Boolean);
}

function tipFor(el, lines) {
  el.setAttribute('aria-label', lines.join('. '));
  if (window.wowTip && window.wowTip.bind) {
    try {
      window.wowTip.bind(el, () => h('div', { class: 'ttip' },
        h('b', { text: lines[0] }), lines[1] ? h('span', { class: 'trank', text: lines[1] }) : null,
        lines[2] ? h('p', { text: lines[2] }) : null));
      return;
    } catch (e) { /* fall back to the title */ }
  }
  el.title = lines.join('\n');
}

function talentNode(n) {
  const cls = 'tnode' + (n.rank ? ' learned' : '') + (n.rank && n.rank >= n.max ? ' maxed' : '');
  const face = h('span', { class: 'tface', text: (n.name || '?').slice(0, 1) });
  const el = h('button', { type: 'button', class: cls },
    face, h('span', { class: 'tbadge', text: `${n.rank}/${n.max}` }));
  el.style.gridColumn = String(n.col + 1);
  el.style.gridRow = String(n.row + 1);
  tipFor(el, talentTip(n));
  talentIcon(n.icon).then((src) => {
    if (!src) return;
    const img = h('img', { src, alt: '', loading: 'lazy', decoding: 'async' });
    // A failed load says nothing about the talent: twice more, as items.js
    // does for an item, then the letter stays.
    let tries = 0;
    img.addEventListener('error', () => {
      if (tries >= 2 || src.startsWith('data:')) { img.remove(); return; }
      tries += 1;
      setTimeout(() => { img.src = `${src}?try=${tries}`; }, 800 * tries);
    });
    face.replaceChildren(img);
  });
  return el;
}

// The prerequisite arrows of one tree (talents.py: TraitEdge), drawn as the
// game does: from the required talent to the one it opens, gold once the
// required one is maxed, grey before. One SVG under the grid, in cell units
// (a cell is 5 wide with a 1 gap, the icon 4 of it: --tsize and the gap keep
// that ratio closely enough on every screen).
function talentArrows(sec, cols, rows) {
  const NS = 'http://www.w3.org/2000/svg';
  const mk = (tag, attrs) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
    return e;
  };
  const C = 5, ICON = 4;
  const svg = mk('svg', { class: 'tarrows', viewBox: `0 0 ${cols * C - (C - ICON)} ${rows * C - (C - ICON)}`,
    preserveAspectRatio: 'none', 'aria-hidden': 'true', focusable: 'false' });
  svg.style.width = `calc(var(--tsize) * ${cols} + var(--tsize) / 4 * ${cols - 1})`;
  const at = new Map(sec.nodes.map((n) => [`${n.col},${n.row}`, n]));
  for (const e of sec.edges || []) {
    const from = at.get(`${e.fc},${e.fr}`);
    const met = from && from.rank >= from.max;
    let x1, y1, x2, y2, head;
    if (e.fc === e.tc) {  // down a column
      x1 = x2 = e.fc * C + ICON / 2; y1 = e.fr * C + ICON; y2 = e.tr * C - 0.15;
      head = `${x2 - 0.55},${y2 - 0.7} ${x2 + 0.55},${y2 - 0.7} ${x2},${y2}`;
    } else if (e.fr === e.tr) {  // along a tier
      const dir = e.tc > e.fc ? 1 : -1;
      y1 = y2 = e.fr * C + ICON / 2;
      x1 = e.fc * C + (dir > 0 ? ICON : 0); x2 = e.tc * C + (dir > 0 ? 0 : ICON) - 0.15 * dir;
      head = `${x2 - 0.7 * dir},${y2 - 0.55} ${x2 - 0.7 * dir},${y2 + 0.55} ${x2},${y2}`;
    } else {  // across and down: down first, then along, as the game bends it
      x1 = e.fc * C + ICON / 2; y1 = e.fr * C + ICON;
      const yb = e.tr * C + ICON / 2;
      const dir = e.tc > e.fc ? 1 : -1;
      x2 = e.tc * C + (dir > 0 ? 0 : ICON) - 0.15 * dir; y2 = yb;
      svg.append(mk('polyline', { points: `${x1},${y1} ${x1},${yb} ${x2},${y2}`, class: 'tarrow' + (met ? ' met' : '') }));
      svg.append(mk('polygon', { points: `${x2 - 0.7 * dir},${y2 - 0.55} ${x2 - 0.7 * dir},${y2 + 0.55} ${x2},${y2}`,
        class: 'thead' + (met ? ' met' : '') }));
      continue;
    }
    svg.append(mk('line', { x1, y1, x2, y2, class: 'tarrow' + (met ? ' met' : '') }));
    svg.append(mk('polygon', { points: head, class: 'thead' + (met ? ' met' : '') }));
  }
  return svg;
}

function legacyBlock(lg) {
  if (!lg) return null;
  // From Battle.net's achievements; without its daily read the count is unknown.
  const head = lg.available && lg.earned_points !== null
    ? [h('b', { text: `${lg.earned_points}` }), ` of ${lg.total} Legacy points earned`]
    : [h('b', { text: 'Legacy points: unknown' }), ' until Battle.net reads this account.'];
  return h('div', { class: 'legacy' },
    h('h3', { text: 'Legacy' }),
    h('p', {}, ...head));
}

// A page nobody rebuilt (a publisher that stopped) must not go on showing
// what Battle.net read: the server's own store keeps it 23 days (Blizzard's
// API terms cap it at 30), and the publisher rebuilds every day. Past that,
// a static page drops the Battle.net part and says so.
const BNET_KEPT_DAYS = 23;
const bnetExpired = (builtAt) => STATIC && !!builtAt && Date.now() - new Date(builtAt).getTime() > BNET_KEPT_DAYS * 864e5;
// The card's talents are Battle.net's and the static page is too old for them.
const talentsExpired = (d) => !!(d && d.talents && d.talents.available && bnetExpired(d.generated_at)
  && (d.talents.source_key || 'battlenet') === 'battlenet');
const BNET_EXPIRED = `Battle.net’s read is no longer current: this page was built more than ${BNET_KEPT_DAYS} days ago.`;

function talentSource(t) {
  if (!t.source) return '';
  const since = t.learned_since || [];
  // The public page names the source, never when it read (owner, 2026-11-22).
  return `From ${t.source}${t.at && !PUBLIC ? `, read ${when(t.at)}` : ''}.`
    + (t.status === 'outpaced' ? ' Other sources stored talent changes after that read: the build may be older than the character.' : '')
    + (since.length ? ` Learned since, as the Recorder saw: ${since.join(', ')}.` : '');
}

function renderTalents(d) {
  const box = $('#talents');
  let t = d.talents;
  if (!t) { box.hidden = true; return; }
  box.hidden = false;
  // Two lines (owner, 2026-11-18): the talents as they are, by points, and
  // what the gear is scored for, the player's choice.
  let sp = d.spec || {};
  // An old static page: Battle.net's talents are dropped, with the reason.
  const expired = talentsExpired(d);
  if (expired) { t = { available: false }; sp = { scored_for: sp.scored_for }; }
  const spec = sp.name;
  const w = sp.scored_for;
  const head = h('div', { class: 'tspec' },
    h('span', {}, 'Talents: ', h('b', { class: 'tspecname', text: spec ? `${spec} ${sp.split || ''}`.trim() : 'not known yet',
      title: (sp.points || []).map((x) => `${x.tree} ${x.points}`).join(', ') })),
    w ? h('span', {}, 'Gear scored for: ', h('b', { text: w.label })) : null);
  const notes = [w && w.sanity_check].filter(Boolean)
    .map((x) => h('p', { class: 'sub tnote', text: x }));
  const kids = [h('h2', { class: 'rule-title', text: 'Talents' }), head, ...notes];
  if (expired) {
    kids.push(h('p', { class: 'empty texpired', text: BNET_EXPIRED }));
  } else if (!t.available) {
    kids.push(h('p', { class: 'empty' }, h('strong', { text: 'No talents yet.' }),
      ' They show once Battle.net has read this character (it reads every 2 hours), or once an addon that saves ' +
      'the whole build (ForeverDB_Helper) has sent one.'));
  } else {
    // Who read this build and when (views.talents_now): Battle.net, or the
    // newest whole build an addon read, with what that read may lack.
    const src = talentSource(t);
    if (src) kids.push(h('p', { class: 'sub tsource', text: src }));
    kids.push(h('div', { class: 'tframe' }, (t.sections || []).map((sec) => {
      // The game's frame: 4 columns by 7 tiers, always (a phone shrinks the
      // icons, never the columns), the prerequisite arrows under the icons.
      const cols = Math.max(4, ...sec.nodes.map((n) => n.col + 1));
      const rows = Math.max(7, ...sec.nodes.map((n) => n.row + 1));
      const grid = h('div', { class: 'tgrid' }, talentArrows(sec, cols, rows), sec.nodes.map(talentNode));
      grid.style.gridTemplateColumns = `repeat(${cols}, var(--tsize))`;
      grid.style.gridTemplateRows = `repeat(${rows}, var(--tsize))`;
      return h('div', { class: 'ttree' + (t.spec && sec.name === t.spec ? ' main' : '') },
        h('h3', {}, h('span', { text: sec.name || 'Tree' }), h('span', { class: 'tpts', text: String(sec.points) })),
        grid);
    })));
  }
  // The changes (where "Build by level" was), fetched on its own
  // (/api/talents): every view has them, the public one too (owner,
  // 2026-11-30). A bundle holds what its sources had when it was built
  // (Battle.net's readings from the server's own store among them, dropped
  // once the page is too old: bnetExpired).
  const keep = state.thist && state.thist.name === d.char ? state.thist.node : null;
  kids.push(keep || h('div', { class: 'thistory', 'aria-busy': 'true' }, h('h3', { text: THIST_TITLE })));
  kids.push(legacyBlock(d.legacy));
  fill(box, ...kids);
}

// The talent history (wowstats/views.py talent_history): every source the
// history holds, none hidden, each with what it can show and whether it is
// current; each change with its source and when it happened (exact, or
// between two saves).
const THIST_TITLE = 'Talent changes';
const THIST_STATUS = {
  current: 'up to date',
  outpaced: 'may be out of date: other addons saw changes after its last save',
  // The public page says a source's name and state, never when it was read.
  behind: PUBLIC ? 'behind the game: an addon holds a newer build'
    : 'behind the game: an addon had already saved a newer build when it was last read',
  no_events: 'nothing from it yet',
  unavailable: 'not available here',
  expired: `no longer current: this page was built more than ${BNET_KEPT_DAYS} days ago`,
};
const THIST_NAMES = { wowsims: 'WoWSims Exporter', foreverdb: 'ForeverDB', battlenet: 'Battle.net' };
const THIST_WHY = {
  unreachable: STATIC ? 'didn\u2019t answer when this page was built' : 'didn\u2019t answer: reload the page in a minute',
  no_client: 'not on this site (no Battle.net client)',
};
// The talent history of an old static page, without what Battle.net read:
// its changes go, its source line says why.
function withoutExpiredBnet(t) {
  if (!t || !bnetExpired(t.generated_at)) return t;
  const sources = (t.sources || []).map((s) => (s.source === 'battlenet' && (s.status === 'current' || s.status === 'behind')
    ? { ...s, status: 'expired', first_read: null, last_read: null, behind: null } : s));
  // Where the sources differ: without Battle.net's value, and only what still differs.
  const disagree = (t.disagree || []).map((d) => ({ ...d, values: d.values.filter((v) => v.source !== 'battlenet') }))
    .filter((d) => new Set(d.values.map((v) => v.value)).size > 1);
  return { ...t, sources, disagree, changes: (t.changes || []).filter((c) => c.source !== 'battlenet'),
    available: sources.some((s) => s.source !== 'battlenet' && s.status !== 'no_events' && s.status !== 'unavailable')
      || sources.some((s) => s.status === 'expired') };
}
function talentRow(x, gained) {
  const n = x.name || `talent ${x.spell}`;
  const name = x.spell ? wh('spell', x.spell, n) : n;
  const rank = x.from == null && x.to == null ? (gained ? ' learned' : ' removed')
    : x.from && x.to ? ` ${x.from}\u2192${x.to}` : ` rank ${x.to || x.from}`;
  return h('span', { class: 'tch' }, name, h('span', { class: 'sub', text: rank }));
}
// A change's day as the server dated it (UTC), for the public page: no time
// of day there, it would tell a visitor when the player played (owner,
// 2026-11-30).
const utcDayFmt = new Intl.DateTimeFormat('en-GB', { weekday: 'short', day: 'numeric', month: 'short', timeZone: 'UTC' });
const dayOnly = (date) => (date ? utcDayFmt.format(new Date(`${date}T00:00:00Z`)) : '?');
function talentWhen(c) {
  if (PUBLIC) return `${c.basis === 'event' ? '' : 'by this day, '}${c.source_name || c.source}`;
  if (c.basis === 'event' || !c.window_s) return `${when(c.t)}, ${c.source_name || c.source}`;
  if (!c.window_start) return `by ${when(c.t)}, ${c.source_name || c.source} (already so at its first save)`;
  return `between ${when(c.window_start)} and ${when(c.t)}, ${c.source_name || c.source}`;
}
// One row a change (views.talent_rows numbers the changes that tell one
// move alike): the lead change (points per tree first) speaks, the other
// sources that saw it are named under it.
function talentRowsOf(changes) {
  const rows = [];
  const at = new Map();
  for (const c of changes) {
    const k = c.row ?? `solo${rows.length}`;
    if (!at.has(k)) { at.set(k, rows.length); rows.push([]); }
    rows[at.get(k)].push(c);
  }
  return rows.map((cs) => talentChange(cs[0], cs.slice(1)));
}
function talentChange(c, also = []) {
  const before = Object.fromEntries((c.before || []).map((t) => [t.tree, t.points]));
  const moved = (c.after || []).filter((t) => (before[t.tree] || 0) !== t.points)
    .map((t) => `${t.tree} ${before[t.tree] || 0} \u2192 ${t.points}`);
  for (const t of c.before || []) {
    if (!(c.after || []).some((a) => a.tree === t.tree) && t.points) moved.push(`${t.tree} ${t.points} \u2192 0`);
  }
  const list = (label, xs, gained) => xs.length
    ? h('p', { class: 'tchl' }, h('span', { class: 'tchk', text: label }),
      ...xs.flatMap((x, i) => [i ? ', ' : null, talentRow(x, gained)]))
    : null;
  return h('li', {},
    h('p', { class: 'tchd' }, h('b', { text: PUBLIC ? dayOnly(c.date) : day(c.t) }), moved.length ? ` ${moved.join(' \u00b7 ')}` : ''),
    h('p', { class: 'sub tchw', text: talentWhen(c) + (also.length
      ? `; also seen by ${[...new Set(also.map((x) => x.source_name || x.source))].join(', ')}` : '') }),
    list('Gained ', c.gained || [], true), list('Dropped ', c.dropped || [], false));
}
function talentSources(t) {
  const xs = (t && t.sources) || [];
  if (!xs.length) return null;
  return h('ul', { class: 'tsources' }, xs.map((s) => h('li', {},
    h('b', { text: s.name || s.source }), ` ${THIST_WHY[s.why] || THIST_STATUS[s.status] || s.status}`,
    s.last_read ? h('span', { class: 'sub', text: ` (last ${when(s.last_read)})` }) : null,
    s.shows ? h('span', { class: 'sub tshow', text: ` Shows ${s.shows}; not ${s.cannot_show}.` }) : null)));
}
function renderTalentHistory(name, t) {
  const node = h('div', { class: 'thistory' }, h('h3', { text: THIST_TITLE }));
  const addon = t && t.addon && t.addon.name;
  const hint = addon ? h('p', { class: 'sub thint' }, 'Points per tree at every logout: add ',
    t.addon.url ? h('a', { href: t.addon.url, target: '_blank', rel: 'noopener noreferrer', referrerpolicy: 'no-referrer', text: t.addon.name }) : t.addon.name,
    t.addon.then ? `. ${t.addon.then}` : '.') : null;
  const gaps = (t && t.not_recorded || []).length
    ? h('p', { class: 'sub thint', text: `Not saved by WoWSims Exporter: ${t.not_recorded.join(', ')}.` }) : null;
  // The sources differ now: something to look at, so a status line; the
  // values that differ sit in Sources and method.
  const differ = (t && t.disagree || []).map((d) => `${d.what} (${d.values.map((v) => `${THIST_NAMES[v.source] || v.source} ${v.value}`).join(', ')})`);
  if (differ.length) node.append(blockStatus(`The sources differ now on ${plural(differ.length, 'point')}: the newest read wins on the build above.`));
  if (!t || !t.available) {
    node.append(h('p', { class: 'empty', text: t && t.sources ? 'No talent source has sent anything for this character yet: Polestar Recorder writes a talent spell when you learn it.' : 'Talent changes can\u2019t be read right now. Reload the page in a minute.' }));
  } else if (!(t.changes || []).length) {
    node.append(h('p', { class: 'empty', text: 'No talent change in what the sources hold.' }));
  } else {
    const rows = talentRowsOf(t.changes);
    node.append(h('ol', { class: 'tchanges' }, rows.slice(0, 3)));
    if (rows.length > 3) node.append(more(h('ol', { class: 'tchanges' }, rows.slice(3))));
  }
  const src = sourcesLine(talentSources(t),
    differ.length ? h('p', { class: 'sub thint tdiffer', text: `The sources differ now: ${differ.join('; ')}.` }) : null, gaps, hint);
  if (src) node.append(src);
  state.thist = { name, node };
  const old = $('#talents .thistory');
  if (old && name === state.char) old.replaceWith(node);
}
async function loadTalentHistory(name) {
  const current = latestRequest('talents');
  let t = null;
  try { t = await getJSON(api('talents', { name })); } catch (e) { t = { available: false, why: 'unreachable' }; }
  if (!current()) return;
  t = withoutExpiredBnet(t);
  if ((STATIC || PUBLIC) && !(t && t.available)) {
    // A bundle holds the changes its sources had when it was built
    // (wowstats/publish.py): with none the section stays out. The public
    // page too: its empty lines speak to the player, not to a visitor.
    const node = h('div', { class: 'thistory', hidden: '' });
    state.thist = { name, node };
    const old = $('#talents .thistory');
    if (old) old.replaceWith(node);
    return;
  }
  renderTalentHistory(name, t);
}

// ------------------------------------------------------------ class guide

// "Your class at level N" (wowstats/classguide.py): what to train now and
// next and where (the class trainers of the character's side, its race's
// capital first), the next talent points, a habit or two. Actions only:
// where the advice comes from stays in the data and the MCP's class_guide.
const titleCase = (t) => String(t || '').toLowerCase().replace(/\b\w/g, (c) => c.toUpperCase());
// A rank only Classic's table prices (cost_from 'classic') has an upper
// bound, not a price (wowstats/spending.py): it counts in no total, and
// the total says how many ranks it leaves out and why.
const cgPriced = (sp) => sp.cost_copper != null && sp.cost_from !== 'classic';
function cgSpell(sp) {
  return h('li', { class: 'cgspell' }, wh('spell', sp.id, sp.name),
    sp.rank ? h('span', { class: 'sub', text: ` rank ${sp.rank}` }) : null,
    cgPriced(sp) ? (sp.cost_copper ? h('span', { class: 'cgcost', text: coinText(sp.cost_copper) }) : null)
      : h('span', { class: 'cgcost sub', text: sp.cost_copper ? `up to ${coinText(sp.cost_copper)}` : 'price unknown' }));
}
function cgTrain(t, head) {
  if (!t || !(t.spells || []).length) return null;
  const total = t.spells.reduce((a, sp) => a + (cgPriced(sp) ? sp.cost_copper : 0), 0);
  const unknown = t.spells.filter((sp) => !cgPriced(sp)).length;
  const cost = unknown
    ? `${total ? `${coinText(total)} and ` : ''}${unknown} rank${unknown === 1 ? '' : 's'} not priced: Forever’s list lacks ${unknown === 1 ? 'it' : 'them'}`
    : (total ? coinText(total) : null);
  return h('div', { class: 'cgtrain' },
    h('h3', {}, head, cost ? h('span', { class: 'cgcost', text: cost }) : null),
    capped(t.spells.map(cgSpell), 3, (n) => `${n} more spell${n === 1 ? '' : 's'}`, 'cgspells'));
}
function cgTalent(p) {
  return h('li', {}, h('b', { text: `Level ${p.level}: ` }), p.url ? whRef({ url: p.url, name: p.talent }) : p.talent,
    h('span', { class: 'sub', text: ` ${p.rank}/${p.max ?? '?'}, ${p.tree}` }),
    p.now ? h('span', { class: 'pill now', text: 'spend now' }) : null);
}
function renderClassGuide(d) {
  const box = $('#classguide');
  const g = d.class_guide;
  if (!g) { box.hidden = true; return; }
  box.hidden = false;
  const tr = g.train || {};
  const now = tr.now && tr.now.level === g.level ? 'Train now' : (tr.now ? `Train (level ${tr.now.level})` : null);
  const train = [cgTrain(tr.now, now), cgTrain(tr.next, tr.next ? `Next, at level ${tr.next.level}` : null)].filter(Boolean);
  const where = (g.trainers || []).length ? h('div', { class: 'cgwhere' }, h('h3', { text: 'Class trainers' }),
    trainersEl(g.trainers, null)) : null;
  const tal = (g.talents || []).length ? h('div', { class: 'cgcol' },
    h('h3', { text: g.spec ? `${g.spec} talents` : 'Talents' }),
    h('ol', { class: 'cgtalents' }, g.talents.map(cgTalent)),
    g.respec ? h('p', { class: 'cgrespec' }, h('b', { text: `Level ${g.respec.level}: ` }), g.respec.action) : null) : null;
  const habits = (g.habits || []).length ? h('div', { class: 'cgcol' }, h('h3', { text: 'Habits' }),
    h('ul', { class: 'cghabits' }, g.habits.map((x) => h('li', { text: x })))) : null;
  const first = train[0] || null;
  const restTrain = train.slice(1);
  const spend = (g.talents || []).filter((p) => p.now).length;
  fill(box, h('h2', { class: 'rule-title', text: `${titleCase(g.class)} at level ${g.level}` }),
    first ? null : obsLine('Nothing to train at this level.'),
    spend ? doLine(`${plural(spend, 'talent point')} to spend now: see below.`) : null,
    first,
    more(h('div', { class: 'cggrid' },
      restTrain.length || where ? h('div', { class: 'cgcol' }, ...restTrain, where) : null, tal, habits)));
}

// ------------------------------------------------------------ state of the meta

// The class's meta (wowstats/classmeta.py): a short paragraph on the card
// (/zogzog/ and the full view), and on the live full view the score, the
// gaps as moves (what, where, what blocks it, next step) and the meta in
// full behind one toggle. Both views put each statement’s sources behind a disclosure.
// en-GB like the page's other dates, so every browser shows "20 Nov".
const metaDayFmt = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC' });
function metaDate(d) {
  if (!d) return '';
  const t = new Date(d + 'T12:00:00Z');
  return isNaN(t) ? d : metaDayFmt.format(t);
}
function metaBox() {
  let box = $('#meta');
  if (!box) {
    const after = $('#classguide') || $('#talents') || $('#gear');
    if (!after) return null;
    box = h('section', { id: 'meta', class: 'plate metabox', 'aria-label': 'State of the meta' });
    after.after(box);
  }
  return box;
}
function metaHead(m) {
  const who = [m.class, m.spec].filter(Boolean).join(', ');
  return h('h2', { class: 'rule-title' }, `State of the meta${who ? ': ' + who : ''}`,
    m.checked ? h('span', { class: 'metawhen' + (m.stale ? ' stale' : ''),
      text: m.stale ? `as of ${metaDate(m.checked)}, may be out of date` : `as of ${metaDate(m.checked)}` }) : null);
}
function renderMeta(d) {
  const m = d.meta;
  const box = m ? metaBox() : $('#meta');
  if (!box) return;
  if (!m) { box.hidden = true; return; }
  box.hidden = false;
  // The full view's answer draws over this one once it is in.
  if (box.dataset.full === state.char) return;
  fill(box, metaHead(m), h('p', { class: 'metatext', text: m.text }),
    (m.evidence || []).map((row, i) => metaEvidence(row, i ? 'Sources for the recent change' : 'Sources for the summary')),
    m.soon ? h('p', { class: 'metasoon', text: m.soon }) : null);
}
const META_PART = { talents: 'Talents', gear: 'Gear', enchants: 'Enchants' };
function metaPart(p) {
  const pct = p.score == null ? null : Math.round(p.score * 100);
  const sub = p.key === 'talents' && p.target === 'none' ? `no target yet for ${p.spec} at 60`
    : p.key === 'talents' && p.known ? `${p.have} of ${p.of} points in the ${p.spec}${p.target === 'role' ? ` ${p.role}` : ''} build`
    : p.key === 'gear' ? 'of what the best gear for your level gives'
    : p.key === 'enchants' ? `${p.have} of ${p.of} slots` : 'not known yet';
  // The page's CSP has no inline styles: the bar's width goes through the CSSOM.
  const fillEl = h('span', {});
  fillEl.style.width = `${pct ?? 0}%`;
  return h('li', { class: 'metapart' },
    h('span', { class: 'mpname', text: META_PART[p.key] || p.key }),
    h('span', { class: 'mpbar', role: 'img', 'aria-label': pct == null ? 'not measured' : `${pct}%` }, fillEl),
    h('span', { class: 'mppct', text: pct == null ? '–' : `${pct}%` }),
    h('span', { class: 'mpsub', text: sub }),
    p.comparison ? h('details', { class: 'mpsub' }, h('summary', { text: 'Where your build differs' }),
      h('p', { text: p.comparison.different.map(x => `${x.name} (${x.points})`).join(', ') }),
      h('p', { text: `If you choose to switch builds, the trainer charges ${p.comparison.respec_cost}.` })) : null);
}
function metaEvidence(row, label = 'Sources') {
  // A KB source is a URL or a source object with its quote ({url, quote}: wowstats.kb.facts).
  const urls = (row.sources || []).map((s) => (s && typeof s === 'object' ? s.url : s));
  const links = [...new Set([row.source_url, ...urls])].flatMap((raw) => {
    try {
      const url = new URL(raw);
      return url.protocol === 'https:' ? [h('a', { href: url.href, text: url.hostname,
        target: '_blank', rel: 'noopener noreferrer', referrerpolicy: 'no-referrer' })] : [];
    } catch { return []; }
  });
  if (!links.length) return null;
  const details = [row.scope === 'classic_fallback' ? 'Classic fallback' : row.scope,
    row.confidence && `${row.confidence} confidence`, row.last_verified && `checked ${row.last_verified}`].filter(Boolean);
  return h('details', { class: 'metasources' }, h('summary', { text: label }),
    h('small', { text: details.join(' · ') }), h('ul', {}, links.map(link => h('li', {}, link))));
}
function metaList(head, rows, render) {
  if (!rows || !rows.length) return null;
  return h('div', { class: 'metacol' }, h('h3', { text: head }), h('ul', { class: 'metalist' }, rows.map((row) => {
    const li = render(row), evidence = metaEvidence(row);
    if (evidence) li.append(evidence);
    return li;
  })));
}
const metaLine = (x) => h('li', {}, x.title ? h('b', { text: x.title + '. ' }) : null, x.text,
  x.url ? [' ', whRef({ url: x.url, name: 'Wowhead' })] : null);
function renderMetaFull(a) {
  const box = metaBox();
  if (!box || !a || !a.available || !a.meta) return;
  const m = a.meta;
  const ad = a.adherence;
  box.hidden = false;
  box.dataset.full = state.char;
  const score = ad && ad.available ? h('div', { class: 'metascore' },
    h('div', { class: 'msnum' }, h('b', { text: String(ad.score) }), h('span', { text: '/100' })),
    h('div', { class: 'mslabel' }, h('b', { text: ad.label }),
      ad.spec ? h('span', { class: 'sub', text: `alignment with the ${ad.spec} reference at level ${ad.level}` }) : null),
    h('ul', { class: 'metaparts' }, ad.parts.map(metaPart))) : null;
  // Getting ready for an event that is near (advice, not in the score) comes
  // first: it has a day.
  // An upgrade is in the Upgrades block already: only the other moves here.
  const todo = [...((ad && ad.prep) || []), ...((ad && ad.gaps) || [])].filter((g) => g.kind !== 'upgrade');
  const gaps = todo.length ? h('div', { class: 'metagaps' }, h('h3', { text: 'What to change' }),
    capped(todo.map((g) => moveEl(g, null)), 3, (n) => `${n} more`, 'moves')) : null;
  const coming = (m.coming_up || []).filter((e) => e.concerns_you !== false).slice(0, 3);
  const soon = coming.length ? h('div', { class: 'metacoming' }, h('h3', { text: 'Coming up' }),
    h('ul', { class: 'metalist' }, coming.map((e) => h('li', {},
      h('b', { text: `${cap(e.when)}: ` }), e.name, e.in_days != null ? h('span', { class: 'sub', text: ` (in ${e.in_days} day${e.in_days === 1 ? '' : 's'})` }) : null,
      e.changes ? h('span', { class: 'mcline', text: e.changes }) : null,
      ...(e.for_you || []).map((t) => h('span', { class: 'mcline you', text: t })))))) : null;
  const standing = metaList('How each spec stands', m.standing, (x) => h('li', {}, x.spec ? h('b', { text: x.spec + ': ' }) : null, x.text));
  const tg = m.build && m.build.target;
  const build = tg ? metaList(`The build at 60 (${tg.spec} ${tg.role})`, [tg.none ? { text: 'No target yet: not scored.' } : { ...tg, title: tg.split, text: tg.note || '' }], metaLine)
    : m.build && (m.build.notes || []).length ? metaList(`The build${m.build.spec ? ` (${m.build.spec})` : ''}`, m.build.notes, metaLine) : null;
  const enchants = metaList('Enchants', m.enchants, (x) => h('li', {}, h('b', { text: `${x.slot || 'Any'}: ` }),
    x.url ? whRef({ url: x.url, name: x.enchant || x.title || 'enchant' }) : (x.enchant || x.title || ''), x.text ? h('span', { class: 'sub', text: ` ${x.text}` }) : null));
  const shifts = metaList('What changed lately', m.shifts, (x) => h('li', {}, x.date ? h('b', { text: `${metaDate(x.date)}: ` }) : null, x.text));
  const parts = [metaList('Summary sources', m.summary_evidence, metaLine), standing, build, metaList('Stats', m.stats, metaLine), metaList('Gear', m.gear, metaLine), enchants,
    metaList('Consumables', m.consumables, metaLine), metaList('Professions', m.professions, metaLine), shifts].filter(Boolean);
  const full = parts.length ? h('details', { class: 'metamore' }, h('summary', { text: 'The meta in full' }),
    h('div', { class: 'metagrid' }, parts)) : null;
  const lead = ad && ad.available ? headline(`${ad.label}: ${ad.score}/100 of the ${ad.spec || 'reference'} build at level ${ad.level}.`) : null;
  fill(box, metaHead(m), lead, todo.length ? doLine(`${todo[0].title || todo[0].text || ''}${todo[0].title ? '.' : ''}${todo[0].action ? ` ${todo[0].action}` : ''}`) : obsLine(),
    more(m.summary ? h('p', { class: 'metatext', text: m.summary }) : null, soon, score, gaps, full));
}
async function loadMeta(name) {
  const current = latestRequest('meta');
  try {
    const a = await getJSON(api('meta', { name }), { current });
    if (current()) renderMetaFull(a);
  } catch (e) { /* the paragraph stays */ }
}

// ------------------------------------------------------------ gear advice

// The server scores the active profile (/api/gear): per slot the
// best item at this level and the next one coming, then the upgrades in order.

const specKey = (c) => `wow-gear-spec:${c}`;
function savedSpec(c) {
  try { return localStorage.getItem(specKey(c)) || ''; } catch (e) { return ''; }
}
function saveSpec(c, v) {
  try { if (v) localStorage.setItem(specKey(c), v); else localStorage.removeItem(specKey(c)); } catch (e) { /* private mode */ }
}
// The weights' mode per character lives on the server (wowstats/gearmode.py,
// POST /api/gear-mode): the MCP's gear answers follow the page's pick. An
// install that keeps no settings refuses it; the pick then lasts until reload.
const unsavedMode = new Map();
async function saveMode(c, v) {
  const release = hold();
  try {
    const r = await fetch('/api/gear-mode', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ name: c, mode: v }),
    });
    if (r.ok) unsavedMode.delete(c); else unsavedMode.set(c, v);
  } catch (e) {
    unsavedMode.set(c, v);
  } finally {
    release();
  }
}
// The PvP rewards toggle, kept like the mode (wowstats/gearmode.py): off
// unless picked; every answer that ranks gear follows it.
const unsavedPvp = new Map();
async function savePvp(c, on) {
  const release = hold();
  try {
    const r = await fetch('/api/gear-mode', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ name: c, pvp: on }),
    });
    if (r.ok) unsavedPvp.delete(c); else unsavedPvp.set(c, on);
  } catch (e) {
    unsavedPvp.set(c, on);
  } finally {
    release();
  }
}


// ------------------------------------------------------------ gear advice: shared pieces

// One ratio format everywhere: 2.0×.
const ratioText = (r) => (r === null || r === undefined ? '?' : `${Number(r).toFixed(1)}×`);
const pts = (n) => `${n >= 0 ? '+' : '−'}${Math.abs(n ?? 0).toFixed(1)}`;
// A Wowhead link (web/items.js holds the address): game names only.
const wh = (kind, id, text, cls) => window.wowLink(kind, id, text, cls);

// What stands between the character and an item (wowstats/gear.py gates):
// the level, the profession's skill; "buy" (a crafter or the AH) is not a
// wait. An older answer without gates: its level.
function professionRank(profession, rank) {
  return rank == null ? profession : `${profession} ${rank}`;
}

function feasible(u, level) {
  const gates = u.gates || (u.now ? [] : [{ kind: 'level', need: u.level, have: level }]);
  const lv = gates.find((g) => g.kind === 'level');
  const sk = gates.find((g) => g.kind === 'skill');
  const buy = gates.find((g) => g.kind === 'buy');
  // The recipe: a pattern in the bags to learn, or one still to find.
  const rc = gates.find((g) => ['trainer_recipe', 'learn', 'recipe', 'check_recipe'].includes(g.kind));
  const labels = { trainer_recipe: 'Visit trainer', learn: 'Learn pattern', recipe: 'Recipe needed', check_recipe: 'Check recipe' };
  const action = u.acquisition?.kind === 'ah' && !ahOf(u) ? { kind: 'plan' } : u.acquisition;
  if (!lv && action?.kind === 'pair') {
    return { now: false, text: 'Needs both items', title: `The displayed gain also needs ${action.requires_item || 'the other hand'}.` };
  }
  if (!lv && action?.immediate) return { now: true, text: 'Now', title: 'The current gear and acquisition records cover this upgrade.' };
  if (!lv && !sk && !rc && action?.kind === 'plan') {
    return { now: true, text: 'To acquire', title: 'Wearable at your level. Check the source and its requirements.' };
  }
  if (!lv && !sk && !rc) {
    return { now: true, text: 'Now', title: buy ? `Made by ${professionRank(buy.profession, buy.need)}: buy it from a crafter or the auction house.` : 'You can get and wear it now.' };
  }
  const text = [lv ? `Level ${lv.need}` : null, sk ? professionRank(sk.profession, sk.need) : null,
    rc ? labels[rc.kind] : null].filter(Boolean).join(' + ');
  const when = [lv ? `at level ${lv.need}` : null,
    sk ? (sk.have == null ? `once you have ${professionRank(sk.profession, sk.need)}` : `once ${sk.profession} reaches ${sk.need} (you have ${sk.have}, ${sk.need - sk.have} to go)`) : null,
    rc ? ({ trainer_recipe: 'once a trainer teaches you the recipe', learn: 'once you learn your pattern',
      check_recipe: 'once you confirm you know the recipe', recipe: `once you find and learn its ${rc.profession} recipe` })[rc.kind] : null].filter(Boolean);
  return { now: false, text, title: `Opens ${when.join(', ')}.`, level: lv && lv.need, skill: sk };
}
function feasEl(u, level) {
  const f = feasible(u, level);
  return h('span', { class: 'pill' + (f.text === 'Now' ? ' now' : ''), text: f.text, title: f.title });
}

// Where an item comes from, as a group: what you already hold, one dungeon
// (or wing), the quests of one zone, crafts of one profession, the auction
// house, world drops.
const HELD = { bags: 'In your bags: equip it', bank: 'In your bank: take it out at a banker and equip it' };
// On sale now (wowstats/ahsource.py): listed in your newest scan, today or
// yesterday. An item with no fresher listing has no "ah" source at all.
// A page built a while ago counts the days again: older than yesterday, not shown.
const ahAge = (s) => (s.seen_day ? Math.floor((Date.now() - new Date(`${s.seen_day}T00:00:00`).getTime()) / 864e5) : s.seen_days_ago);
const recentListing = (s) => [0, 1].includes(ahAge(s));
const ahOf = (u) => ((u && u.sources) || []).find((s) => s.kind === 'ah' && recentListing(s)) || null;
function primarySource(u) {
  const sources = (u.sources || []).filter((s) => s.kind !== 'ah' || recentListing(s));
  return sources.find((s) => s.kind === u.acquisition?.kind) || sources[0] || null;
}
function sourceGroup(s) {
  if (!s) return { key: 'other', title: 'Elsewhere', kind: 'other' };
  if (HELD[s.kind]) return { key: 'held', title: 'Already yours: bags and bank', kind: 'held' };
  if (s.kind === 'ah') return { key: 'ah', title: 'Auction House', kind: 'ah' };
  if (s.kind === 'drop' && (s.instance || s.dungeon)) return { key: 'd:' + s.zone, title: s.zone, kind: 'dungeon', levels: s.levels };
  if (s.kind === 'drop') return { key: 'world', title: 'World drops', kind: 'world' };
  if (s.kind === 'quest') return { key: 'q:' + (s.zone || '?'), title: `Quests in ${s.zone || 'an unknown zone'}`, kind: 'quest' };
  if (s.kind === 'vendor') return { key: 'v:' + (s.zone || '?'), title: `Vendors in ${s.zone || 'an unknown zone'}`, kind: 'vendor' };
  if (s.kind === 'craft') return { key: 'c:' + s.profession, title: `${s.profession} crafts`, kind: 'craft' };
  return { key: 'other', title: 'Elsewhere', kind: 'other' };
}

// 12g 40s: gold and silver, copper only under a gold (wowstats/money.py price_text).
// A level range as "a-b", or null. The full view sends null for no range,
// /zogzog/'s redactor ([None] list specs, wowstats/redact.py) an empty list:
// every page reads ranges through this, so neither prints "undefined-undefined".
function levelRange(lv) {
  return Array.isArray(lv) && lv.length === 2 && lv[0] != null && lv[1] != null
    ? `${lv[0]}-${lv[1]}` : null;
}
function priceText(copper) {
  const g = Math.floor(copper / 10000), sv = Math.floor((copper % 10000) / 100), c = copper % 100;
  return [g ? `${fmtNum(g)}g` : '', sv ? `${sv}s` : '', c && !g ? `${c}c` : ''].filter(Boolean).join(' ') || '0c';
}
const SEEN = ['seen today', 'seen yesterday'];
// The price, its share of your gold, when it was listed, and "cheap" when
// it costs at most what you net in a level.
function ahEl(sr) {
  if (ahAge(sr) > 1) return h('span', { class: 'src', text: 'Last auction price ' + priceText(sr.price_copper) +
    (sr.seen_day ? ' (' + sr.seen_day + ')' : '') + '. No current listing.' });
  const share = sr.gold_share_pct !== null && sr.gold_share_pct !== undefined
    ? ` (${sr.gold_share_pct < 1 ? '<1' : Math.round(sr.gold_share_pct)}% of your gold)` : '';
  const mount = sr.mount_share_pct ? `${sr.mount_share_pct < 1 ? 'Under 1' : Math.round(sr.mount_share_pct)}% of the gold your riding training still needs` : null;
  const price = h('b', { class: 'ahprice', text: priceText(sr.price_copper), title: ['Lowest unit buyout observed that day', mount].filter(Boolean).join('. ') });
  return h('span', { class: 'src' }, 'Auction House, ', sr.item_id ? historyButton({ item_key: String(sr.item_id) }, price) : price, share,
    `, ${SEEN[ahAge(sr)] || 'seen in a scan'}${sr.seen_day ? ' (' + sr.seen_day + ')' : ''}`, sr.cheap ? h('span', { class: 'pill cheap', text: 'cheap' }) : null,
    sr.affordable === false ? h('span', { class: 'sub', text: ' (more than you have)' }) : null);
}

// What making a craft takes, as wowstats/gear.py craft_status says it: the
// plan's line when the server priced it (wowstats/crafting.py: the recipe,
// the skill-up, the mats, the gold, the auction house the other way), else
// the skill, then the recipe (known, a pattern in the bags, or not learnt).
function craftStatus(sr) {
  if (sr.plan && sr.plan.line) return sr.plan.line;
  if (sr.your_rank === null || sr.your_rank === undefined) return 'a crafter makes it';
  if (sr.can_make) return 'you know it: check the materials';
  const steps = [];
  if (sr.skill_ok === false || (sr.skill_ok === undefined && sr.your_rank < sr.skill)) steps.push(`you have ${sr.your_rank}`);
  if (sr.known === false) steps.push(sr.pattern_item_id ? 'learn the pattern in your bags' : 'recipe not learnt');
  else if (sr.known === null || sr.known === undefined) steps.push(sr.pattern_item_id ? 'a pattern for it is in your bags' : 'if you know the recipe');
  return steps.join(', ');
}

// How sure a ForeverDB source is (wowstats/gear.py BASIS: seen in Forever,
// the client, Classic data, a clue) and its credit: the licence asks for the
// link wherever the data shows (GPL-3.0 section 7(b)).
const SOURCE_CREDIT = { text: 'Source: ForeverDB.net', url: 'https://foreverdb.net' };
// Polestar's Codex (GPL-3.0-only, THIRD_PARTY.md) checks ForeverDB's drops: a
// basis that names it links its project where the name stands, like the credit
// above, rather than a second "Source:" beside the line.
const CODEX_CREDIT = { text: 'Polestar\'s Codex', url: 'https://github.com/fitzforge/polestar' };
const creditLink = (c, text) => h('a', { href: c.url, target: '_blank', rel: 'noopener noreferrer', referrerpolicy: 'no-referrer', text: text || c.text });
const basisWords = (b) => String(b || '').split(CODEX_CREDIT.text).flatMap((part, i) => (i ? [creditLink(CODEX_CREDIT), part] : [part]));
function basisEl(sr) {
  // A source that leads over ForeverDB.net's differing sighting (Polestar's
  // Codex boss, wowstats.gear codex_over) says its basis, and credits
  // ForeverDB.net for the sighting it names.
  if (sr.via !== 'foreverdb' && sr.observed?.length) {
    return h('span', { class: 'sub basis' }, ' (', ...basisWords(sr.basis), ') · ', creditLink(SOURCE_CREDIT));
  }
  if (![sr.via, sr.placement, sr.plan?.learn?.via].includes('foreverdb')) {
    if (['polestar-recording', 'eg-link', 'reviewed-loot'].includes(sr.via) && !sr.placement) {
      return h('span', { class: 'sub basis' }, ' (', ...basisWords(sr.basis), ')');
    }
    return null;
  }
  return h('span', { class: 'sub basis' }, ...(sr.basis ? [' (', ...basisWords(sr.basis), ') · '] : [' · ']), creditLink(SOURCE_CREDIT));
}
// A drop's chance, with the looted kills players measured it over.
const chanceText = (sr) => (sr.chance_pct != null ? `, ${sr.chance_pct}%${sr.kills ? ` over ${sr.kills} kills` : ''}` : '');

// One source in words, with its link and the numbers that decide a trip.
// ah: the item's auction house listing, for "or buy it" after another source.
function craftPlan(sr) {
  const p = sr.plan, mats = p.materials || {}, riding = p.riding || {};
  const buy = p.buy?.copper ? p.buy : null, historical = p.estimate?.copper ? p.estimate : null;
  const current = buy && ahAge({ seen_day: buy.seen_day, seen_days_ago: buy.days_ago }) <= 1;
  const quote = buy || historical, steps = p.steps || [], missing = (p.unpriced || []).join(', ');
  const learn = p.learn || {};
  return h('div', { class: 'craftplan' },
    h('strong', {}, 'Craft ', wh('spell', sr.spell_id, professionRank(sr.profession, sr.skill))),
    p.blocker ? h('span', { text: p.blocker }) : null,
    h('b', { text: p.action }),
    h('span', { text: (p.cost_complete ? 'Estimated cost ' : 'Priced part ') + priceText(p.craft_copper) +
      (missing ? '. No price for ' + missing : '') }),
    mats.items ? h('span', { text: mats.covered + ' of ' + mats.items + ' materials covered' +
      (mats.counts_known ? '.' : '. Some saved stack counts are unknown.') }) : null,
    quote ? h('span', { class: 'craftbuy', text: (current ? 'Buy on the Auction House for ' : 'Last auction price ') +
      priceText(quote.copper) + (quote.seen_day ? ' (' + quote.seen_day + ')' : '') +
      (current ? '.' : '. No current listing.') }) : p.bind_on_pickup ? h('span', { text: 'Binds on pickup.' }) : null,
    steps.length || riding.left_copper || learn.trainer_skill || learn.pattern_skill ? h('details', {},
      h('summary', { text: 'Recipe and skill-up details' }),
      learn.trainer_skill ? h('p', { text: 'Trainer requires ' + sr.profession + ' ' + learn.trainer_skill + '.' }) : null,
      learn.pattern_skill ? h('p', { text: 'Pattern requires ' + sr.profession + ' ' + learn.pattern_skill + '.' }) : null,
      steps.length ? h('ul', {}, steps.map((s) => h('li', { text: s.crafts + ' × ' + s.name + ' (' + s.from + '–' + s.to + ')' }))) : null,
      riding.left_copper ? h('p', { text: 'Riding at level ' + riding.level + ' still needs ' + priceText(riding.left_copper) + '.' }) : null) : null,
    basisEl(sr));
}

function sourceEl(sr, level, ah) {
  if (HELD[sr.kind]) return h('span', { class: 'src', text: HELD[sr.kind] });
  if (sr.kind === 'ah') return recentListing(sr) ? ahEl(sr) : h('span', { class: 'src', text: 'Auction House listing expired' });
  if (sr.kind === 'quest') {
    const chain = sr.part && sr.part.length === 2 && sr.part[1] > 1 ? ` · ${sr.part[0]} of ${sr.part[1]}` : '';
    // What the quest really takes (wowstats/questwork.py says): the route's
    // hand-in, the chain and its next quest, the foe, the dungeon.
    return h('span', { class: 'src' }, 'Quest ', wh('quest', sr.quest_id, sr.name || `quest ${sr.quest_id}`),
      chain, sr.zone ? `, ${sr.zone}` : '', sr.req_level ? `, level ${sr.req_level}` : '',
      sr.choices > 1 ? `, one of ${sr.choices} rewards` : '', basisEl(sr),
      sr.work_says ? h('span', { class: 'sub work', text: ` · ${sr.work_says}` }) : null);
  }
  if (sr.kind === 'drop') {
    const runs = sr.chance_pct ? Math.max(1, Math.round(100 / sr.chance_pct)) : null;
    // Listed now and within your gold: buying beats farming a chance.
    const buy = ah && ah.affordable ? h('span', { class: 'ahor' }, 'or buy it now for ', h('b', { class: 'ahprice', text: priceText(ah.price_copper) }),
      ' instead of farming', ah.cheap ? h('span', { class: 'pill cheap', text: 'cheap' }) : null) : null;
    // 1 / p in kills: what a drop rate means at the keyboard (owner, 2026-11-24).
    const kills = runs > 1 ? ` (about ${runs.toLocaleString('en')} kills)` : '';
    if (sr.world) {
      const lv = levelRange(sr.levels_drop) ? ` from level ${levelRange(sr.levels_drop)} creatures` : '';
      return h('span', { class: 'src' }, `World drop${lv}`, sr.zone ? `, seen in ${sr.zone}` : '', chanceText(sr), kills, basisEl(sr), buy);
    }
    if (!(sr.instance || sr.dungeon)) {
      // A creature's levels and rank (wowstats/gear.py source_text); one no
      // data names yet is said so, never "NPC 268423".
      const lv = sr.foe && levelRange(sr.foe.levels) ? ` (level ${levelRange(sr.foe.levels)}${sr.foe.rank && sr.foe.rank !== 'normal' ? ` ${sr.foe.rank}` : ''})` : '';
      const who = sr.boss ? ['Drops from ', wh('npc', sr.npc_id, sr.boss), lv || (sr.rare ? ' (rare)' : ''), sr.unplaced ? ', not placed yet' : '']
        : sr.npc_id ? 'Drops from an unnamed creature, not placed yet' : 'World drop';
      return h('span', { class: 'src' }, who, sr.zone ? ` in ${sr.zone}` : '', chanceText(sr),
        sr.npc_id && sr.chance_pct == null ? ', no drop rate known' : '', kills, basisEl(sr), buy);
    }
    return h('span', { class: 'src' }, sr.boss ? wh('npc', sr.npc_id, sr.boss) : 'trash', ' in ', sr.zone || '?',
      sr.chance_pct == null ? ', drop rate unknown' : chanceText(sr),
      runs ? ` (about ${runs.toLocaleString('en')} run${runs > 1 ? 's' : ''})` : '', basisEl(sr), buy);
  }
  if (sr.kind === 'vendor') {
    return h('span', { class: 'src' }, 'Sold by ', wh('npc', sr.npc_id, sr.name || 'a vendor'), sr.zone ? ` in ${sr.zone}` : '',
      sr.price_copper ? [', ', h('b', { class: 'ahprice', text: priceText(sr.price_copper) })] : '', basisEl(sr));
  }
  if (sr.kind === 'reputation') {
    // What the character holds against it (wowstats/gear.py rep_words).
    const you = !('met' in sr) ? ''  // the shared copy withholds personal reputation
      : sr.met ? ` (you're ${sr.your_standing})`
      : sr.met == null ? " (your standing isn't recorded)"
      : !sr.your_standing ? ' (not met yet)'
      : ` (you're ${sr.your_standing}${sr.rep_to_go ? `: ${sr.rep_to_go.toLocaleString('en')} rep to go` : ''})`;
    return h('span', { class: 'src' }, `${sr.name || 'A faction'}: ${sr.standing || 'a standing'} reputation`, you, basisEl(sr));
  }
  if (sr.kind === 'pvp') {
    // (wowstats/gear.py pvp_words)
    const you = !sr.rank ? '' : sr.your_rank == null ? " (your PvP rank isn't recorded yet)"
      : sr.your_rank >= sr.rank ? ` (you hold rank ${sr.your_rank})`
      : ` (rank ${sr.rank} needed, ${sr.your_rank === 0 ? 'you have no PvP rank' : `you're rank ${sr.your_rank}`})`;
    return h('span', { class: 'src' }, sr.rank ? `PvP rank ${sr.rank} reward` : 'PvP rank reward', you, basisEl(sr));
  }
  if (sr.kind === 'container') {
    const name = sr.name || 'a container';
    const link = sr.object_id ? wh('object', sr.object_id, name) : sr.container_item_id ? wh('item', sr.container_item_id, name) : name;
    return h('span', { class: 'src' }, sr.object ? 'In ' : 'From ', link, sr.zone ? ` in ${sr.zone}` : '', chanceText(sr), basisEl(sr));
  }
  if (sr.kind === 'craft') {
    if (sr.plan?.materials) return craftPlan(sr);
    const own = craftStatus(sr);
    if (sr.plan && sr.plan.line) {
      // The plan says the auction house price itself (craft or buy).
      return h('span', { class: 'src' }, 'Craft ', wh('spell', sr.spell_id, professionRank(sr.profession, sr.skill)), `: ${own}`, basisEl(sr));
    }
    return h('span', { class: 'src' }, 'Craft ', wh('spell', sr.spell_id, professionRank(sr.profession, sr.skill)), ` (${own})`,
      ah ? h('span', {}, ', or ', h('b', { class: 'ahprice', text: priceText(ah.price_copper) }), ' on the Auction House') : '', basisEl(sr));
  }
  return h('span', { class: 'src', text: '?' });
}

// Gains under 2% of everything worn, or worth under half a point a clear:
// listed under "N small upgrades", not among the choices.
function small(u, a) {
  const share = u.gain_share_pct ?? (a.gear_score ? (u.gain / a.gear_score) * 100 : null);
  if (share !== null && share < 2) return true;
  const s = primarySource(u);
  return Boolean(s && s.kind === 'drop' && s.chance_pct && u.gain * s.chance_pct / 100 < 0.5);
}

const slotKey = (u) => (u.slot_name === 'Main hand' || u.slot_name === 'Off hand' ? 'Weapons' : u.slot_name);

// The order by BiS (wowstats/gear.py bis_order, owner 2026-11-21): the slot
// furthest from its best first; an upgrade with no BiS to measure against
// after those. Within a slot the points (rankOf) break the tie: the same
// start, the same BiS, so the biggest fit-weighted gain closes most of the gap.
function bisCmp(x, y) {
  const a = x.bis, b = y.bis;
  if (!a || !b) return (!a) - (!b);
  return a.from_pct - b.from_pct;
}
// The badge's colour (`tier`: bis, epic, rare or none), its words and its
// legend come from the server (wowstats/gear.py bis_tier, reach_words,
// BADGE_LEGEND: the Forever Leveling BiS addon's tiers). The text keeps the
// number, so the colour is never the only signal. Colours: --bis-* in base.css.
// Whose weights every score and badge uses (wowstats/gear.py CREDIT): shown
// wherever a score is, with the link.
const WEIGHTS_CREDIT = { text: 'Weights from wow-stats', url: 'https://github.com/sam-dumont/wow-mcp/blob/main/docs/level-weights.md' };
function creditEl(src, mode) {
  const c = src && src.url ? src : WEIGHTS_CREDIT;
  return h('span', { class: 'wcredit' }, mode ? `${mode} · ` : '',
    h('a', { href: c.url, target: '_blank', rel: 'noopener noreferrer', referrerpolicy: 'no-referrer', text: c.text || WEIGHTS_CREDIT.text }));
}

// Every gear piece the page shows (owner, 2026-11-21): the doll's badge on
// its icon, its share of the best its slot can hold at your level, and the
// slot's share from what you wear there to this item, "70% → 91% on your
// chest" (owner, 2026-11-21: "+21%" read as 21% more stats). wowstats/gear.py
// bis_badge measures rings and trinkets against the weaker worn, weapons as
// a setup; gain_words says it the same way on the server. No badge in the
// answer (nothing to measure against, a lone one-hander): none, and the
// plain points.
function badgeFor(i) {
  if (!i || i.bis_pct === null || i.bis_pct === undefined) return null;
  const top = i.bis_pct >= 100;
  return { short: top ? 'BiS' : `${i.bis_pct}%`, label: top ? 'BiS' : `${i.bis_pct}% of BiS`, tier: i.bis_tier || null };
}
// The item line, one helper for every place an item shows (owner,
// 2026-11-21): the worn slot's doll % and the % with this item. "Gear",
// the default: next moves, dungeon cards and drops, quest rewards, the
// Upgrades list and its comparison, Back in time, /zogzog/: "70% → 91% on
// your chest". "doll", under each slot of the paper doll, where the slot is
// already the place: "70% → 91% with the best at hand". "empty → 91%" when
// nothing is worn there; the points when there's no badge ("Chest, +4.3
// points"). wowstats/gear.py gain_words says the same on the server. Never
// build a "%" line by hand: tests/test_item_line.py greps for one. On a slot
// where nothing matters much at this level (gear.py mark_negligible) the item
// carries no percents: its points and why, "+0.7 points, no trinket matters
// much at your level", from its `negligible` line.
function upShort(u) {
  if (!badgeFor(u)) return pts(u.gain);
  const worn = u.bis_pct_worn === null || u.bis_pct_worn === undefined ? 'empty' : `${u.bis_pct_worn}%`;
  return `${worn} → ${u.bis_pct}%`;
}
function upText(u, where) {
  if (u.negligible) {
    const why = u.negligible.split(':')[0];
    return `${pts(u.gain)} points, ${why[0].toLowerCase()}${why.slice(1)}`;
  }
  const doll = where === 'doll';
  if (!badgeFor(u)) return doll ? `${pts(u.gain)} points with the best at hand` : `${u.slot_name || 'Gear'}, ${pts(u.gain)} points`;
  return `${upShort(u)} ${doll ? 'with the best at hand' : `on your ${(slotKey(u) || 'gear').toLowerCase()}`}`;
}
// upText, and the level it opens at when it can't be worn yet.
function upLine(u) {
  return `${upText(u)}${u.now === false ? ` at level ${u.level}` : ''}`;
}
// One item can have several sources in the same run.
// A rate counted over too few kills arrives as null (wowstats/rates.py drop_rate).
function itemDropRate(sources) {
  const known = sources.map((s) => s.chance_pct).filter((p) => p != null);
  const chance = known.length ? Math.max(...known) : null;
  return { chance, unknown_rate: known.length < sources.length && chance !== 100 };
}

// Rates are per item. Unknown rates leave the chance for the whole list open.
function dropRates(items) {
  const rates = items.map((x) => x.chance).filter((x) => x != null);
  const known = rates.length ? rates.includes(100) ? 100
    : Math.min(100 - 1e-14, -100 * Math.expm1(rates.reduce((sum, p) => sum + Math.log1p(-p / 100), 0))) : null;
  const unknown = items.some((x) => x.chance == null || x.unknown_rate);
  return { drop_upgrades: items.length, known_drop_chance_pct: known,
    drop_chance_pct: unknown && !rates.includes(100) ? null : known };
}

function dropChanceText(odds) {
  const p = odds.known_drop_chance_pct;
  if (p == null) return 'drop chance unknown';
  const pct = p > 99 && p < 100 ? '>99' : p > 0 && p < 1 ? Number(p.toPrecision(2)) : Math.round(p);
  return `${pct}%${odds.drop_chance_pct == null ? ' from known rates' : ''}`;
}

// The display rule (owner, 2026-11-18, "WAY TOO MUCH options"): per slot the
// best, then at most 2 more that differ in a way that matters (a faster or
// different source, available now when the best isn't, a different gate);
// the rest behind "N more". Everything stays in the data and the MCP.
// The upgrade list is capped server side: a slot's own best (the doll's
// mark) joins it when the cap left it out.
function allUps(a) {
  const have = new Set(a.upgrades.map((u) => `${u.item_id}:${u.slot}`));
  const extra = a.slots.flatMap((sl) => [sl.best, sl.next]).filter((u) => u && !have.has(`${u.item_id}:${u.slot}`) && have.add(`${u.item_id}:${u.slot}`));
  return [...a.upgrades, ...extra];
}

function choose(a) {
  const by = new Map();
  for (const u of allUps(a)) {
    if (small(u, a)) continue;
    const k = slotKey(u);
    if (!by.has(k)) by.set(k, []);
    by.get(k).push(u);
  }
  const out = new Map();
  for (const [k, list] of by) {
    const actionable = (u) => Boolean(u.acquisition?.immediate && (u.acquisition.kind !== 'ah' || ahOf(u)));
    list.sort((x, y) => actionable(y) - actionable(x) || (feasible(y, a.level).now - feasible(x, a.level).now) || bisCmp(x, y) || (rankOf(y) - rankOf(x)));
    const best = list[0];
    const sig = (u) => {
      const s = primarySource(u) || {};
      const f = feasible(u, a.level);
      return [s.kind, s.zone || s.profession || '', f.now, f.text].join('|');
    };
    const seen = new Set([sig(best)]);
    const alts = [];
    // One you already hold is the quickest alternative there is: it goes first.
    const held = (u) => Boolean(HELD[(primarySource(u) || {}).kind]);
    for (const u of list.slice(1).sort((x, y) => held(y) - held(x))) {
      if (alts.length >= 2) break;
      const g = sig(u);
      if (seen.has(g)) continue;
      seen.add(g);
      alts.push(u);
    }
    out.set(k, { best, alts, more: list.filter((u) => u !== best && !alts.includes(u)) });
  }
  return out;
}

// ------------------------------------------------------------ comparison

const STAT_NAMES = { str: 'Strength', agi: 'Agility', sta: 'Stamina', int: 'Intellect', spi: 'Spirit', armor: 'Armor',
  dps: 'Weapon DPS', rdps: 'Ranged DPS', sp: 'Spell power', heal: 'Healing', mp5: 'Mana per 5 s', hp5: 'Health per 5 s',
  spArcane: 'Arcane power', spFire: 'Fire power', spFrost: 'Frost power', spNature: 'Nature power',
  spShadow: 'Shadow power', spHoly: 'Holy power', spellCrit: 'Spell crit', spellHit: 'Spell hit', crit: 'Crit',
  hit: 'Hit', ap: 'Attack power', rap: 'Ranged AP', def: 'Defense', dodge: 'Dodge', parry: 'Parry', block: 'Block',
  haste: 'Haste', health: 'Health', mana: 'Mana', hitRating: 'Hit rating', critRating: 'Crit rating',
  dodgeRating: 'Dodge rating', parryRating: 'Parry rating', blockRating: 'Block rating', rangedHit: 'Ranged hit rating',
  spellPen: 'Spell penetration', dmgheal: 'Spell power', expertise: 'Expertise', blockValue: 'Block value',
  defense: 'Defense' };

function addStats(...items) {
  const out = {};
  for (const i of items) for (const [k, v] of Object.entries((i && i.stats) || {})) out[k] = (out[k] || 0) + v;
  return out;
}

// The worn side of a comparison: the slot the gear advice replaces (rings
// and trinkets: the weaker one, wowstats/gear.py), and for a weapon setup
// both hands.
function wornFor(u, a) {
  const at = (slot) => (a.slots.find((sl) => sl.slot === slot) || {}).current || null;
  if (u.slot === 16 || u.slot === 17) {
    const hands = [at(16), at(17)].filter(Boolean);
    return { items: hands, score: hands.reduce((x, i) => x + (i.score || 0), 0) };
  }
  const cur = at(u.slot);
  return { items: cur ? [cur] : [], score: cur ? cur.score || 0 : 0 };
}

function statTable(worn, cand, w) {
  const ws = addStats(...worn), cs = addStats(...cand);
  const keys = [...new Set([...Object.keys(ws), ...Object.keys(cs)])]
    .filter((k) => (ws[k] || 0) !== (cs[k] || 0))
    .sort((x, y) => Math.abs(((cs[y] || 0) - (ws[y] || 0)) * (w[y] || 0)) - Math.abs(((cs[x] || 0) - (ws[x] || 0)) * (w[x] || 0)));
  if (!keys.length) return h('p', { class: 'sub', text: 'Same stats.' });
  return h('table', { class: 'cmpstats' },
    h('thead', {}, h('tr', {}, h('th', { text: 'Stat' }), h('th', { text: 'Worn' }), h('th', { text: 'New' }),
      h('th', { text: 'Change' }), h('th', { text: 'Points', title: 'The change times your weight for that stat' }))),
    h('tbody', {}, keys.map((k) => {
      const d = (cs[k] || 0) - (ws[k] || 0);
      const p = d * (w[k] || 0);
      const cls = !w[k] ? 'flat' : p > 0 ? 'better' : 'worse';
      const n = (v) => (k === 'dps' || k === 'rdps' ? v.toFixed(1) : fmtNum(v));
      return h('tr', { class: cls }, h('th', { text: STAT_NAMES[k] || k }), h('td', { text: ws[k] ? n(ws[k]) : '–' }),
        h('td', { text: cs[k] ? n(cs[k]) : '–' }), h('td', { text: (d > 0 ? '+' : '−') + n(Math.abs(d)) }),
        h('td', { text: w[k] ? pts(p) : 'not scored' }));
    })));
}

// The comparison (owner, 2026-11-18): what you wear against the best
// replacement, side by side, the stat changes coloured by your weights,
// where to get it, when it opens, and two alternatives. The gain is in the
// header; the score's arithmetic stays out (owner, 2026-11-19).
function compareEl(u, a, alts, onPick) {
  const worn = wornFor(u, a);
  const keepsOther = u.with && u.with.kind === 'worn';
  // Beside what the other hand wears, the new side is the candidate with it.
  const other = keepsOther ? worn.items.find((i) => i.item_id === u.with.item_id) || null
    : u.with && u.with.item_id ? u.with : null;
  const cand = [u, other].filter(Boolean);
  const wornNames = worn.items.length ? worn.items : null;
  const f = feasible(u, a.level);
  const side = (title, items, empty) => h('div', { class: 'cmpside' }, h('h4', { text: title }),
    items && items.length ? items.map((i) => h('div', { class: 'cmpitem' }, itemChip(i),
      h('span', { class: 'sub', text: [i.slot_name, i.item_level ? `item level ${i.item_level}` : null].filter(Boolean).join(', ') }),
      wh('item', i.item_id, 'Wowhead', 'whsmall')))
      : h('p', { class: 'sub', text: empty }));
  const kids = [
    h('div', { class: 'cmphead' },
      h('h3', {}, h('span', { class: 'gainbig', text: upText(u) })),
      h('span', { class: 'pill' + (f.text === 'Now' ? ' now' : ''), text: f.text, title: f.title }),
      creditEl(a.source, a.mode && a.mode.label),
      h('button', { type: 'button', class: 'cmpclose', 'aria-label': 'Close the comparison', text: '×' })),
    pairEl(u, a),
    h('div', { class: 'cmpsides' }, side('You wear', wornNames, 'Nothing in this slot.'), side('Best replacement', cand, '')),
    fitEl(u.fit),
    u.fit && u.fit.alternative ? h('p', { class: 'fitalt' }, 'Built for your spec instead: ',
      h('b', { text: u.fit.alternative.name }), `, ${upText(u.fit.alternative)}`,
      u.fit.alternative.sources && u.fit.alternative.sources[0] ? [', ', sourceEl(u.fit.alternative.sources[0], a.level)] : null) : null,
    statTable(worn.items, cand, a.weights || {}),
    keepsOther ? h('p', { class: 'cmpcalc sub', text: 'You keep the other hand as it is.' }) : null,
    h('div', { class: 'cmpwhere' }, h('h4', { text: 'Where to get it' }),
      h('ul', {}, cand.map((i) => (i.sources || []).map((sr) => h('li', {}, i !== u ? `${i.name}: ` : '', sourceEl(sr, a.level)))).flat())),
    f.now ? null : h('p', { class: 'sub', text: f.title }),
  ];
  if (alts && alts.length) {
    kids.push(h('div', { class: 'cmpalts' }, h('h4', { text: 'Also worth a look' }),
      h('ul', {}, alts.map((x) => {
        const s = primarySource(x);
        const b = h('button', { type: 'button', class: 'linkish', text: x.name });
        b.addEventListener('click', () => onPick(x));
        return h('li', {}, b, `, ${upText(x)}, `, feasible(x, a.level).text.toLowerCase(), s ? [', ', sourceEl(s, a.level, ahOf(x))] : null);
      }))));
  }
  const box = h('section', { class: 'cmp', 'aria-label': `Compare ${u.name}`, tabindex: '-1' }, ...kids);
  box.querySelector('.cmpclose').addEventListener('click', () => box.remove());
  return box;
}

// Opens the comparison for u right after `anchor` (the doll, or a row of a
// list), one at a time on the page.
function openCompare(u, anchor, a) {
  document.querySelectorAll('.cmp').forEach((x) => x.remove());
  window.wowTip.close();
  const pick = choose(a).get(slotKey(u));
  // The slot's best (from the doll) and the same item in the upgrade list
  // are two objects: compare by item, partner included, so it never shows
  // as its own alternative.
  const same = (x) => x.item_id === u.item_id && ((x.with && x.with.item_id) || 0) === ((u.with && u.with.item_id) || 0);
  const alts = pick ? [pick.best, ...pick.alts].filter((x) => !same(x)).slice(0, 2) : [];
  const box = compareEl(u, a, alts, (x) => openCompare(x, anchor, a));
  const lo = leftOutOf(a, u);
  if (lo) box.append(h('p', { class: 'sub leftout', text: lo.detail }));
  if (anchor.tagName === 'LI') box.classList.add('inrow');
  anchor.after(box);
  box.focus({ preventScroll: true });
  box.scrollIntoView({ block: 'nearest', behavior: reduceMotion ? 'auto' : 'smooth' });
}



// The doll's BiS badges: where each worn item stands (BiS or its share
// of BiS, coloured by the server's tier), on the icon so a phone shows it too, the label beside it
// where there's room, and the legend under the doll when a badge shows.
// slots: [{slot, standing}], the advice's slots or, in the public view, the
// character answer's gear.standing (owner, 2026-11-23: the badges only,
// never the advice). Nothing on a slot with no BiS to measure against.
function dollBadges(slots, src, mode, badges) {
  document.querySelectorAll('#gear .slot .ibis, #gear .bislegend, #gear .biscaption').forEach((el) => el.remove());
  let shown = 0;
  for (const sl of slots || []) {
    const li = document.querySelector(`#gear .slot[data-slot="${sl.slot}"]`);
    const st = sl.standing;
    const frame = li && li.querySelector('.ifr');
    if (sl.current?.random_suffix && sl.current.score == null && frame) {
      li.querySelector('.imeta').after(h('span', { class: 'ibis ibisline', text: 'Suffix stats unknown' }));
    }
    // Nothing for the slot matters much (gear.py mark_negligible): no badge,
    // the plain line under the item unless the slot's best already says it.
    if (st && st.negligible && li && !sl.best && !li.classList.contains('empty')) {
      li.querySelector('.imeta').after(h('span', { class: 'ibis ibisline', text: st.negligible }));
    }
    if (!st || !st.label || !frame || li.classList.contains('empty')) continue;
    const short = st.badge || st.label;
    const tier = st.tier;
    frame.append(h('span', { class: 'ibis' + (tier ? ' t-' + tier : ''), text: short, 'aria-hidden': 'true' }));
    const btn = li.querySelector('.itm');
    if (btn) {
      // Said, not only shown; kept when the item's card names it later (items.js).
      btn.dataset.also = st.label;
      btn.setAttribute('aria-label', `${btn.getAttribute('aria-label').replace(/, (BiS|\d+% of BiS(, 2nd best)?)$/, '')}, ${st.label}`);
    }
    li.querySelector('.imeta').after(h('span', { class: 'ibis ibisline' + (st.rank === 1 ? ' top' : ''), text: st.label }));
    // The better item a reach rule left out of the badge (gear.py left_out):
    // in the slot's own detail, its tooltip (items.js) or comparison
    // (openCompare), never on the doll; the rule is the caption's.
    if (btn) {
      if (sl.left_out) btn.dataset.note = sl.left_out.detail;
      else delete btn.dataset.note;
    }
    shown += 1;
  }
  const doll = document.querySelector('#gear .doll');
  if (shown && doll && badges) {
    doll.after(h('p', { class: 'bislegend' }, h('span', { text: 'Badges:' }),
      (badges.legend || []).map((t) => h('span', { class: 'bischip t-' + t.tier, text: t.label, title: t.says })),
      creditEl(src, mode || 'Leveling')),
    h('p', { class: 'sub biscaption', text: badges.caption || badges.title || '' }));
  }
}

function scoringControls(a) {
  const md = a.mode || { key: 'lvl', label: 'Leveling', choices: [] };
  if (STATIC) {
    return [h('span', { class: 'specpick', text: `Scored for ${a.spec.label}` }),
      h('span', { class: 'specpick', text: `${md.label} mode` })];
  }
  // "Automatic" drops the page's own choice: Polestar's setting, the
  // player's pick or the class default decide again.
  const auto = a.spec.source !== 'page';
  const sel = h('select', { id: 'gearspec', 'aria-label': 'Score for spec' },
    h('option', { value: '', text: auto ? `Automatic: ${a.spec.label}` : 'Automatic', selected: auto }),
    a.spec.choices.map((c) => h('option', { value: c.key, text: c.label, selected: !auto && c.key === a.spec.key })));
  sel.addEventListener('change', () => {
    if (state.char !== a.char) return;
    saveSpec(a.char, sel.value);
    loadAdvice(a.char);
  });
  // The server exposes Leveling during the climb and the two endgame modes at 60.
  const msel = h('select', { id: 'gearmode', 'aria-label': 'Gear mode' },
    (md.choices || []).map((c) => h('option', { value: c.key, text: c.label, selected: c.key === md.key })));
  msel.addEventListener('change', async () => {
    if (state.char !== a.char) return;
    const current = latestRequest('save-mode');
    await saveMode(a.char, msel.value);
    if (current()) loadAdvice(a.char);
  });
  // PvP rewards (honor rank and battleground reputation gear): counted or
  // not; always counted in PvP mode, so the box is ticked and locked there.
  const pr = a.pvp_rewards || { on: false, forced: false };
  const pbox = h('input', { type: 'checkbox', id: 'gearpvp', checked: !!pr.on, disabled: !!pr.forced });
  pbox.addEventListener('change', async () => {
    if (state.char !== a.char) return;
    const current = latestRequest('save-pvp');
    await savePvp(a.char, pbox.checked);
    if (current()) loadAdvice(a.char);
  });
  const pvpPick = h('label', {
    class: 'specpick pvppick',
    title: pr.forced ? 'PvP mode: PvP rewards always count, and they are easy' : 'Honor rank and battleground reputation gear',
  }, pbox, h('span', { text: 'PvP rewards' }));
  return [h('label', { class: 'specpick' }, h('span', { text: 'Scored for' }), sel),
    md.choices?.length === 1 ? h('span', { class: 'specpick', text: md.label }) :
      h('label', { class: 'specpick' }, h('span', { text: 'Mode' }), msel), pvpPick];
}

// One short line for where an upgrade comes from: the kind, the place, and
// for a drop its chance with the kills it rests on (or that none is known),
// a group or a key when the server says so.
function srcShort(sr) {
  const where = sr.zone || sr.dungeon_name || '';
  if (sr.kind === 'drop') {
    const odds = sr.chance_pct == null ? 'drop rate unknown' : `${Math.round(sr.chance_pct)}%${sr.kills ? ` over ${fmtNum(sr.kills)} kills` : ''}`;
    return `drop in ${where || 'the world'}, ${odds}${sr.instance === 'dungeon' || sr.dungeon ? ', group needed' : ''}${sr.key ? `, needs ${sr.key}` : ''}`;
  }
  if (sr.kind === 'quest') return `quest${sr.zone ? ` in ${sr.zone}` : ''}${sr.level ? `, level ${sr.level}` : ''}`;
  if (sr.kind === 'craft') return `craft${sr.profession ? `, ${sr.profession}` : ''}`;
  if (sr.kind === 'ah') return 'auction house';
  if (sr.kind === 'vendor') return `vendor${where ? ` in ${where}` : ''}`;
  return sr.kind || '';
}
function renderAdvice(a) {
  renderFavorPlan(a);
  const box = $('#advice');
  if (!box) return;
  state.advice = a;
  box.classList.remove('working');
  if (!a.available) {
    const name = a.name || (state.data && state.data.header.name) || 'This character';
    fill(box, h('h3', { class: 'adv-h', text: 'Gear advice' }),
      a.polestar === false
        ? h('p', { class: 'empty' }, h('strong', { text: 'Gear advice needs Polestar.' }), ' ',
          `Tick Polestar and Polestar Recorder for ${name} in AddOns at character select, then /reload.`)
        : h('p', { class: 'empty' }, h('strong', { text: 'No gear advice yet.' }), ' ',
          `The gear scoring has nothing to work on: ${a.why}.`));
    return;
  }
  const picks = choose(a);
  // The doll: a mark on each slot with something better now; a click on
  // that slot opens the comparison (a hover keeps the plain tooltip).
  document.querySelectorAll('#gear .slot .iup').forEach((el) => el.remove());
  for (const sl of a.slots) {
    const li = document.querySelector(`#gear .slot[data-slot="${sl.slot}"]`);
    if (!li) continue;
    const u = sl.best;
    if (u) li.querySelector('.imeta').after(h('span', { class: 'iup', text: upText(u, 'doll'), title: `${u.name}: click to compare` }));
    if (li.dataset.cmp) continue;
    li.dataset.cmp = '1';
    li.addEventListener('click', (e) => {
      const cur = state.advice && state.advice.slots.find((x) => x.slot === sl.slot);
      if (!cur || !cur.best) return;  // nothing better: the plain tooltip
      e.preventDefault();
      e.stopPropagation();
      openCompare(cur.best, document.querySelector('#gear .doll'), state.advice);
    }, true);
  }
  dollBadges(a.slots, a.source, a.mode && a.mode.label, a.badges);
  const view = state.adviceView || 'slot';
  const toggle = h('div', { class: 'order', role: 'group', 'aria-label': 'Show upgrades' },
    [['slot', 'By slot, weakest first'], ['where', 'By where you get it']].map(([k, t]) => {
      const b = h('button', { type: 'button', 'aria-pressed': String(view === k), text: t });
      b.addEventListener('click', () => { state.adviceView = k; if (state.advice) renderAdvice(state.advice); });
      return b;
    }));
  // No character sheet (wowstats/gear.py unknown_worn): the best items for
  // the level (estimated), or Battle.net's worn items; one line, one action.
  const guess = a.estimated ? ['Estimated from your level. Your equipped items are unknown.', STATIC ? null : a.unlock].filter(Boolean).join(' ') : null;
  const head = h('div', { class: 'adv-head' },
    h('div', { class: 'nuhead' }, h('h3', { class: 'adv-h', text: a.estimated ? 'Gear for your level' : 'Upgrades' }), toggle),
    h('div', { class: 'specpicks' }, scoringControls(a), creditEl(a.source)),
    h('p', { class: 'sub', text: guess || 'Click an item to compare it with what you wear.' }));
  const smalls = allUps(a).filter((u) => small(u, a));
  const shown = new Set();
  for (const { best, alts } of picks.values()) {
    shown.add(best);
    if (view === 'where') alts.forEach((u) => shown.add(u));
  }
  const extra = allUps(a).filter((u) => !small(u, a) && !shown.has(u));
  const body = view === 'slot' ? bySlot(a, picks) : byWhere(a, [...shown]);
  // #up-<slot>: where the Overview's upgrade moves lead. The slot's best
  // carries it in either view (one id per slot: rings and trinkets share a
  // pick, so the first row of that slot takes it).
  for (const p of picks.values()) {
    const id = 'up-' + p.best.slot;
    const row = body.querySelector(`[data-up="${p.best.slot}-${p.best.item_id}"]`);
    if (row && !body.querySelector('#' + id)) row.id = id;
  }
  const none = a.slots.filter((sl) => !sl.best && !sl.next && sl.current &&
    !(sl.current.random_suffix && sl.current.score == null)).map((sl) => sl.slot_name);
  // The BiS counts gear nobody says where to get (wowstats/gear.py
  // unsourced; owner 2026-11-24), and gear only a reputation or a PvP rank
  // gives out of reach, and long shots (item_effort): listed apart, with its source or "where: unknown", never
  // an upgrade to go and get.
  // By slot says it on each slot (bySlot's BiS rows): only the other view lists them.
  const unknown = view === 'slot' ? [] : a.slots.filter((sl) => sl.bis_unknown);
  const nowN = Number(body.dataset.now || 0);
  fill(box, head, a.ah && a.ah.notice ? blockStatus(a.ah.notice) : null,
    view === 'where' ? headline(nowN ? `${plural(nowN, 'upgrade')} you can take now, best first.` : 'Nothing better you can take now: what comes later is below, one line a source.') : null,
    body, more(
    none.length ? h('p', { class: 'sub nothing', text: `Nothing better for: ${[...new Set(none)].join(', ')}.` }) : null,
    unknown.length ? h('details', { class: 'upmore bisunknown' },
      h('summary', { text: `Best possible, out of plain reach: ${unknown.length} slot${unknown.length > 1 ? 's' : ''}` }),
      h('p', { class: 'sub' }, 'The best item for the slot at your level, when where to get it is unknown or it is a long shot (a rare drop nobody sells, a reputation or a PvP rank far off). Never an upgrade to chase: the badges measure against what you can get. ',
        creditEl(a.source)),
      h('ul', {}, unknown.map((sl) => h('li', {},
        h('b', { text: `${sl.slot_name}: ` }), sl.bis_unknown.name || `item ${sl.bis_unknown.item_id}`,
        ` (score ${fmtNum(sl.bis_unknown.score)}${sl.bis_unknown.effort ? `, ${sl.bis_unknown.effort}` : ''}, where: `,
        sl.bis_unknown.sources && sl.bis_unknown.sources[0] ? sourceEl(sl.bis_unknown.sources[0]) : 'unknown', ')')))) : null,
    extra.length ? h('details', { class: 'upmore' }, h('summary', { text: `${extra.length} more upgrade${extra.length > 1 ? 's' : ''}` }),
      compactList(a, extra)) : null,
    smalls.length ? h('details', { class: 'upmore' }, h('summary', { text: `${smalls.length} small upgrade${smalls.length > 1 ? 's' : ''} or rare drop${smalls.length > 1 ? 's' : ''}` }),
      compactList(a, smalls)) : null,
    weightsExport(a)));
}

// The same weights as text for the Forever Leveling BiS addon
// (wowstats/gearexport.py): its own string, exact, or a Pawn scale. Copy
// puts it on the clipboard; the box shows it, selected on focus, for when
// the clipboard is refused. Weights only: the addon ranks its own items.
function weightsExport(a) {
  const e = a.export;
  if (!e || !(e.flb || e.pawn)) return null;
  const text = h('textarea', { class: 'wxtext', readonly: '', rows: '3', spellcheck: 'false',
    'aria-label': 'Weights as text' });
  text.addEventListener('focus', () => text.select());
  const button = (label, value) => {
    const b = h('button', { type: 'button', class: 'coachbtn', text: label });
    b.addEventListener('click', () => {
      text.value = value;
      (navigator.clipboard ? navigator.clipboard.writeText(value) : Promise.reject()).then(() => {
        b.textContent = 'Copied';
        setTimeout(() => { b.textContent = label; }, 1500);
      }, () => { text.focus(); text.select(); });
    });
    return b;
  };
  text.value = e.flb || e.pawn;
  const notes = [...(e.notes || []), ...(e.pawn_notes || []).map((n) => `Pawn: ${n}`)];
  return h('section', { class: 'wexport', 'aria-label': 'Use these weights in the game' },
    h('h4', { text: `Use these weights in the game (${e.name})` }),
    h('div', { class: 'wxbtns' },
      e.flb ? button('Copy for Forever Leveling BiS', e.flb) : null,
      e.pawn ? button('Copy as Pawn scale', e.pawn) : null,
      h('span', { class: 'wcredit' }, h('a', { href: e.credit.url, target: '_blank', rel: 'noopener noreferrer',
        referrerpolicy: 'no-referrer', text: e.credit.text }))),
    text,
    h('p', { class: 'sub', text: `${e.how} The Forever Leveling BiS string is for ${e.setup_label.toLowerCase()}.` }),
    notes.length ? h('ul', { class: 'sub wxnotes' }, notes.map((n) => h('li', { text: n }))) : null);
}

// Who the item is built for (wowstats/gearfit.py, owner 2026-11-20: an
// upgrade is an upgrade, but say when it's made for someone else). One line:
// the label, what it costs you (lower armour, wasted stats), who rolls first.
const rankOf = (u) => u.value ?? u.gain;
function fitEl(f) {
  if (!f || !f.label) return null;
  const rest = [...(f.notes || []), f.tip].filter(Boolean);
  return h('p', { class: 'fit ' + f.for_you }, h('span', { class: 'fitlabel', text: f.label }),
    rest.length ? ` · ${rest.join(' · ')}` : '');
}

// How hard the item is to get (wowstats.gear EFFORT: easy, some effort,
// hard, long shot), next to its source on every upgrade row (owner,
// 2026-11-24). At level 60 a long shot can be the pick: the pill says so.
function effortEl(u) {
  const src = primarySource(u);
  const craft = src?.kind === 'craft' && src.plan?.craft_effort != null;
  const text = craft ? 'Craft: ' + ['easy', 'some effort', 'hard'][src.plan.craft_effort] : u.effort;
  return text ? h('span', { class: 'pill effort', text, title: 'How hard it is to get, from its easiest source' }) : null;
}

function candRow(u, a, extra) {
  const li = h('li', { class: 'cand', 'data-slot': slotKey(u), 'data-up': `${u.slot}-${u.item_id}` });
  const partner = u.with && u.with.item_id ? h('span', { class: 'sub', text: ` with ${u.with.name || 'item ' + u.with.item_id} (${(u.with.slot_name || '').toLowerCase()}${u.with.kind === 'worn' ? ', which you wear' : ''})` }) : null;
  li.append(
    h('div', { class: 'candmain' }, itemChip(u), partner, fitEl(u.fit)),
    h('div', { class: 'candmeta' }, h('b', { class: 'gain', text: upText(u) }),
      feasEl(u, a.level), h('div', { class: 'srcline' }, extra || null, effortEl(u))));
  li.querySelector('.candmain .itm').addEventListener('click', (e) => {
    e.preventDefault();
    e.stopPropagation();
    openCompare(u, li, a);
  }, true);
  return li;
}

// "By where you get it": one dungeon run, the quests of one zone, a
// profession's crafts, the auction house, world drops. Each group with its
// expected gain (a dungeon: per clear, the chance-weighted best per slot),
// ranked by it.
function byWhere(a, list) {
  const groups = new Map();
  for (const u of list) {
    const s = primarySource(u);
    const g = sourceGroup(s);
    if (!groups.has(g.key)) groups.set(g.key, { ...g, items: [] });
    groups.get(g.key).items.push({ u, s });
  }
  for (const g of groups.values()) {
    if (g.kind === 'dungeon' || g.kind === 'world') {
      const items = new Map();
      for (const { u } of g.items) {
        if (!feasible(u, a.level).now) continue;
        if (items.has(u.item_id) && rankOf(items.get(u.item_id).u) >= rankOf(u)) continue;
        const sources = u.sources.filter((s) => sourceGroup(s).key === g.key);
        items.set(u.item_id, { u, ...itemDropRate(sources) });
      }
      const open = [...items.values()];
      const bySlot = {};
      for (const { u, chance } of open) {
        if (chance == null) continue;
        (bySlot[slotKey(u)] ||= []).push([rankOf(u), chance / 100]);
      }
      g.rank = Object.values(bySlot).reduce((acc, xs) => {
        let miss = 1;
        for (const [gain, p] of xs.sort((x, y) => y[0] - x[0])) { acc += gain * p * miss; miss *= 1 - p; }
        return acc;
      }, 0);
      const odds = dropRates(open);
      g.now = open.length;
      if (!open.length) g.label = 'none open yet';
      else if (g.kind === 'world') g.label = `${plural(open.length, 'world drop')} at your level`;
      else g.label = `${plural(open.length, 'drop upgrade')} · ${dropChanceText(odds)}`;
    } else {
      const open = g.items.filter(({ u }) => feasible(u, a.level).now);
      g.now = open.length;
      g.value = open.reduce((x, { u }) => x + u.gain, 0);
      g.rank = open.reduce((x, { u }) => x + rankOf(u), 0);
      g.label = open.length ? `${plural(open.length, 'upgrade')} you can take now` : 'none open yet';
    }
  }
  // What you already hold first (no trip), then by value.
  for (const g of groups.values()) {
    if (g.kind !== 'ah') continue;
    const now = g.items.filter(({ u }) => feasible(u, a.level).now);
    // The listing that put the item in this group: ahOf() takes only one
    // seen today or yesterday, and an older one put a stale listing here
    // (srcs[0]), whose null broke the whole Upgrades list.
    g.now = now.length;
    const cost = now.reduce((x, { s }) => x + (s.price_copper || 0), 0);
    g.label = now.length ? `${plural(now.length, 'upgrade')} for ${priceText(cost)} in all` : 'none you can wear yet';
  }
  // Ranked on the fit-weighted gain: a dungeon of someone else's drops
  // comes after one of yours (gearfit.py), the label stays the plain gain.
  const ranked = [...groups.values()].sort((x, y) => (y.kind === 'held') - (x.kind === 'held') || y.rank - x.rank);
  // What you can take now stays open; a group with nothing open yet is one
  // line, its items behind it (the block rules of 30 Nov 2026).
  const head = (g, tag) => h(tag, { class: 'sghead' }, h('h4', {}, g.title),
    levelRange(g.levels) ? h('span', { class: 'sub', text: `levels ${levelRange(g.levels)}` }) : null,
    h('span', { class: 'sgval', text: g.label }));
  const el = h('ol', { class: 'srcgroups', 'data-now': String(ranked.reduce((x, g) => x + (g.now || 0), 0)) }, ranked.map((g) => (g.now
    ? h('li', { class: 'srcgroup' }, head(g, 'div'), ...groupRows(g, a))
    : h('li', { class: 'srcgroup later' }, h('details', {}, head(g, 'summary'), ...groupRows(g, a))))));
  return el;
}

// A group shows its best 3 (the display rule holds per list, not only per
// slot: one profession can offer seven items); the rest folds under it.
function groupRows(g, a) {
  const row = ({ u, s }) => {
    const sources = g.kind === 'dungeon' ? u.sources.filter((src) => sourceGroup(src).key === g.key) : s ? [s] : [];
    return candRow(u, a, sources.flatMap((src, i) => [i ? ' · ' : '', sourceEl(src, a.level, ahOf(u))]));
  };
  // The Auction House: the most gain for the gold first.
  const per = ({ u }) => (ahOf(u) || {}).gain_per_gold || 0;
  const items = g.items.sort((x, y) => (g.kind === 'ah' ? per(y) - per(x) : 0) || bisCmp(x.u, y.u) || rankOf(y.u) - rankOf(x.u));
  const rest = items.slice(3);
  return [h('ul', { class: 'cands' }, items.slice(0, 3).map(row)),
    rest.length ? h('details', { class: 'upmore grpmore' }, h('summary', { text: `${rest.length} more from ${g.title}` }),
      h('ul', { class: 'cands' }, rest.map(row))) : null];
}

// BiS and the realistic pick (owner, 2026-11-25: "this is what is the BiS,
// here is the realistic pick"): wowstats/gear.py puts on each slot its BiS
// (the most points at your level, whatever it takes) and the pick against
// it (pair_why: the same item, or how far behind and why it wins). Weapons
// sit on the main hand, as one setup.
const pairSlot = (a, u) => a.slots.find((sl) => sl.slot === (slotKey(u) === 'Weapons' ? 16 : u.slot)) || null;
// The BiS in a few words: the item, how hard it is, where it comes from,
// and on the auction house its price against your gold and one action.
function bisEl(b, a) {
  const s = primarySource(b);
  const cost = b.cost && ahOf(b) ? h('span', { class: 'bcost' }, b.cost.says, ' ', h('b', { text: b.cost.action })) : null;
  const partner = b.with && b.with.item_id ? h('span', { class: 'sub', text: `with ${b.with.name || 'item ' + b.with.item_id} (${(b.with.slot_name || '').toLowerCase()})` }) : null;
  return [itemChip(b), partner, effortEl(b),
    s && s.kind !== 'ah' ? sourceEl(s, a.level) : null,
    cost];
}
// The pair under a pick (u): the BiS when it's another item, with the
// pick's reasons; one line "BiS, and within reach" when it's the same.
function pairEl(u, a, tag) {
  const sl = pairSlot(a, u);
  const b = sl && sl.bis;
  if (!b || b.worn) return null;
  const p = sl.pick;
  // Weapons are a setup: the pick may lead with either hand.
  const ids = [u.item_id, u.with && u.with.item_id].filter(Boolean);
  const mine = p && ids.includes(p.item_id);
  if (b.item_id === u.item_id) {
    return h(tag || 'div', { class: 'pair same' }, h('span', { class: 'pairlabel', text: mine ? p.says.replace(/\.$/, '') : 'BiS' }),
      b.cost ? h('span', { class: 'bcost' }, b.cost.says, ' ', h('b', { text: b.cost.action })) : null);
  }
  return h(tag || 'div', { class: 'pair' }, h('span', { class: 'pairlabel', text: 'BiS' }), ...bisEl(b, a),
    mine ? h('span', { class: 'pairwhy', text: `Your pick is ${p.says}` }) : null);
}
// The better item a reach rule left out of a slot's badge (gear.py left_out), or null.
// Matched by the row's key, not its slot number: two trinkets or rings share
// a row, and the upgrade can go to the other one of the pair.
function leftOutOf(a, u) {
  const sl = (a.slots || []).find((x) => x.left_out && slotKey(x) === slotKey(u));
  return (sl && sl.left_out) || null;
}
// Its line in the upgrade table: the item and its own reason (the rule is the caption's).
function leftOutEl(a, u) {
  const lo = leftOutOf(a, u);
  return lo ? h('div', { class: 'sub leftout', text: lo.says }) : null;
}

// A slot with a BiS out of reach and nothing better to get now.
function bisOnly(a, shown) {
  return a.slots.filter((sl) => sl.bis && !sl.bis.worn && !sl.pick && !shown.has(slotKey(sl)));
}

// "By slot": one line a slot, your pick for it, and its BiS under it.
// Nothing worn in a slot: "empty" only when the worn gear is known; with
// the character sheet unread (a.estimated) it is unknown, never empty.
function wornNone(a) {
  return h('span', { class: 'sub', text: a.estimated ? 'unknown' : 'empty' });
}
function bySlot(a, picks) {
  const rows = [];
  const fixed = ['Head', 'Neck', 'Shoulder', 'Back', 'Chest', 'Wrist', 'Hands', 'Waist', 'Legs', 'Feet', 'Finger', 'Trinket', 'Weapons', 'Ranged'];
  // The slot furthest from BiS first; slots with nothing to measure keep
  // the paperdoll's order after those.
  const order = fixed.filter((k) => picks.has(k)).map((k, i) => ({ k, i, b: picks.get(k).best.bis }))
    .sort((x, y) => bisCmp({ bis: x.b }, { bis: y.b }) || x.i - y.i).map((x) => x.k);
  for (const k of order) {
    const p = picks.get(k);
    const u = p.best;
    const worn = wornFor(u, a).items;
    const s = primarySource(u);
    // The worn item's share of the best in slot as a meter (the server's
    // standing), then the pick, its gain, and where it comes from in a few
    // words: the full source opens on click.
    // The share of the item the pick replaces: the gain's left side (a pair
    // slot's other ring or trinket is not this one), else that slot's standing.
    const st = (a.slots || []).find((x) => x.slot === u.slot && x.standing && x.standing.pct != null);
    const share = u.bis_pct != null ? (u.bis_pct_worn ?? 0) : st ? st.standing.pct : null;
    const tr = h('tr', { class: 'cand', 'data-slot': k, 'data-up': `${u.slot}-${u.item_id}` },
      h('th', { text: k }),
      h('td', { class: 'worncell' }, worn.length ? worn.map((i) => itemChip(i, { label: false })) : wornNone(a),
        share != null && !a.estimated ? meter(share / 100, 'c1', `${share}% of best in slot`) : null),
      h('td', { class: 'best' }, itemChip(u)),
      h('td', { class: 'gain' }, upText(u)),
      h('td', {}, feasEl(u, a.level)),
      h('td', { class: 'srccell' }, s ? h('details', { class: 'srcmore' }, h('summary', { text: srcShort(s) }), sourceEl(s, a.level, ahOf(u))) : '', effortEl(u),
        leftOutEl(a, u)));
    // The best in slot under the pick only when it is another item, folded:
    // the pick's own badge already says BiS when it is the same.
    let pair = pairEl(u, a, 'td');
    if (pair && pair.classList.contains('same')) pair = null;
    if (pair) {
      const body = [...pair.childNodes];
      fill(pair, h('details', { class: 'srcmore bismore' }, h('summary', { class: 'bismark', text: 'BiS elsewhere' }), ...body));
    }
    const after = pair ? h('tr', { class: 'pairrow', 'data-slot': k }, h('th', { 'aria-hidden': 'true' }), pair) : null;
    if (pair) pair.setAttribute('colspan', '5');
    tr.querySelector('.best .itm').addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      const row = h('tr', { class: 'cmprow' }, h('td', { colspan: 6 }));
      document.querySelectorAll('.cmprow').forEach((x) => x.remove());
      (after || tr).after(row);
      openCompare(u, row.firstChild.appendChild(h('span')), a);
    }, true);
    rows.push(tr);
    if (after) rows.push(after);
  }
  // Slots where you wear the best you can get, and the BiS is out of reach.
  for (const sl of bisOnly(a, new Set(order))) {
    const worn = sl.current ? [sl.current] : [];
    // Same columns as the others: the worn share, "keep it", the BiS out of reach folded.
    rows.push(h('tr', { class: 'pairrow only', 'data-slot': slotKey(sl) }, h('th', { text: slotKey(sl) }),
      h('td', { class: 'worncell' }, worn.length ? worn.map((i) => itemChip(i, { label: false })) : wornNone(a),
        sl.standing && sl.standing.pct != null ? meter(sl.standing.pct / 100, 'c1', `${sl.standing.pct}% of best in slot`) : null),
      h('td', { class: 'best' }, h('span', { class: 'sub', text: 'Keep what you wear' })),
      h('td', { class: 'gain', text: 'nothing better in reach' }),
      h('td'),
      h('td', { class: 'srccell' }, h('details', { class: 'srcmore bismore' }, h('summary', { class: 'bismark', text: 'BiS out of reach' }),
        ...bisEl(sl.bis, a)), leftOutEl(a, sl))));
  }
  return h('div', { class: 'tablewrap' }, h('table', { class: 'byslot' },
    h('thead', {}, h('tr', {}, ['Slot', 'Worn', 'Your pick', 'Gain', 'Opens', 'Source'].map((t) => h('th', { text: t })))),
    h('tbody', {}, rows)));
}

function compactList(a, list) {
  return h('ul', { class: 'cands compact' }, list.sort((x, y) => bisCmp(x, y) || rankOf(y) - rankOf(x)).map((u) => {
    const s = primarySource(u);
    return candRow(u, a, s ? sourceEl(s, a.level, ahOf(u)) : null);
  }));
}

// The pickers' choice being worked out, as the player picked it: the spec,
// the mode, and PvP when ticked ("Discipline / Leveling / PvP").
function workingWhat(box) {
  const spec = box.querySelector('#gearspec');
  const mode = box.querySelector('#gearmode');
  const pvp = box.querySelector('#gearpvp');
  const parts = [];
  if (spec) parts.push(spec.selectedOptions[0]?.textContent.replace(/^Automatic: /, '') || 'Automatic');
  if (mode) parts.push(mode.selectedOptions[0]?.textContent || '');
  if (pvp && pvp.checked) parts.push('PvP');
  return parts.filter(Boolean).join(' / ') || 'this view';
}

async function loadAdvice(name) {
  const current = latestRequest('gear');
  const spec = savedSpec(name);
  const mode = unsavedMode.get(name) || '';
  const pvp = unsavedPvp.has(name) ? (unsavedPvp.get(name) ? '1' : '0') : '';
  try {
    const a = await getJSON(api('gear', STATIC ? { name } : { name, spec, mode, pvp }), {
      panel: $('#advice'), what: 'your gear upgrades', current, waiting: line => {
        const box = $('#advice');
        if (!box) return;
        const picks = box.querySelector('.specpicks');
        // A picker click: the view on screen stays, dimmed, with a note by
        // the pickers until the new one swaps in. A first load has no view.
        if (!picks) { fill(box, h('p', { role: 'status', text: line })); return; }
        box.classList.add('working');
        let note = picks.querySelector('.workingnote');
        if (!note) picks.append(note = h('span', { class: 'workingnote', role: 'status' }));
        note.textContent = `Working out ${workingWhat(box)}…`;
      },
    });
    if (current()) renderAdvice(a);
  } catch (e) {
    const box = $('#advice');
    if (box && current()) {
      box.classList.remove('working');
      fill(box, h('p', { class: 'err', text: `Couldn’t load gear advice: ${e.message}.` }));
    }
  }
}

// ------------------------------------------------------------ market strip

function sparkline(series, w = 96, hgt = 24) {
  const vals = series.map((p) => p[1]);
  const lo = Math.min(...vals);
  const hi = Math.max(...vals);
  const span = hi - lo || 1;
  const pts = series.map((p, i) => `${(i / Math.max(1, series.length - 1)) * w},${hgt - 2 - ((p[1] - lo) / span) * (hgt - 4)}`);
  return s('svg', { width: w, height: hgt, viewBox: `0 0 ${w} ${hgt}`, 'aria-hidden': 'true' },
    s('polyline', { points: pts.join(' '), fill: 'none', stroke: 'var(--gold)', 'stroke-width': 1.5, 'stroke-linejoin': 'round' }));
}

function renderMarket(m, err) {
  const el = $('#market');
  if (!el) return;
  if (err) {
    fill(el, h('p', { class: 'note' }, `Token and ruleset numbers are unavailable: ${err}.`));
    return;
  }
  // Not set up, or nothing read yet: nothing to show and nothing the
  // player can do about it here (docs/install.md, "Battle.net data").
  if (!m || !m.configured) { fill(el); return; }
  const kids = [];
  if (m.token) {
    const ch = m.token.change_7d;
    kids.push(h('div', { class: 'm', title: 'WoW Token on Retail EU, last 7 days. Forever has no token of its own; game time is shared, the gold isn\u2019t.' },
      m.token.label, h('strong', {}, h('span', { class: 'coin g', text: fmtNum(m.token.gold), 'aria-label': `${fmtNum(m.token.gold)} gold` })), sparkline(m.token.series),
      h('span', { text: `${ch >= 0 ? '+' : '\u2212'}${fmtNum(Math.abs(ch))} gold this week` })));
  }
  for (const r of m.realms) {
    kids.push(h('div', { class: 'm', title: 'Forever has no realms; the API reports one status per ruleset.' },
      h('span', { class: r.up ? 'up' : 'down', text: `${r.name} ruleset` }),
      h('span', { text: r.up ? (r.dipped_24h ? 'up, was down today' : 'up') : 'down' })));
  }
  fill(el, ...kids);
}

// ------------------------------------------------------------ levels

// The climb's x axis: played time (the default; what pace and ETA use too)
// or calendar time. Remembered per browser.
// The climb (owner, 1 Dec 2026: a trend is a chart): time per level as
// columns, Polestar's route time for the level as a tick, each column in
// the server's pace tone (wowstats.leveltime, insights.pace_verdict's
// words); the level in play striped. Pick a column (pointer or keyboard):
// where its time went, against your typical level, shows under the chart.
// The slowest level against its plan is picked first (the server's).
const PART_NAME = { dungeon_s: 'In a dungeon', fighting_s: 'Fighting', dead_s: 'Dead', flying_s: 'Flights and boats',
  afk_s: 'AFK', rest_s: 'Questing, moving, town', unrecorded_s: 'Not recorded' };
function climbColumns(d, pick) {
  const tu = d.time_use || null;
  const tl = (tu && tu.levels) || {};
  const rows = d.levels.filter((l) => l.seconds > 0);
  return (W) => {
    if (!rows.length) return null;
    const H = W < 520 ? 180 : 210;
    const m = { l: 38, r: 6, t: 22, b: 24 };
    const max = Math.max(...rows.map((r) => Math.max(r.seconds, r.route_s || 0)));
    const tk = ticks(max, 4, HOUR_STEPS);
    const top = tk[tk.length - 1];
    const y = (v) => m.t + (H - m.t - m.b) * (1 - v / top);
    const band = (W - m.l - m.r) / rows.length;
    const bw = Math.max(3, Math.min(24, band - 2));
    const svg = svgOf(W, H, `Time played per level against Polestar’s route, levels ${rows[0].level} to ${rows[rows.length - 1].level}`);
    const { wrap, bind } = plot(svg, W);
    for (const v of tk) {
      svg.append(s('line', { class: 'grid-line', x1: m.l, x2: W - m.r, y1: y(v), y2: y(v) }),
        s('text', { class: 'axis', x: m.l - 6, y: y(v) + 4, 'text-anchor': 'end', text: hoursTick(v) }));
    }
    const every = Math.max(1, Math.ceil(26 / band));
    const sel = tu && tu.slowest;
    const last = rows[rows.length - 1].level;
    rows.forEach((r, i) => {
      const t = tl[r.level] || {};
      const cx = m.l + band * (i + 0.5);
      const tone = TONE[t.tone] || 'c1';
      const g = s('g', { class: 'col lvlcol' + (r.partial ? ' partial' : ''), 'data-level': r.level },
        s('rect', { class: 'hit', x: cx - band / 2, y: m.t - 16, width: band, height: H - m.t - m.b + 16 }),
        s('path', { class: `mk ${tone}`, d: colPath(cx - bw / 2, bw, y(0), y(r.seconds)) }),
        r.route_s ? s('line', { class: 'reftick', x1: cx - bw / 2 - 3, x2: cx + bw / 2 + 3, y1: y(r.route_s), y2: y(r.route_s) }) : null);
      // The ratio printed on the slowest level and the newest finished one.
      if (t.ratio != null && (r.level === sel || (r.level === last && !r.partial) || band >= 34)) {
        g.append(s('text', { class: 'vlabel', x: cx, y: y(Math.max(r.seconds, r.route_s || 0)) - 5, 'text-anchor': 'middle', text: fmtX(t.ratio) }));
      }
      if ((rows.length - 1 - i) % every === 0) g.append(s('text', { class: 'axis', x: cx, y: H - 6, 'text-anchor': 'middle', text: r.level }));
      bind(g, [`Level ${r.level}: ${dur(r.seconds)} played`, r.route_s ? `Polestar’s route: ${dur(r.route_s)}` : 'no route time',
        t.ratio != null ? `${fmtX(t.ratio)}, ${t.verdict}` : null, r.partial ? 'partly recorded' : null], cx);
      if (tl[r.level] && pick) {
        g.classList.add('pickable');
        g.addEventListener('click', () => pick(r.level));
        g.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); pick(r.level); } });
      }
      svg.append(g);
    });
    return wrap;
  };
}
// Where one level's time went, part by part against the typical level (the
// median of your finished levels the Recorder saw): bars with a tick.
function timeUse(d, level) {
  const tu = d.time_use;
  const t = tu && tu.levels && tu.levels[level];
  if (!t) return null;
  const typ = tu.typical || {};
  const keys = Object.keys(PART_NAME).filter((k) => (t.parts[k] || 0) > 0 || (typ[k] || 0) > 0);
  const max = Math.max(...keys.map((k) => Math.max(t.parts[k] || 0, typ[k] || 0)), 1);
  const lv = d.levels.find((l) => l.level === level) || {};
  return h('div', { class: 'tuse', 'data-level': level },
    h('p', { class: 'tuhead' }, 'Where the time went at ', h('b', { text: `level ${level}` }), ` (pick another level above): ${dur(t.played_s)} played`,
      lv.route_s ? `, ${dur(lv.route_s)} on Polestar’s route` : '', t.ratio != null ? ` (${fmtX(t.ratio)}, ${t.verdict})` : '', '.'),
    h('ul', { class: 'mlist tulist' }, keys.map((k) => h('li', { class: k === 'rest_s' ? 'rest' : k === 'unrecorded_s' ? 'unrec' : null,
      title: k === 'rest_s' || k === 'unrecorded_s' ? (tu.why || {})[k] || null : null },
      h('span', { class: 'mname', text: (tu.names || PART_NAME)[k] }),
      h('span', { class: 'meter c1 withref', role: 'img', 'aria-label': `${dur(t.parts[k])}, typical ${dur(typ[k])}` },
        h('i', { 'width%': ((t.parts[k] || 0) / max) * 100 }),
        typ[k] != null ? h('b', { class: 'ref', 'left%': ((typ[k] || 0) / max) * 100 }) : null),
      h('span', { class: 'mval' }, h('b', { text: dur(t.parts[k] || 0) })),
      h('span', { class: 'mval sub', text: typ[k] != null ? `typical ${dur(typ[k])}` : '' })))),
    legend([['mk c1', `level ${level}`], ['tick', `your typical level (median of ${plural(tu.typical_n || 0, 'level')})`]]));
}
function renderLevels(d) {
  const body = $('#levels .body');
  const lv = d.levels;
  const hd = d.header;
  if (!lv.length) {
    if (hd.at_level_cap) fill(body, h('p', { text: `No level splits were recorded before level ${hd.level}.` }));
    else emptyNote(body, 'No finished level yet.', 'Play to the next level with Polestar on, then /reload.');
    return;
  }
  const tu = d.time_use;
  const done = lv.filter((l) => !l.partial);
  const slowest = done.length ? done.reduce((a, b) => (b.seconds > a.seconds ? b : a)) : null;
  const rp = d.route_pace;
  const span = rp && rp.route_levels && rp.route_levels.length
    ? (rp.route_levels.length === 1 ? `level ${rp.route_levels[0]}` : `levels ${rp.route_levels[0]}-${rp.route_levels[rp.route_levels.length - 1]}`) : null;
  const sel = tu && tu.slowest != null ? tu.slowest : null;
  const selRow = sel != null ? (tu.levels || {})[sel] : null;
  const played = hd.played_total_s || hd.played_s;
  const figs = h('dl', { class: 'kpis' },
    span ? kpi(fmtX(rp.route_ratio), 'Polestar’s route time', `${cap(rp.verdict || '')}, ${span}`) : null,
    selRow ? kpi(dur(selRow.played_s), `level ${sel}, furthest over plan`, selRow.ratio != null ? `${fmtX(selRow.ratio)} its route time` : null)
      : slowest ? kpi(dur(slowest.seconds), `level ${slowest.level}, the slowest`) : null,
    played ? kpi(dur(played), hd.played_total_s ? 'played since level 1' : `played since level ${hd.first_level}`) : null);
  const tuHost = h('div', { class: 'tuhost' });
  const pick = (level) => {
    fill(tuHost, timeUse(d, level));
    document.querySelectorAll('#levels .lvlcol').forEach((g) => g.classList.toggle('sel', +g.dataset.level === level));
  };
  const tones = [...new Map(Object.values((tu && tu.levels) || {}).filter((t) => t.tone).map((t) => [t.tone, t.verdict])).entries()];
  const chart = chartHost('climb', climbColumns(d, tu ? pick : null));
  // The level record: a list a player scans, numbers aligned.
  const gold = lv.some((l) => l.gold);
  const table = h('div', { class: 'tablewrap' }, h('table', { class: 'record' },
    h('thead', {}, h('tr', {}, ['Level', 'Played', 'Route', '× route', 'Kills', 'Quests', 'XP an hour', ...(gold ? ['Gold'] : []), 'Reached'].map((t) => h('th', { text: t })))),
    h('tbody', {}, [...lv].reverse().map((l) => {
      const t = ((tu && tu.levels) || {})[l.level] || {};
      const g = l.gold || {};
      return h('tr', { class: l.partial ? 'partial' : '' },
        h('td', { text: l.level }), h('td', { text: dur(l.seconds) }), h('td', { text: l.route_s ? dur(l.route_s) : '–' }),
        h('td', {}, t.ratio != null ? h('span', { class: 'tone ' + (TONE[t.tone] || ''), text: fmtX(t.ratio) }) : '–'),
        h('td', { text: l.kills ?? '–' }), h('td', { text: l.quests ?? '–' }),
        h('td', { text: l.partial ? 'partly recorded' : l.xp_per_hour ? fmtNum(l.xp_per_hour) : '–' }),
        ...(gold ? [h('td', { title: g.why || null, text: g.net_copper == null ? '–' : `${g.net_copper < 0 ? '−' : '+'}${coinText(Math.abs(g.net_copper))}` })] : []),
        h('td', { text: l.at ? day(l.at) : '' }));
    }))));
  const goldOn = lv.some((l) => l.gold && l.gold.net_copper != null);
  fill(body, figs, chart,
    legend([...tones.map(([tone, words]) => [`mk ${TONE[tone]}`, cap(words)]), lv.some((l) => l.route_s) ? ['tick', 'Polestar’s route time'] : null,
      lv.some((l) => l.partial) ? ['mk partial', 'partly recorded'] : null]),
    tuHost,
    goldOn ? [h('h3', { text: 'Purse change per level' }), chartHost('gold', goldNet(lv))] : null,
    more(h('h3', { text: 'Every level' }), table),
    sourcesLine('Time played per level from Polestar’s splits; a striped column was only partly recorded (tracking started during it). The tick is Polestar’s route time for the level; the colour and its words are the pace against it, as on the Overview.',
      tu ? `Where the time went: the Recorder’s online time at that level, split by what it records (in a dungeon; outside one: fighting, dead, flights and boats, AFK). Questing, moving, town: ${(tu.why || {}).rest_s || ''}.${Object.values(tu.levels || {}).some((t) => t.parts.unrecorded_s > 0) ? ` Not recorded: ${(tu.why || {}).unrecorded_s || ''}.` : ''} The parts add up to the level’s played time.` : null,
      goldOn ? 'Gold per level: the purse between two readings counts in the level of the first, so a level can run to a later one.' : null));
  if (sel != null) pick(sel);
}

// ------------------------------------------------------------ fights

// Kill speed (/api/fights, wowstats/killspeed.py): the server computes every
// number and picks the one line to do; the page words them. The combat log's
// fights first, else the Recorder's combat time per paid kill with that basis
// said, "unknown" only when both are empty. Full view only (no bundle has it).
const secs = (x) => (x == null ? '?' : `${Number(x).toFixed(1)} s`);
const pct = (x) => (x == null ? '?' : `${Math.round(x * 100)}%`);
function fightTable(head, rows) {
  return h('div', { class: 'tablewrap' }, h('table', { class: 'budget' },
    h('thead', {}, h('tr', {}, head.map((t) => h('th', { text: t })))),
    h('tbody', {}, rows.map((r) => h('tr', {}, r.map((v) => h('td', { text: v ?? '' })))))));
}
function fightDo(f) {
  const t = f.do;
  if (!t) return null;
  if (t.rule === 'combatlog') return doLine(t.fix);
  if (t.rule === 'pull_one') {
    return doLine(`Pull one at a time: single pulls took ${secs(t.one.s_per_kill)} a kill, pulls of 2 or more ${secs(t.more.s_per_kill)}.`);
  }
  if (t.rule === 'pull_more') {
    return doLine(`Pull two when the spot allows it: pulls of 2 or more took ${secs(t.more.s_per_kill)} a kill against ${secs(t.one.s_per_kill)} alone, with no death in them.`);
  }
  return null;
}
// Mob level against the kill speed: the server's observation, said whole,
// never a line to do (higher mobs pay more XP a kill).
function mobLine(f) {
  return f.mob_level && f.mob_level.said ? obsLine(`Observation: ${f.mob_level.said}`) : null;
}
// What the sentence says of the newest build's like-for-like damage index:
// the index with the server's word, else why there is none, else that a
// single build has nothing to compare with yet.
function lfSaid(f) {
  const bs = f.builds || [];
  const lf = (bs.slice(-1)[0] || {}).like_for_like;
  if (lf && lf.dps_index != null) return { said: `your damage on like fights is ${idxSaid(lf, 'dps')}`, short: `damage on like fights ${idxSaid(lf, 'dps')}` };
  if (bs.length < 2 || !lf) return { said: 'one talent build so far: nothing to compare yet', short: 'one talent build so far' };
  return { said: `no index against the build before: ${lf.why || 'too few like fights'}`, short: 'no build index: see Fights' };
}
// A talent change on like fights (wowstats.fightmix.like_for_like): one row
// per change, two small panels on their own axes (damage a second, seconds
// a kill), the build before as a ring, the build after as a dot, the
// server's index and word beside them, and what it could use. No index:
// the server's why, in place of the picture.
function buildDumbbells(f) {
  const all = f.builds || [];
  const bs = all.filter((b) => b.like_for_like);
  if (!bs.length) {
    return all.length === 1 ? h('p', { class: 'cnote', text: 'One talent build so far: nothing to compare yet.' }) : null;
  }
  const name = (b) => `${b.spec || ''} ${b.build || ''}`.trim() || 'build';
  const prev = (b) => name(all[all.indexOf(b) - 1] || {});
  // One shared scale: seconds a kill on like fights, before and after (kill
  // speed is the goal; damage is the text beside it).
  // Set from the rows shown (below), so a folded old change can't widen
  // it; its ends and ticks are round seconds.
  let x0 = 0, x1 = 1, st = 1;
  const grid = () => { const out = []; for (let v = x0; v <= x1 + 1e-9; v += st) out.push(v); return out; };
  const m = { l: 8, r: 8 };
  const xs = (W) => (v) => m.l + ((v - x0) / (x1 - x0)) * (W - m.l - m.r);
  const row = (b) => (W) => {
    const lf = b.like_for_like;
    const pair = lf.s_per_kill;
    const H = 28;
    const x = xs(W);
    const svg = svgOf(W, H, `${name(b)} against ${prev(b)}: seconds a kill on like fights`);
    const { wrap, bind } = plot(svg, W);
    for (const t of grid()) {
      svg.append(s('line', { class: 'grid-line', x1: x(t), x2: x(t), y1: 0, y2: H }));
    }
    if (!pair || pair[0] == null || pair[1] == null) return wrap;
    const [a, c] = pair.map(x);
    const g = s('g', { class: 'dumb' }, s('rect', { class: 'hit', x: 0, y: 0, width: W, height: H }),
      s('line', { class: 'stem', x1: a, x2: c, y1: H / 2, y2: H / 2 }),
      s('circle', { class: 'before', cx: a, cy: H / 2, r: 5 }), s('circle', { class: 'after', cx: c, cy: H / 2, r: 5 }));
    bind(g, [`${name(b)}: ${pair[1]} s a kill`, `${prev(b)}: ${pair[0]} s a kill`], c);
    svg.append(g);
    return wrap;
  };
  const axis = (W) => {
    const x = xs(W);
    const svg = svgOf(W, 18, 'Seconds a kill scale');
    for (const t of grid()) {  // the end ticks anchored inward, never clipped
      svg.append(s('text', { class: 'axis', x: x(t), y: 12, 'text-anchor': t === x0 ? 'start' : t >= x1 - 1e-9 ? 'end' : 'middle', text: `${t} s` }));
    }
    return svg;
  };
  const verdict = (lf) => (lf.dps_index != null || lf.index != null
    ? h('span', { class: 'bidx' },
      lf.index != null ? h('span', {}, h('b', { text: `${Number(lf.index).toFixed(2)}×` }), ` time a kill, ${lf.word}`) : null,
      lf.dps_index != null ? h('span', {}, h('b', { text: `${Number(lf.dps_index).toFixed(2)}×` }), ` damage, ${lf.dps_word}`) : null)
    : h('span', { class: 'bidx' }, h('b', { text: 'Can’t tell yet' }), h('span', { class: 'sub', text: lf.why || 'too few like fights' })));
  const used = (lf) => (Array.isArray(lf.fights_used) && Array.isArray(lf.fights)
    ? `${fmtNum(lf.fights_used[1])} of ${fmtNum(lf.fights[1])} like fights (before: ${fmtNum(lf.fights_used[0])} of ${fmtNum(lf.fights[0])})` : '');
  // Rows: the changes with an index, newest first, at most four; the ones
  // without fold into one line (a build changed every level compares nothing).
  const has = (b) => b.like_for_like.dps_index != null || b.like_for_like.index != null;
  const rated = bs.filter(has).reverse();
  const unrated = bs.filter((b) => !has(b));
  const newest = bs[bs.length - 1];
  const shown = rated.slice(0, 4);
  if (!has(newest)) shown.unshift(newest);
  const left = bs.length - shown.length;
  const vals = shown.flatMap((b) => b.like_for_like.s_per_kill || []).filter((x) => x != null);
  if (vals.length) {
    const lo = Math.min(...vals), hi = Math.max(...vals);
    st = [1, 2, 5, 10, 20, 30, 60].find((x) => (hi - lo) / x <= 3) || 60;
    x0 = Math.max(0, Math.floor(lo / st) * st - (lo % st === 0 ? st : 0));
    x1 = Math.ceil(hi / st) * st + (hi % st === 0 ? st : 0);
  }
  const li = (b) => h('li', {},
    h('span', { class: 'bname' }, h('b', { text: name(b) }), h('span', { class: 'sub', text: ` after ${prev(b)}` })),
    has(b) ? chartHost('dbrow', row(b)) : h('span'),
    verdict(b.like_for_like),
    h('span', { class: 'bused sub', text: used(b.like_for_like) }));
  return h('div', { class: 'builds' },
    h('ol', { class: 'blist' }, shown.map(li),
      rated.length ? h('li', { class: 'baxis', 'aria-hidden': 'true' }, h('span'), chartHost('dbrow', axis), h('span', { class: 'sub', text: 'seconds a kill, shorter is faster' })) : null),
    left ? h('p', { class: 'cnote', text: `${plural(left, 'older talent change')}${unrated.length - (has(newest) ? 0 : 1) === left ? ': too few like fights to tell' : ''}.` }) : null,
    rated.length ? legend([['ring', 'build before'], ['dot c1', 'build after']]) : null,
    twin('Talent changes on like fights', ['Build', 'Against', 'Damage index', 'Time a kill index', 'Like fights used'],
      bs.map((b) => [name(b), prev(b), lfText(b.like_for_like, 'dps'), lfText(b.like_for_like, 's'), lfCover(b.like_for_like)])));
}
// Mobs below / at / above your level as one thin segmented bar (the mix's
// band, fightmix.band), each part named with its share.
function mixStrip(mx) {
  const parts = [['below', 'below you', mx.below], ['at', 'at your level', mx.at], ['above', 'above you', mx.above]];
  if (parts.every(([, , v]) => v == null)) return null;
  return h('div', { class: 'mixstrip' },
    h('div', { class: 'seg', role: 'img', 'aria-label': parts.map(([, t, v]) => `${pct(v)} ${t}`).join(', ') },
      parts.filter(([, , v]) => v).map(([k, , v]) => h('i', { class: 'p-' + k, 'width%': v * 100 }))),
    h('ul', { class: 'clegend' }, parts.map(([k, t, v]) => h('li', {}, h('i', { class: 'sw p-' + k }), h('b', { text: pct(v) }), ` ${t}`))));
}
// A list a player scans, each row with a bar: pull sizes (fights per size,
// with its seconds a kill and deaths beside).
function pullList(rows) {
  if (!rows.length) return null;
  const max = Math.max(...rows.map((r) => r.fights || 0), 1);
  return h('ul', { class: 'mlist' }, rows.map((r) => h('li', {},
    h('span', { class: 'mname', text: r.label || String(r.attackers) }),
    meter((r.fights || 0) / max, 'c1', `${fmtNum(r.fights)} fights`),
    h('span', { class: 'mval' }, h('b', { text: fmtNum(r.fights) }), ' fights'),
    h('span', { class: 'mval' }, h('b', { text: r.s_per_kill == null ? '–' : secs(r.s_per_kill) }), ' a kill'),
    h('span', { class: 'mval' + (r.deaths ? ' warn' : '') }, h('b', { text: fmtNum(r.deaths) }), r.deaths === 1 ? ' death' : ' deaths'))));
}
// Columns of seconds a kill over a category (level, mob level), the fights
// behind each in the tooltip and under the axis when there is room.
function speedColumns(rows, label, caption) {
  return (W) => {
    const got = rows.filter((r) => r.s_per_kill != null);
    if (!got.length) return null;
    const H = 150;
    const m = { l: 34, r: 4, t: 10, b: 34 };
    const tk = ticks(Math.max(...got.map((r) => r.s_per_kill)), 3, [5, 10, 15, 20, 30, 60]);
    const top = tk[tk.length - 1];
    const y = (v) => m.t + (H - m.t - m.b) * (1 - v / top);
    const band = (W - m.l - m.r) / rows.length;
    const bw = Math.min(24, band * 0.62);
    const svg = svgOf(W, H, caption);
    const { wrap, bind } = plot(svg, W);
    for (const v of tk) {
      svg.append(s('line', { class: 'grid-line', x1: m.l, x2: W - m.r, y1: y(v), y2: y(v) }),
        s('text', { class: 'axis', x: m.l - 6, y: y(v) + 4, 'text-anchor': 'end', text: `${v}s` }));
    }
    const every = Math.max(1, Math.ceil(28 / band));
    rows.forEach((r, i) => {
      const cx = m.l + band * (i + 0.5);
      const g = s('g', { class: 'col' }, s('rect', { class: 'hit', x: cx - band / 2, y: m.t, width: band, height: H - m.t - m.b }));
      if (r.s_per_kill != null) g.append(s('path', { class: 'mk c1', d: colPath(cx - bw / 2, bw, y(0), y(r.s_per_kill)) }));
      if (i % every === 0) g.append(s('text', { class: 'axis', x: cx, y: H - 19, 'text-anchor': 'middle', text: label(r) }));
      if (i % every === 0 && band >= 26) g.append(s('text', { class: 'axis n', x: cx, y: H - 4, 'text-anchor': 'middle', text: fmtNum(r.fights) }));
      bind(g, [r.s_per_kill == null ? 'too few kills' : `${secs(r.s_per_kill)} a kill`, label(r, true),
        `${fmtNum(r.fights)} fights` + (r.dps != null ? `, ${r.dps.toFixed(1)} damage a second` : '')], cx);
      svg.append(g);
    });
    return wrap;
  };
}
function renderFights(f) {
  const box = $('#fights');
  if (!box) return;
  const body = box.querySelector('.body');
  box.hidden = false;
  if (!f) { fill(body, h('p', { class: 'empty', text: 'Kill speed can’t be read right now. Reload the page in a minute.' })); return; }
  const tip = fightDo(f);
  const kids = [];
  // A mix with neither a level gap nor a pull size (fights logged before
  // the fight context) says nothing: the block reads without one.
  const mixed = f.mix && (f.mix.level_gap != null || f.mix.pull_creatures != null);
  if (f.basis === 'combatlog') {
    const mx = f.mix || {};
    // No kill speed without its mix (owner, 2026-11-30): the level gap and
    // the pull size stand beside it, and the build index under it.
    kids.push(tip, h('dl', { class: 'kpis' },
      kpi(secs(f.s_per_kill), 'a kill', `over ${fmtNum(f.fights)} fights since ${day(f.since)}`),
      // At most three figures closed (owner, 2026-11-30): with the mix,
      // damage a second shows in the talent-change panels instead.
      mixed ? null : kpi(f.dps == null ? '–' : fmtNum(f.dps), 'damage a second', f.dps == null ? 'no damage in these fights' : 'while hitting, pets included'),
      mixed ? kpi(mx.level_gap == null ? '–' : `${mx.level_gap > 0 ? '+' : ''}${Number(mx.level_gap).toFixed(1)}`, 'levels, mobs against you',
        mx.level_gap == null ? 'no mob level in these fights' : null) : null,
      mixed ? kpi(mx.pull_creatures == null ? '–' : Number(mx.pull_creatures).toFixed(1), 'mobs a pull',
        mx.multi_pull == null ? 'no pull size in these fights' : `${pct(mx.multi_pull)} of pulls 2 or more`) : null),
    mixed ? mixStrip(mx) : null,
    h('h3', { text: 'Since each talent change, on like fights' }),
    buildDumbbells(f),
    mobLine(f));
    const pl = f.by_pull || [];
    const lv = f.by_level || [];
    const mb = f.by_mob || [];
    const chain = mixed && mx.in_chain != null ? h('dl', { class: 'kpis small' },
      kpi(pct(mx.in_chain), 'of fights in a chain', `${Number(mx.chain_fights).toFixed(1)} fights a chain`),
      mx.ready_stops == null ? null : kpi(fmtNum(mx.ready_stops), 'stops while ready to pull', mx.ready_stops ? `${dur(mx.ready_stop_s)} in all` : null),
      mx.gap_before_s == null ? null : kpi(secs(mx.gap_before_s), 'between fights', 'the median')) : null;
    const grid = h('div', { class: 'fgrid' },
      pl.length ? h('section', {}, h('h3', { text: 'Pull size' }), pullList(pl)) : null,
      chain ? h('section', {}, h('h3', { text: 'Chain pulls' }), chain) : null,
      lv.length ? h('section', {}, h('h3', { text: 'Seconds a kill by your level' }),
        chartHost('cols', speedColumns(lv, (r, long) => (long ? `Level ${r.level}` : String(r.level)), 'Seconds a kill by your level')),
        twin('By level', ['Level', 'Fights', 'Kills', 'A kill', 'Damage a second'], lv.map((r) => [r.level, fmtNum(r.fights), fmtNum(r.kills), secs(r.s_per_kill), r.dps == null ? '' : r.dps.toFixed(1)]))) : null,
      mb.length ? h('section', {}, h('h3', { text: 'Seconds a kill by mob level against yours' }),
        chartHost('cols', speedColumns(mb, (r, long) => (long ? `Mobs ${r.vs > 0 ? '+' : ''}${r.vs} against you` : `${r.vs > 0 ? '+' : ''}${r.vs}`), 'Seconds a kill by mob level against yours')),
        twin('By mob level', ['Mob level against yours', 'Fights', 'A kill', 'Damage a second'], mb.map((r) => [r.vs, fmtNum(r.fights), secs(r.s_per_kill), r.dps == null ? '' : r.dps.toFixed(1)]))) : null);
    // The rest of the mix, and the openers: lists a player scans.
    const op = (f.openers || []).map((r) => [r.opener, fmtNum(r.fights), r.s_per_kill == null ? 'under 5 fights' : secs(r.s_per_kill)]);
    const rest = mixed ? [
      ['Damage a second, all fights', f.dps == null ? 'no damage in these fights' : fmtNum(f.dps)],
      ['With an elite', pct(mx.elite)], ['Grouped', pct(mx.grouped)],
      ['Your health at the pull', mx.hp_start_pct == null ? '–' : `${Math.round(mx.hp_start_pct)}%`],
      ...(mx.creature_hp != null ? [['A mob’s health', fmtNum(mx.creature_hp)]] : []),
      ...(mx.aoe_pull != null ? [['Area pulls', pct(mx.aoe_pull)]] : []),
      ...(mx.long_cooldown != null ? [['With a long cooldown', pct(mx.long_cooldown)]] : []),
      ...(mx.self_heal_cast != null ? [['You healed yourself', pct(mx.self_heal_cast)]] : []),
      ...(mx.healed_by_others != null ? [['Healed by someone else', pct(mx.healed_by_others)]] : []),
      ...(mx.healer != null ? [['As the healer', pct(mx.healer)]] : []),
      ...(mx.pet != null ? [['With your pet', pct(mx.pet)]] : []),
      ...(mx.pet_damage_share != null ? [['Your pet’s damage', pct(mx.pet_damage_share)]] : []),
      ...(mx.finishers_per_fight != null ? [['Finishers a fight', Number(mx.finishers_per_fight).toFixed(1)]] : []),
      ...(mx.power || []).map((p) => [`${cap(String(p.type).replace('_', ' '))} at the pull`, p.start_pct != null ? `${Math.round(p.start_pct)}%` : p.means || '–'])] : [];
    kids.push(more(grid,
      rest.length ? [h('h3', { text: 'The rest of the mix' }), h('dl', { class: 'kv' }, rest.flatMap(([k, v]) => [h('dt', { text: k }), h('dd', { text: v })]))] : null,
      op.length ? [h('h3', { text: 'First spell of the fight' }), fightTable(['First spell', 'Fights', 'A kill'], op),
        h('p', { class: 'sub', text: 'You pick the opener for the mob, so a faster one is no proof it is better.' })] : null));
    const cov = f.coverage || {};
    kids.push(sourcesLine(
      'From the combat log, with Advanced Combat Logging. A fight runs from the first damage dealt or taken to the last; 6 s with neither ends it.',
      'A kill: the seconds in fights over the kills in them. Damage a second: your damage, pets included, over the seconds you were hitting.',
      cov.gaps ? `The combat log was off for part of your play (${cov.gaps} stretch${cov.gaps === 1 ? '' : 'es'} of kills outside every fight): those kills aren’t in these numbers.` : null,
      `A line to do comes only from a rule with its evidence: ${f.min_fights} fights on each side and ${Math.round(f.gap * 100)}% or more apart.`,
      mixed ? 'Like fights: the same level gap, pull size, elite or not, grouped or not and pet or not on both sides of a talent change, each side weighted by both sides’ fights there; with under half of a side’s fights in such pairs there is no index. Mobs within 2 levels count as at your level. Two builds are also two stretches of play, with other levels, zones and gear: no proof the build did it.' : null,
      mixed && mx.in_chain != null ? 'A chain: fights 20 s or less apart. Ready: the chain ended with your health and power at least what your chained pulls started with; a stop while ready can be travel or a choice.' : null));
  } else if (f.basis === 'recorder') {
    const r = f.recorder || {};
    kids.push(tip, h('dl', { class: 'kpis' },
      kpi(secs(f.s_per_kill), 'in combat a kill', 'counted by Polestar Recorder'),
      kpi(fmtNum(r.pulls), 'pulls'), kpi(secs(r.pull_s_median), 'a typical pull')),
    h('p', { class: 'cnote', text: 'No fight in the combat log yet: turn on Advanced Combat Logging for damage, mob levels and pull sizes, and a comparison across talent changes.' }),
    sourcesLine('Polestar Recorder’s seconds in combat over the kills that paid XP, outside instances. Those seconds hold the runs between mobs while still in combat, so it reads slower than the combat log would, and a change in your damage barely shows in it.'));
  } else {
    kids.push(h('p', { class: 'empty', text: 'Kill speed: unknown. No fight in the combat log and no combat record from Polestar Recorder yet.' }), tip);
  }
  fill(body, ...kids);
  overviewKill(f);
}
// A key figure: the value big, what it is under it, a note under that.
function kpi(value, label, note) {
  // dt before dd as the markup wants; the value shows first (app.css .kpis order).
  return h('div', {}, h('dt', { text: label }), h('dd', {}, value), note ? h('dd', { class: 'knote', text: note }) : null);
}
// The like-for-like index (B over A on the same mix of fights) and what it
// could use, as the server gives them; '–' where nothing came before. An
// index always with the server's plain word (wowstats.fightmix.index_word).
const idxOf = (lf, kind) => (kind === 'dps' ? [lf.dps_index, lf.dps_word] : [lf.index, lf.word]);
// "0.99× the build before: flat"
function idxSaid(lf, kind) { const [x, w] = idxOf(lf, kind); return `${Number(x).toFixed(2)}× the build before: ${w}`; }
function lfText(lf, kind) {
  if (!lf) return '–';
  const [x, w] = idxOf(lf, kind);
  return x != null ? `${Number(x).toFixed(2)}×, ${w}` : (lf.why || 'too few like fights');
}
function lfCover(lf) {
  const u = lf && lf.fights_used;
  const n = lf && lf.fights;
  if (!Array.isArray(u) || !Array.isArray(n)) return '–';
  return `${fmtNum(u[1])} of ${fmtNum(n[1])} (before: ${fmtNum(u[0])} of ${fmtNum(n[0])})`;
}
async function loadFights(name) {
  const current = latestRequest('fights');
  let f = null;
  try { f = await getJSON(api('fights', { name })); } catch (e) { f = null; }
  if (!current()) return;
  state.fights = f && f.char === name ? f : null;
  renderFights(state.fights);
}

// ------------------------------------------------------------ zones

function barRows(items, { name, sub, value, valueSub, cls }) {
  const max = Math.max(...items.map(value), 1);
  return h('ul', { class: 'rows' }, items.map((it) =>
    h('li', {},
      h('span', { class: 'name', title: name(it) }, name(it), sub ? h('small', { text: sub(it) }) : null),
      h('div', { class: 'track' }, h('div', { class: 'fill' + (cls ? ' ' + cls : ''), 'width%': (value(it) / max) * 100 })),
      h('span', { class: 'val' }, valueSub ? [valueSub(it)[0], h('small', { text: valueSub(it)[1] })] : value(it)))));
}

function renderZones(d) {
  const body = $('#zones .body');
  const z = d.zones;
  if (!z.length) {
    emptyNote(body, 'No zone times yet.', RECORDER_ON);
    return;
  }
  const total = z.reduce((a, b) => a + b.secs, 0);
  const top = z[0];
  fill(body,
    headline(`${top.zone} took ${Math.round((top.secs / total) * 100)}% of ${dur(total)} in ${z.length} zones.`),
    more(barRows(z.slice(0, 12), {
      name: (r) => r.zone, value: (r) => r.secs,
      valueSub: (r) => [dur(r.secs), `${r.visits} visit${r.visits === 1 ? '' : 's'}`],
    }),
    z.length > 12 ? h('p', { class: 'empty', text: `And ${z.length - 12} more, ${dur(z.slice(12).reduce((a, b) => a + b.secs, 0))} together.` }) : null));
}

// ------------------------------------------------------------ guide

function renderGuide(d) {
  const body = $('#guide .body');
  const st = d.steps;
  if (!st.total && !st.skipped.length) {
    emptyNote(body, 'No guide steps yet.', 'Follow a Polestar guide with Polestar Recorder on, then /reload.');
    return;
  }
  const kids = [
    h('h3', { text: 'Slowest steps' }),
    h('ul', { class: 'list' }, st.slowest.slice(0, 8).map((a) =>
      h('li', {},
        h('div', {}, `Step ${a.step}` + (a.title ? `: ${a.title}` : ''),
          st.guides.length > 1 ? h('span', { class: 'tag', text: a.guide_title || a.guide, title: a.guide }) : null,
          h('div', { class: 'sub', text: a.zone || '' })),
        h('div', { class: 'r' }, dur(a.secs),
          h('div', { class: 'sub', text: st.median_s ? `${(a.secs / st.median_s).toFixed(1)}× a typical step` : '' }))))),
  ];
  kids.push(h('h3', { text: 'Skipped' }));
  if (!st.skipped.length) {
    kids.push(h('p', { class: 'empty', text: 'None: every step was reached in order.' }));
  } else {
    kids.push(h('ul', { class: 'list' }, st.skipped.slice(0, 8).map((sk) =>
      h('li', {},
        h('div', {}, sk.steps.length === 1 ? `Step ${sk.steps[0]}` : `Steps ${sk.steps[0]} to ${sk.steps[sk.steps.length - 1]}`,
          st.guides.length > 1 ? h('span', { class: 'tag', text: sk.guide_title || sk.guide, title: sk.guide }) : null,
          h('div', { class: 'sub', text: (sk.how === 'jumped' ? 'jumped past' : 'skipped in the guide') + (sk.zone ? ` in ${sk.zone}` : '') })),
        h('div', { class: 'r sub', text: when(sk.t) })))));
  }
  if ((st.picks || []).length) {
    // Picking or switching guide: not a step, listed on its own.
    kids.push(h('h3', { text: 'Guides picked' }),
      h('ul', { class: 'list' }, st.picks.slice(0, 6).map((pk) =>
        h('li', {}, h('div', {}, `Picked guide ${pk.title}`), h('div', { class: 'r sub', text: when(pk.t) })))));
  }
  fill(body, headline(`${fmtNum(st.total)} steps done, a typical one in ${st.median_s ? dur(st.median_s) : '?'}, ${fmtNum(st.skipped_total)} skipped.`),
    more(kids));
}

// ------------------------------------------------------------ dungeons

// The public view: which dungeon, when, at what level (redact.PUBLIC).
// The full view and /zogzog/: one block per dungeon that matters to the
// character (wowstats/plan/dungeonview.py), what it holds for him and what a
// trip is worth, coloured by that whole value. The runs show until that
// answer comes (it reads every event, so it can take a while), and stay if
// it can't come.
function renderDungeons(d) {
  const body = $('#dungeons .body');
  const runs = d.dungeons;
  if (!PUBLIC && state.dungeons && state.dungeons.char === state.char) return;  // the panel is drawn already
  $('#dungeons').classList.remove('wide');
  if (!runs.length) {
    if (!PUBLIC) {
      fill(body, h('p', { class: 'sub loading', text: 'Reading what each dungeon holds for you…' }));
      return;
    }
    emptyNote(body, 'No dungeon runs yet.', 'Polestar records each instance run (time and XP); the first one shows up here once the shipper sends it.');
    return;
  }
  fill(body,
    PUBLIC ? null : h('p', { class: 'sub loading', text: 'Reading what each dungeon holds for you…' }),
    h('ul', { class: 'list' }, runs.slice(0, 20).map((r) => h('li', {},
      h('div', {}, r.name, r.level ? h('span', { class: 'tag', text: `level ${r.level}` }) : null),
      h('div', { class: 'r sub', text: day(r.t) })))));
}

// It reads the planner's inputs (every event of the character): once on
// load, then at most every ten minutes, not on each "Show" of new data.
const DUNGEONS_EVERY_MS = 10 * 60 * 1000;
async function loadDungeons(name) {
  const current = latestRequest('dungeons');
  if (state.dungeons && state.dungeons.char === name && Date.now() - state.dungeonsAt < DUNGEONS_EVERY_MS) return;
  let d = null;
  try { d = await getJSON(api('dungeons', { name }), { panel: $('#dungeons .body'), what: 'what each dungeon holds for you' }); } catch (e) { d = null; }
  if (!current() || !d || !d.available) return;  // the runs stay
  state.dungeons = d;
  state.dungeonsAt = Date.now();
  renderDungeonPanel(d);
}

// A link to the game database's page (wowstats/links.py builds the URLs,
// only the full view's and /zogzog/'s answers carry them): a new tab, no
// referrer, none of its scripts on this page. The public code never names
// the site (a public-view test checks it).
function whLink(url, text, cls) {
  if (!url) return h('span', { class: cls || null, text });
  return h('a', { href: url, target: '_blank', rel: 'noopener noreferrer', referrerpolicy: 'no-referrer',
    class: 'wh' + (cls ? ' ' + cls : ''), text });
}
// Next to an item (its name is the tooltip's button): a small mark.
function whMark(url, label) {
  if (!url) return null;
  return h('a', { href: url, target: '_blank', rel: 'noopener noreferrer', referrerpolicy: 'no-referrer',
    class: 'whx', title: `${label} on ${new URL(url).hostname.replace(/^www\./, '')}`, 'aria-label': `${label}, its database page` },
  s('svg', { viewBox: '0 0 24 24', 'aria-hidden': 'true', fill: 'none', stroke: 'currentColor', 'stroke-width': 1.8,
    'stroke-linecap': 'round', 'stroke-linejoin': 'round' }, s('path', { d: 'M14 4h6v6 M20 4l-9 9 M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5' })));
}

const WHERE = { worn: 'worn', bags: 'in your bags', bank: 'in your bank', looted: 'looted', reward: 'quest reward' };
const cap = (t) => (t ? t[0].toUpperCase() + t.slice(1) : '');
const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;

function dropSource(it, dungeon, quests) {
  const best = it.drops[0];
  if (best) {
    return h('span', { class: 'src' }, best.boss ? whLink(best.url, best.boss) : 'trash',
      best.chance_pct != null ? ` ${best.chance_pct}%` : ', drop chance unknown',
      // A wing (Scarlet Monastery's Library), not the dungeon's own name again.
      best.wing && best.wing !== dungeon && best.wing.includes(':') ? h('span', { class: 'sub', text: `, ${best.wing.split(':').pop().trim()}` }) : null,
      best.summon ? h('span', { class: 'sub', text: `, ${best.summon}` }) : null,
      it.drops.length > 1 ? h('span', { class: 'sub', text: ` +${it.drops.length - 1} more` }) : null);
  }
  // A quest's reward: which quest, and the next thing to do for it.
  const q = (quests || []).find((x) => it.quests.includes(x.quest_id));
  if (!q) return it.quests.length ? h('span', { class: 'src', text: 'quest reward' }) : null;
  const giver = q.starts[0];
  return h('span', { class: 'src' }, 'reward of ', whLink(q.url, q.name),
    q.state === 'open' ? (q.complete ? ': complete, hand it in' : ': in your log')
      : q.state === 'new' && giver ? [': pick it up from ', npcs([giver])] : '');
}

function dropRow(it, dungeon, quests) {
  return h('li', { class: 'dgdrop ' + it.state },
    h('div', { class: 'dgitem' }, itemChip(it), whMark(it.url, it.name), it.state === 'missing' ? fitEl(it.fit) : null),
    h('div', { class: 'dgmeta' },
      it.state === 'missing'
        ? h('span', { class: 'gain', text: upLine(it) })
        : h('span', { class: 'own', text: ownText(it) || 'yours' }),
      dropSource(it, dungeon, quests)));
}

// An item he has: where, and when it beats what he wears, the step to take.
function ownText(x) {
  const up = x.gain > 0 && HELD[x.where];
  return up ? `${HELD[x.where].toLowerCase()}, ${upLine(x)}` : WHERE[x.where] || '';
}

// A quest's reward is listed under the quests' rewards, not as a drop.
const questOnly = (x) => !x.drops.length && x.quests.length;

// A dungeon whose loot only the research notes list (wowstats/plan/kbloot.py):
// each drop and its boss, the ones made for him first. No gain: nothing
// scores them. An icon only when the item is known by its ID.
function kbDropRow(x) {
  const stats = (x.stats || []).join(', ');
  return h('li', { class: 'dgdrop missing' + (x.item_id ? '' : ' nochip') },
    h('div', { class: 'dgitem' }, x.item_id ? [itemChip(x), whMark(x.url, x.name)] : h('span', { class: 'iname', text: x.name })),
    h('div', { class: 'dgmeta' },
      x.item_level ? h('span', { class: 'src', text: `item level ${x.item_level}` }) : null,
      x.armour ? h('span', { class: 'pill', text: x.armour }) : null,
      x.boss ? h('span', { class: 'src', text: x.boss }) : null),
    stats ? h('div', { class: 'dgstats sub', text: stats }) : null);
}

function kbDrops(b) {
  const mine = b.kb_drops.filter((x) => x.fit);
  const shown = mine.slice(0, b.drops_shown || 3);
  const rest = [...mine.slice(shown.length), ...b.kb_drops.filter((x) => !x.fit)];
  return h('div', { class: 'dgsec' },
    h('h4', { text: mine.length ? 'Drops for you' : 'Drops' }),
    shown.length ? h('ul', { class: 'dgdrops' }, shown.map(kbDropRow)) : h('p', { class: 'sub', text: 'None made for your class and spec.' }),
    rest.length ? h('details', { class: 'dgmore' }, h('summary', { text: shown.length ? `${rest.length} more` : plural(rest.length, 'drop') }),
      h('ul', { class: 'dgdrops' }, rest.map(kbDropRow))) : null);
}

function dungeonDrops(b, level, inv) {
  if (!b.drops.length && (b.kb_drops || []).length) return kbDrops(b);
  const missing = b.drops.filter((x) => x.state === 'missing' && !questOnly(x));
  const mine = b.drops.filter((x) => x.state === 'obtained');
  const shown = missing.slice(0, b.drops_shown || 3);
  const rest = missing.slice(shown.length);
  if (!b.drops.length || (!missing.length && !mine.length)) {
    return (b.quest_rewards || []).length ? null : h('p', { class: 'sub', text: 'Nothing in its loot beats what you wear.' });
  }
  return h('div', { class: 'dgsec' },
    h('h4', { text: 'Drops for you' }),
    shown.length ? h('ul', { class: 'dgdrops' }, shown.map((x) => dropRow(x, b.name, b.quests))) : h('p', { class: 'sub', text: 'Nothing missing: you have every upgrade it drops.' }),
    rest.length ? h('details', { class: 'dgmore' }, h('summary', { text: `${rest.length} more` }),
      h('ul', { class: 'dgdrops' }, rest.map((x) => dropRow(x, b.name, b.quests)))) : null,
    mine.length ? h('div', { class: 'dgmine' }, h('span', { class: 'sub', text: 'Already yours:' }),
      mine.map((x) => h('span', { class: 'dgown' }, itemChip(x), h('span', { class: 'sub', text: ownText(x) })))) : null,
    mine.some((x) => x.where === 'looted') && !inv
      ? h('p', { class: 'sub note', text: 'Bags and bank weren’t reported, so “looted” may mean sold since.' }) : null);
}

// The upgrades its quests pay (wowstats/plan/dungeonview.py quest_rewards):
// the item and its gain, the quest and who gives it; three in sight.
function rewardRow(r) {
  const q = r.quest;
  const giver = (q.starts || [])[0];
  return h('li', { class: 'dgdrop missing' },
    h('div', { class: 'dgitem' }, itemChip(r), whMark(r.url, r.name)),
    h('div', { class: 'dgmeta' },
      h('span', { class: 'gain', text: upLine(r) }),
      h('span', { class: 'src' }, 'from ', whLink(q.url, q.name || `quest ${q.quest_id}`),
        q.state === 'open' ? (q.complete ? ': complete, hand it in' : ': in your log')
          : giver ? [': pick it up from ', npcs([giver])] : '',
        r.of > 1 ? h('span', { class: 'sub', text: ` (the best of ${r.of} for you)` }) : null)));
}
function dungeonRewards(b) {
  const rw = b.quest_rewards || [];
  if (!rw.length) return null;
  const shown = rw.slice(0, b.drops_shown || 3);
  const rest = rw.slice(shown.length);
  return h('div', { class: 'dgsec' },
    h('h4', { text: 'Quest rewards you could use' }),
    h('ul', { class: 'dgdrops' }, shown.map(rewardRow)),
    rest.length ? h('details', { class: 'dgmore' }, h('summary', { text: `${rest.length} more` }),
      h('ul', { class: 'dgdrops' }, rest.map(rewardRow))) : null);
}

// Where someone stands, from the sources (wowstats/plan/dungeonview.py
// place()): "Ashenvale 14.5, 14.2", "inside Blackfathom Deeps", or nothing.
function at(p) {
  if (!p) return null;
  if (p.inside) return `inside ${p.inside}`;
  if (!p.zone) return null;
  return `${p.zone} ${p.x}, ${p.y}` + (p.spawns > 1 ? ` (one of ${p.spawns} spots)` : '');
}

function npcs(list) {
  // A quest an item starts: the item, linked; someone: name, link, place.
  return list.flatMap((w, i) => {
    const where = at(w);
    return [i ? ', or ' : '', w.kind === 'item' ? h('span', {}, 'the item ', whLink(w.url, w.name)) : whLink(w.url, w.name),
      where ? h('span', { class: 'at', text: w.inside ? ` ${where}` : ` in ${where}` }) : null];
  });
}

function questRefs(list) {
  return list.flatMap((q, i) => [i ? (q.any ? ' or ' : ', ') : '', whLink(q.url, q.name || `quest ${q.quest_id}`),
    q.state === 'open' ? ' (in your log)' : '']);
}

// How to get the prerequisite, in one line: who gives it, or the item that
// starts it and what drops that, or where it lies (an object in the world,
// often named like the item: never "X drops from X"); without data the
// quest link above stands.
function needHow(needs) {
  const n = needs.find((x) => x.state === 'new'
    && ((x.starts || []).length || (x.drops || []).length || (x.found || []).length || x.objective_at));
  if (!n) return null;
  const spot = n.objective_at && h('span', { class: 'at', text:
    `the objective is near ${n.objective_at.zone} ${n.objective_at.x}, ${n.objective_at.y} (your ForeverDB records)` });
  const item = (n.starts || []).find((w) => w.kind === 'item');
  if (item && (n.drops || []).length) return h('span', {}, ': ', whLink(item.url, item.name), ' drops from ', npcs(n.drops.slice(0, 2)), spot ? [', ', spot] : null);
  const o = item && (n.found || [])[0];
  if (o) {
    const where = at(o);
    const on = o.name && o.name !== item.name ? [' on ', whLink(o.url, o.name)] : [];
    if (on.length || where) {
      return h('span', {}, ': the item ', whLink(item.url, item.name), ', found', on,
        where ? (o.inside ? ` ${where}` : ` in ${where}`) : null, spot ? [', ', spot] : null);
    }
  }
  if ((n.starts || []).length) return h('span', {}, ': from ', npcs(n.starts.slice(0, 2)), spot ? [', ', spot] : null);
  return spot ? h('span', {}, ': ', spot) : null;
}

// What stops a quest now: his level, a quest to hand in first.
function questBlock(q, level) {
  const why = [];
  if (q.pickup_unknown) why.push('no confirmed pickup for your character');
  if (q.prerequisite_unavailable) why.push('no eligible prerequisite');
  if (q.state === 'new' && q.min_level > level) why.push(`needs level ${q.min_level}`);
  if (q.needs && q.needs.length) {
    why.push(h('span', {}, 'needs ', questRefs(q.needs), ' first', needHow(q.needs)));
  }
  if (!why.length) return null;
  return h('div', { class: 'block-why' }, 'Blocked: ', why.flatMap((w, i) => [i ? '; ' : '', w]));
}

const QSTATE = { open: 'in your log', new: 'not picked up', done: 'done' };
function questRow(q, level, deferred) {
  const where = [];
  if (q.starts.length) where.push(h('span', {}, 'from ', npcs(q.starts)));
  if (q.ends.length && !(q.starts.length === 1 && q.ends.length === 1 && q.starts[0].id === q.ends[0].id)) {
    where.push(h('span', {}, q.starts.length ? ', back to ' : 'hand in to ', npcs(q.ends)));
  }
  const label = q.state === 'open' && q.complete ? 'complete' : QSTATE[q.state];
  return h('li', { class: 'dgq ' + q.state },
    h('div', { class: 'dgqhead' },
      h('span', { class: 'qs', text: label }),
      whLink(q.url, q.name || `Unknown quest (${q.quest_id})`, 'qn'),
      h('span', { class: 'sub', text: [q.level ? `level ${q.level}` : null,
        q.xp_now ? `${fmtK(q.xp_now)} XP` : null].filter(Boolean).join(', ') })),
    where.length ? h('div', { class: 'sub where' }, where) : null,
    q.state === 'done' ? null : questBlock(q, level),
    q.wings?.other_wings?.length ? h('div', { class: 'block-why', text: [
      q.wings.objectives_here?.length ? cap(q.wings.objectives_here.join(' and ')) + ' here.' : null,
      `Also needs ${q.wings.other_wings.join(' and ')}`].filter(Boolean).join(' ') }) : null,
    deferred ? h('div', { class: 'sub' }, 'Later reward: ', whLink(deferred.url, deferred.name)) : null,
    q.route && q.route !== 'route' ? h('div', { class: 'sub note', text: cap(q.route.replace(`${q.name}: `, '')) }) : null);
}

function dungeonQuests(b, level) {
  const todo = b.quests.filter((q) => q.state !== 'done');
  const done = b.quests.filter((q) => q.state === 'done');
  if (!b.quests.length) return null;
  // Three in sight, the rest folded (open ones lead: dungeonview's order).
  const shown = b.state === 'soon' ? todo : todo.slice(0, 3);
  const more = todo.slice(shown.length);
  const deferred = new Map((b.deferred_quest_rewards || []).map((r) => [r.quest.quest_id, r]));
  const row = (q) => questRow(q, level, deferred.get(q.quest_id));
  const list = todo.length ? [h('ul', { class: 'dgqs' }, shown.map(row)),
    more.length ? h('details', { class: 'dgmore' }, h('summary', { text: `${more.length} more` }),
      h('ul', { class: 'dgqs' }, more.map(row))) : null] : null;
  // A dungeon that hasn't opened yet: its quests folded, for when it does.
  if (b.state === 'soon') {
    return h('div', { class: 'dgsec' }, h('details', { class: 'dgmore' },
      h('summary', { text: `${plural(b.quests.length, 'quest')} there` }), list));
  }
  return h('div', { class: 'dgsec' },
    h('h4', { text: 'Quests' }),
    list,
    done.length ? h('p', { class: 'dgdone' }, h('span', { class: 'sub', text: `Done (${done.length}): ` }),
      done.flatMap((q, i) => [i ? ', ' : '', whLink(q.url, q.name || `quest ${q.quest_id}`)])) : null);
}

function fact(label, value, sub) {
  return h('div', {}, h('dt', { text: label }), h('dd', {}, value, sub ? h('span', { class: 'sub', text: sub }) : null));
}

function dungeonTrip(b) {
  const t = b.trip || {};
  const facts = [];
  // Where the trip's time goes, from his runs there.
  if (t.measured) {
    // A part his runs never had (logged in at the door, no quest there)
    // stays out rather than reading "0s".
    const parts = [['inside', t.inside_s], ['travel', t.travel_s], ['quests', t.quests_s]]
      .filter(([, sec]) => sec > 0).map(([k, sec]) => `${k} ${dur(sec)}`);
    facts.push(fact('Your trips there', dur(t.total_s), parts.join(', ')));
    // The trip's XP with its quests, the ones handed in outside after the run
    // included (City of Dalaran's at the Silverpine grate): said, so the
    // number reads as the trip's and not the instance's alone.
    if (t.xp_per_run) {
      facts.push(fact('XP a trip', fmtK(t.xp_per_run), [t.xp_per_hour ? `${fmtK(t.xp_per_hour)} XP an hour` : null,
        t.quests_outside ? `includes ${plural(t.quests_outside, 'quest')} turned in outside` : null].filter(Boolean).join(', ')));
    }
  }
  if (!b.drops.length && (b.kb_drops || []).length) {
    facts.push(fact('Gear a clear', b.kb_fit ? plural(b.kb_fit, 'drop') : 'none', b.kb_fit ? 'made for you' : 'none made for you'));
  } else {
    // The chance a clear drops one of his upgrades: the points behind
    // expected_gain_per_clear are no scale the item lines use (owner,
    // 2026-11-21: "+19.8" next to "17% → 30% on your wrist").
    // Older saved pages have the source rows but no count of unknown rates.
    let odds = b.gain || {};
    if (odds.unknown_drop_rates == null) {
      const handins = new Set((odds.quests || []).map((q) => q.quest_id));
      const given = new Set((b.quest_rewards || []).filter((r) => handins.has(r.quest.quest_id)).map((r) => r.item_id));
      const drops = b.drops.filter((d) => d.now && d.state === 'missing' && d.drops.length && !given.has(d.item_id));
      odds = { ...odds, ...dropRates(drops.map((d) => itemDropRate(d.drops))) };
    }
    facts.push(fact('Gear a clear', odds.drop_upgrades ? dropChanceText(odds) : 'none',
      odds.drop_upgrades ? (odds.drop_upgrades === 1 ? '1 drop upgrade' : `at least one of ${odds.drop_upgrades} drop upgrades drops`) : 'no missing drops you can wear now'));
    if (odds.upgrades) facts.push(fact('Quest rewards this trip', plural(odds.upgrades, 'upgrade')));
  }
  const kx = killXpFact(b.gain && b.gain.kill_xp);
  if (kx) facts.push(kx);
  if (t.measured) {
    // Each item once at its better sale (wowstats/plan/facts.py sale_value), the number the loop uses too.
    facts.push(fact('Loot a run', coins(t.sale_copper ?? t.vendor_copper),
      [t.sale_ah_copper ? `${priceText(t.sale_ah_copper)} of it if the auctions sell` : null, t.quest_money_copper ? 'plus quest money' : null].filter(Boolean).join(', ')));
  }
  return h('div', { class: 'dgsec' },
    h('h4', { text: 'What a trip is worth' }),
    h('dl', { class: 'dgfacts' }, facts),
  );
}

// A run's kill XP (wowstats/plan/dungeongain.py run_kills): after the
// quests and the gear, and always said as what it is: measured on his runs,
// an estimate, or not enough data yet. Where it comes from stays in the data.
function killXpFact(k) {
  if (!k) return null;
  if (k.label === 'not_enough_data') return fact('Kill XP a run', 'not enough data yet', 'your first run here measures it');
  if (k.xp == null) return null;
  const inside = k.inside_s ? `, ~${dur(Math.max(300, Math.round(k.inside_s / 300) * 300))} inside` : '';
  const what = k.label === 'measured' ? `measured on your runs${inside}` : `estimate${k.per === 'wing' ? ' for a wing' : ''}${inside}`;
  return fact('Kill XP a run', `~${fmtK(k.label === 'measured' ? k.xp : Math.round(k.xp / 100) * 100)}`, what);
}

function dungeonHistory(b) {
  if (!b.history.length) return null;
  return h('details', { class: 'dghist' }, h('summary', { text: `Your runs (${b.history.length})` }),
    h('ul', { class: 'list' }, b.history.map((r) => h('li', {},
      h('div', {}, day(r.t), r.level ? h('span', { class: 'tag', text: `level ${r.level}` }) : null),
      h('div', { class: 'r sub', text: [`${dur(r.inside_s)} inside`, r.xp_kills ? `${fmtK(r.xp_kills)} XP kills` : null,
        r.xp_quests ? `${fmtK(r.xp_quests)} quests` : null,
        r.quests_outside ? `${r.quests_outside} turned in outside` : null].filter(Boolean).join(', ') }),
      partyLine(r)))));
}

// Wowhead's guide for the dungeon, or one per wing (Scarlet Monastery).
function dungeonGuides(b) {
  const gs = b.guides || [];
  if (!gs.length) return null;
  if (gs.length === 1) return h('span', { class: 'sub dgguide' }, whLink(gs[0].url, 'Dungeon guide'));
  return h('span', { class: 'sub dgguide' }, 'Guides: ',
    gs.flatMap((g, i) => [i ? ', ' : '', whLink(g.url, g.name)]));
}

// One dungeon. Worth a run (value high): its card shows two lines, the
// verdict and the next step, the rest behind Details. Any other: one line,
// its verdict ("only if a group is going", "opens at 46"), the whole card
// behind it. The forecast's model note and the ForeverDB.net credit are said
// once, in the panel's Sources line; the card keeps its own credit inside.
function dungeonBlock(b, d) {
  // "opens at N" is the verdict itself for one he can't enter yet.
  // Under Polestar's floor it waits (next: reach a level): not "at your level".
  const waits = (b.next || {}).do === 'level' || !!(b.vs_guide && b.vs_guide.under_floor);
  const tag = b.state === 'run' ? `ran it ${b.history.length}×` : b.state === 'now' && !waits ? 'at your level' : null;
  const verdict = h('p', { class: 'dgverdict' }, h('strong', { text: cap(b.verdict) }), b.why ? `: ${b.why}` : '');
  const rest = [
    b.vs_guide && b.vs_guide.text ? h('p', { class: 'dgvs' }, vsGuide(b.vs_guide, false)) : null,
    b.gain && b.gain.summary ? h('p', { class: 'dggain' }, gainText(b.gain)) : null,
    dungeonWayIn(b),
    tripHandins(b.gain),
    dungeonQuests(b, d.level),
    dungeonRewards(b),
    dungeonDrops(b, d.level, d.inventory_known),
    b.state === 'soon' ? null : dungeonTrip(b),
    dungeonHistory(b),
    // The gains above are ForeverDB.net's scores: its link wherever one shows.
    (b.gain && b.gain.summary) || b.drops.length || (b.quest_rewards || []).length
      ? h('p', { class: 'sub dgcredit' }, creditEl()) : null];
  const head = h('header', { class: 'dghead' },
    h('h3', {}, whLink(b.url, b.name)),
    h('span', { class: 'sub', text: `levels ${b.min}-${b.max}` }),
    dungeonGuides(b),
    tag ? h('span', { class: 'pill', text: tag }) : null);
  if (b.value === 'high') {
    return h('article', { class: `dg v-${b.value}`, 'data-dungeon': b.name }, head, verdict, dungeonNext(b), more(rest));
  }
  return h('details', { class: `dg dgline v-${b.value}`, 'data-dungeon': b.name },
    h('summary', {}, h('b', { class: 'dgname', text: b.name }), h('span', { class: 'sub', text: ` levels ${b.min}-${b.max}: ` }),
      h('span', { class: 'dgv', text: b.verdict })),
    h('div', { class: 'dglinebody' }, head, verdict, dungeonNext(b), rest));
}

// The one next step (dungeonview.next_step), with its place and links.
function dungeonNext(b) {
  const n = b.next || {};
  const q = n.quest_id ? b.quests.find((x) => x.quest_id === n.quest_id) : null;
  const e = b.entrance;
  const goIn = (lead) => (e ? [lead, h('b', { text: placeText(e) }), e.flight ? ` (flight path ${e.flight.name})` : '']
    : [lead.replace(/ at $/, '')]);
  const from = (x) => (x.starts.length ? [' from ', npcs(x.starts)] : '');
  let body = null;
  if (n.do === 'handin' && q) body = ['Hand in ', whLink(q.url, q.name), q.ends.length ? [' to ', npcs(q.ends)] : ''];
  else if (n.do === 'prerequisite') body = ['Finish ', wh('quest', n.quest_id, n.name || `quest ${n.quest_id}`), ' first'];
  else if (n.do === 'other_wings') body = [`Finish the remaining objectives in ${n.where}`];
  else if (n.do === 'pickup' && q) body = ['Pick up ', whLink(q.url, q.name), from(q), ', then ', goIn('go in at ')];
  else if (n.do === 'level') {
    const m = n.meanwhile ? b.quests.find((x) => x.quest_id === n.meanwhile) : null;
    body = [`Reach level ${n.level} (${plural(n.to_go, 'level')} to go)`,
      m ? ['; meanwhile pick up ', whLink(m.url, m.name), from(m)] : ''];
  } else if (n.do === 'join') body = goIn('If a group is already going, join them at ');
  else if (n.do === 'go') body = goIn('Go in at ');
  else if (n.do === 'none') body = ['Nothing to do here: skip it'];
  if (!body) return null;
  return h('p', { class: 'dgnext' }, h('span', { class: 'lbl', text: 'Next' }), h('span', {}, body, '.'));
}

// A place as "Zone x, y", or the zone alone when no source gives the point.
function placeText(e) { return e.x != null ? `${e.zone} ${e.x}, ${e.y}` : e.zone; }

// How to get in: the entrance, the flight path of the character's side
// nearest to it, and the keys. The entrance's source stays in the data.
function dungeonWayIn(b) {
  const e = b.entrance;
  const keys = b.keys || [];
  if (!e && !keys.length) return null;
  return h('div', { class: 'dgway sub' },
    e ? h('div', {}, 'Entrance: ', whLink(b.zone_url || b.url, placeText(e)),
      e.flight ? `; nearest flight path ${e.flight.name}` + (e.flight.x != null ? ` (${e.flight.x}, ${e.flight.y})` : '')
        : '; no flight path of your side on that map',
      e.prep ? `. ${e.prep}` : '') : null,
    keys.map((k) => h('div', {}, cap(k.kind) + ': ', whLink(k.url, k.name),
      k.have ? ', you have it' : k.quests.length ? [', from ', questRefs(k.quests)] : '',
      k.note ? h('span', { class: 'note', text: ` ${k.note}` }) : null)));
}

function renderDungeonPanel(d) {
  const box = $('#dungeons');
  const body = $('#dungeons .body');
  box.classList.add('wide');
  if (!d.dungeons.length) {
    fill(body, h('p', { class: 'empty', text: 'No dungeon in reach yet.' }));
    return;
  }
  const worth = d.dungeons.filter((b) => b.value === 'high');
  const other = d.dungeons.filter((b) => b.value !== 'high');
  const notes = [...new Set(d.dungeons.map((b) => b.gain && b.gain.forecast_note).filter(Boolean))];
  fill(body,
    headline(worth.length
      ? `${worth.length === 1 ? 'One dungeon is' : `${plural(worth.length, 'dungeon')} are`} worth a run now, for ${worth.length === 1 ? 'its' : 'their'} quests and gear.`
      : 'No dungeon is worth a trip of its own right now.'),
    worth.length ? h('div', { class: 'dgs' }, worth.slice(0, 2).map((b) => dungeonBlock(b, d))) : obsLine(),
    // The rest worth a run, then the others (a group needed, opens later): folds, not a page of rows.
    worth.length > 2 ? h('details', { class: 'more dgworth' }, h('summary', { text: `${worth.length - 2} more worth a run` }),
      h('div', { class: 'morebody dgs' }, worth.slice(2).map((b) => dungeonBlock(b, d)))) : null,
    other.length ? h('details', { class: 'more dgothers' }, h('summary', { text: `${plural(other.length, 'other dungeon')}, not worth a trip now` }),
      h('div', { class: 'morebody dglines' }, other.map((b) => dungeonBlock(b, d)))) : null,
    h('p', { class: 'sub dgcredit' }, creditEl()),
    sourcesLine(h('p', { class: 'sub dgnote', text: "Forever's dungeons are worth it for their quests and gear, not for running the same one over and over." }), notes));
}

// ------------------------------------------------------------ deaths

function renderDeaths(d) {
  const body = $('#deaths .body');
  const de = d.deaths;
  const gap = recorderGap(d);
  if (!de.total) {
    const recorder = d.zones.length || d.steps.total || d.flights.count;
    emptyNote(body, 'No deaths recorded.', recorder ? gap || '' : RECORDER_ON);
    return;
  }
  // Over the levels the Recorder saw whole, deaths and levels alike
  // (wowstats/views.py deaths_per_level): none of them, no ratio.
  const pl = de.per_level;
  const worst = Object.entries(de.by_level).sort((a, b) => b[1] - a[1])[0];
  // The Recorder off now is something to do (a status line); a gap in the past is method.
  const offNow = gap && !((((d.coverage || {}).recorder) || {}).gaps || []).length;
  fill(body,
    offNow ? h('p', { class: 'bstatus covnote', role: 'status', text: gap }) : null,
    headline(`${plural(de.total, 'death')}${worst ? `, the most at level ${worst[0]} (${worst[1]})` : ''}${pl ? `, ${pl.value.toFixed(1)} a level` : ''}.`),
    more(barRows(de.by_zone.slice(0, 8), { name: (r) => r.zone, value: (r) => r.n, cls: 'death' }),
    de.recent ? h('h3', { text: 'Most recent' }) : null,
    de.recent ? h('ul', { class: 'list' }, de.recent.slice(0, 6).map((r) =>
      h('li', {}, h('div', {}, r.zone || 'Somewhere', h('div', { class: 'sub', text: r.level ? `level ${r.level}` : '' })),
        h('div', { class: 'r sub', text: when(r.t) })))) : null),
    sourcesLine(pl ? h('p', { class: 'sub perlevel', text: `${pl.value.toFixed(1)} a level, over ${pl.n} level${pl.n > 1 ? 's' : ''} recorded whole by Polestar Recorder.` }) : null,
      gap && !offNow ? h('p', { class: 'sub covnote', text: gap }) : null));
}

// ------------------------------------------------------------ analysis

// The play analysis (wowstats/analysis): the live full view gets every
// finding with its SQL and sources; /zogzog/ gets server-built cards and the
// time per level (no text a model wrote: wowstats/analysis/__init__.py docstring).
// The public site has neither the section nor the data.
async function loadAnalysis(name) {
  const current = latestRequest('analysis');
  const box = $('#analysis');
  if (!box) return;
  const a = await getAnalysis(name);
  if (!current()) return;
  // No analysis yet has its line only where the viewer can act on it: an
  // assistant to ask (the MCP is on) or the server's own timer that will run
  // one. With neither the section stays absent, as it always was (ruling of
  // 2026-11-30: the kit's demo has neither and showed an empty "How you
  // play"). A read that failed (state `unknown`) is always said.
  const st = a && a.analysis_status;
  const canAct = feat('mcp') || Boolean(st && st.refresh && st.refresh.server_timer);
  const said = Boolean(st && (st.state !== 'never_run' || canAct));
  const ok = Boolean(a && (a.available || said) && (!a.char || a.char === name));
  // The nudge card (loadNudge) keeps the block shown on its own.
  const card = $('#nudgebox');
  box.hidden = !ok && !(card && !card.hidden);
  if (ok) renderAnalysis(a, name);
  if (ok && st) setAsk(st.refresh && st.refresh.assistant);
  // The card that says "ask your own assistant" goes while a run of this
  // character goes, the server's or the assistant's (it was drawn before).
  if (ok && st && (st.run || serverRuns(st)) && $('#nudgebox')) $('#nudgebox').hidden = true;
}

function budgetTable(rows) {
  const cols = [['online_s', 'Online'], ['planned_s', 'Route plan'], ['instance_s', 'Dungeons'], ['taxi_s', 'Flights'],
    ['dead_s', 'Dead'], ['afk_s', 'AFK']];
  const have = cols.filter(([k]) => rows.some((r) => r[k]));
  return h('div', { class: 'tablewrap' }, h('table', { class: 'budget' },
    h('thead', {}, h('tr', {}, h('th', { text: 'Level' }), have.map(([, t]) => h('th', { text: t })))),
    h('tbody', {}, rows.map((r) => h('tr', {}, h('td', { text: r.level }),
      have.map(([k]) => h('td', { text: r[k] ? dur(r[k]) : '' })))))));
}

// Out of date (wowstats/mcp/auto.py, Service.age: the server's own
// timer, no model): when it was made, the play since against the
// threshold, the level then and now, and the one way to refresh it. The
// findings below stay, as they were then. Nothing on a fresh one.
// The way to a new one, in the status line. While the server's own run goes
// (this character's: `run`, drive.holder) it never says to ask your own assistant:
// that would be a second driver on one run, and paying for the server's run
// while doing it yourself (2026-11-30).
function serverRuns(s) {
  return Boolean(s && s.run && s.run.by === 'server');
}

function howToRefresh(s) {
  const at = s && s.run ? ` (at ${s.run.at})` : '';
  if (serverRuns(s)) return `The server is refreshing it now${at}.`;
  if (at) return `Your assistant is refreshing it now${at}.`;
  return feat('mcp') ? 'Ask Claude or ChatGPT above to refresh it.' : 'The next analysis refreshes it.';
}

function staleLine(g) {
  if (!g || g.out_of_date === false) return null;
  const lv = g.level_then != null && g.level_now != null && g.level_now !== g.level_then
    ? ` You were level ${g.level_then} then, ${g.level_now} now.` : '';
  const how = howToRefresh(g);
  const head = g.out_of_date
    ? `Out of date: made ${day(g.made_at)}, ${dur(g.played_since_s)} of play ago (it counts as current for ${dur(g.refresh_after_s)}).`
    : `May be out of date: made ${day(g.made_at)}, and the play since can’t be counted: ${g.unknown_why}.`;
  return h('p', { class: 'stale', role: 'status' }, h('strong', { text: head }),
    `${g.out_of_date ? lv : ''} What follows is from then. ${how}`);
}

// Where the analysis stands, in every state (wowstats/mcp/auto.py,
// Service.freshness: one object for this line and the MCP's
// `analysis_status`): current, getting old, out of date, made on older
// analysis data, never run. Owner, 2026-11-30: an answer told him its age
// and the page said nothing until it was out of date.
function statusLine(s) {
  const el = stateLine(s);
  const more = timerSaid(s);
  if (more) el.append(more);
  return el;
}

// When the server's own run comes by itself (no button starts it since the
// owner's call of 30 Nov 2026). Due: the timer is checked when new play
// lands, so the run starts after the next /reload or logout; it waits while
// your own assistant runs one. Nothing while the server's run already goes.
function timerSaid(s) {
  const t = s.refresh && s.refresh.server_timer;
  if (!t || serverRuns(s)) return '';
  const when = t.in_s == null ? `after ${dur(t.after_s)} of play`
    : t.in_s > 0 ? `in about ${dur(t.in_s)} of play` : 'after your next /reload or logout';
  const does = s.state === 'never_run' ? 'runs the first one' : 'refreshes it';
  const waits = feat('mcp') && t.in_s === 0 ? '; it waits while your own assistant runs one' : '';
  return ` The server ${does} itself ${when}, on ${t.you_pay ? 'your own' : `${t.payer}’s`} credit${waits}.`
    + (feat('mcp') ? ' Asking your own assistant is free.' : '');
}

function stateLine(s) {
  const how = howToRefresh(s);
  const mark = (cls, head, rest) => h('p', { class: cls, role: 'status', 'data-state': s.state },
    h('strong', { text: head }), rest);
  // A read that failed is said, never shown as a state it didn't read.
  if (s.state === 'unknown') {
    return mark('stale', 'The analysis couldn’t be read:', ` ${s.unknown_why}.`);
  }
  if (s.state === 'never_run') {
    const n = s.played_s ? `${dur(s.played_s)} of play on record. `
      : s.unknown_why ? `The play on record couldn’t be counted: ${s.unknown_why}. ` : '';
    const first = serverRuns(s) ? `The server is running the first one now${s.run ? ` (at ${s.run.at})` : ''}.`
      : feat('mcp') ? 'Ask Claude or ChatGPT above to run the first one.' : 'The first analysis fills this in.';
    return mark('sub anastate', 'No analysis yet.', ` ${n}${first}`);
  }
  if (s.state === 'out_of_date' || s.state === 'age_unknown') {
    const old = staleLine(s);
    old.dataset.state = s.state;
    return old;
  }
  const since = `${dur(s.played_since_s)} of play since it was made`;
  if (s.state === 'older_version') {
    const v = s.version;
    const age = s.played_since_s != null ? `${since}. `
      : s.unknown_why ? `The play since can’t be counted: ${s.unknown_why}. ` : '';
    return mark('stale', `Made on older analysis data: prepared data ${v.made_on}, the server now serves ${v.now}.`,
      ` ${age}What follows is from then. ${how}`);
  }
  if (s.state === 'getting_old') {
    return mark('sub anastate', 'Getting old:', ` ${since}, out of date at ${dur(s.refresh_after_s)}. ${how}`);
  }
  return mark('sub anastate', 'Current:', ` ${since}, out of date at ${dur(s.refresh_after_s)}.`);
}

// The words for your own assistant, under the status line: where the viewer
// can act on them (an assistant with the wow connector: the MCP is on), never
// on a published page, and never while the server's own run goes (a second
// driver on one run).
function promptRow(st) {
  const text = st && st.refresh && st.refresh.assistant;
  if (!text || PUBLIC || STATIC || !feat('mcp') || serverRuns(st) || st.run) return null;
  const card = $('#nudgebox');
  if (card && !card.hidden && card.querySelector('code')) return null;  // the card has them
  return h('div', { class: 'anaprompt' },
    h('p', { class: 'sub', text: 'Or paste this in your own assistant (Claude, ChatGPT, any with the wow connector):' }),
    copyRow(text));
}

function renderAnalysis(a, name) {
  const body = $('#analysis .body');
  const st = a.analysis_status;
  // Where it stands: a status line only when there is something to do (out
  // of date, older data, getting old, never run, a read that failed, a run
  // going); "Current" goes to the Sources line.
  const head = st && st.state !== 'current' ? [statusLine(st), promptRow(st)] : [];
  if (!a.available) {  // no analysis kept at all: the status and the ways to a first one
    fill(body, st ? [statusLine(st), promptRow(st)] : []);
    return;
  }
  // Owner, 2026-11-18: everything shown is actionable. To-dos are cards
  // (what, where, what blocks it, the next step); a finding with nothing to
  // act on is an observation, smaller and apart.
  const steps = (x) => [x.where ? ['Where', x.where] : null, x.blocked_by ? ['Blocked by', x.blocked_by] : null,
    x.next_step ? ['Next step', x.next_step] : null].filter(Boolean);
  const stepList = (x) => {
    const sl = steps(x);
    return sl.length ? h('dl', { class: 'steps' }, sl.map(([k, v]) => h('div', { class: 'step-' + k.split(' ')[0].toLowerCase() },
      h('dt', { text: k }), h('dd', { text: v })))) : null;
  };
  // A marker: a small plain element beside the title, its reasons (version
  // tags) in the hover only, never visible text.
  // The title and its marks are separate elements, a space between them.
  const tag = (text, title) => [' ', h('span', { class: 'tag', text, ...(title ? { title } : {}) })];
  const heldText = (f) => f.held || (f.revalidate ? 'Not checked again since the data changed' : null);
  const card = (o) => h('li', { class: 'todo' + (o.held ? ' held' : '') + (o.nudge ? ' nudge' : '') },
    h('div', { class: 'ftitle' }, h('span', { class: 'fname', text: o.title }), o.marks),
    o.advice ? h('p', { class: 'fdo', text: o.advice }) : null,
    o.steps,
    o.evidence ? h('p', { class: 'fwhy', text: o.evidence }) : null,
    o.foot);
  if (!Array.isArray(a.findings)) {
    // /zogzog/: the nudges as cards the server built from structured fields
    // (what to do, the quest, item or dungeon, the level; never the model's
    // words: wowstats/analysis/verify.py shared_card), and the time per level.
    const ns = a.nudges || [];
    fill(body, ns.length ? h('ol', { class: 'todos' }, ns.map((n) => card({ title: n.text, steps: null,
      marks: n.verdict === 'at_level' && n.at_level ? tag(`from level ${n.at_level}`) : null })))
      : h('p', { class: 'empty', text: 'Nothing to act on from the play analysis yet.' }),
    (a.time_budget || []).length ? more(h('h3', { text: 'Time per level' }), budgetTable(a.time_budget)) : null);
    return;
  }
  const run = a.last_analysis;
  const kids = [...head];
  if (!st) { const old = staleLine(a.age); if (old) kids.push(old); }
  if (a.current_route) kids.push(h('p', { class: 'cnote', text: `Current Polestar route: ${a.current_route}.` }));
  const ns = a.nudges || [];
  // A finding about a level already left (`past`) is an observation, whatever its action.
  const heldF = (a.findings || []).filter((f) => f.action && !f.past && heldText(f));
  const acts = (a.findings || []).filter((f) => f.action && !f.past && !heldText(f));
  const obs = (a.findings || []).filter((f) => !f.action || f.past);
  const by = run && run.at ? `${day(run.at)}, by ${run.kind === 'server' || run.by === 'server' ? 'the server' : 'you'}` : null;
  if (!run && !st) kids.push(h('p', { class: 'empty', text: 'No analysis yet: Ask Claude or ChatGPT above.' }));
  const marks = (f) => [f.confirmations && !heldText(f) ? tag(`seen ${f.confirmations + 1}×`) : null,
    f.doubtful ? tag('doubtful: another finding disagrees') : null];
  const todos = [
    ...ns.map((n) => card({ nudge: true, title: n.text, marks: n.verdict === 'at_level' && n.at_level ? tag(`from level ${n.at_level}`) : null, steps: stepList(n) })),
    ...acts.map((f) => card({ title: f.title, marks: marks(f), advice: f.action.do, steps: stepList(f.action), evidence: f.text,
      foot: [f.carried_note ? h('p', { class: 'fcheck carried', text: f.carried_note }) : null,
        f.last_checked ? h('p', { class: 'fcheck checked', text: `Numbers recomputed from your data ${ago(f.last_checked)}.` }) : null] }))];
  kids.push(h('p', { class: 'cnote' }, todos.length ? `${plural(todos.length, 'thing')} to do` : 'Nothing to do',
    by ? ` from the analysis of ${by}.` : '.'));
  if (todos.length) kids.push(h('ol', { class: 'findings todos' }, todos));
  // A part of the analysis that didn't finish (its facts or its conversation): said, never left out quietly.
  const missing = ((run && run.lanes) || {}).missing || [];
  if (missing.length) kids.push(h('p', { class: 'cnote unjudged', text: `Not judged in this analysis: ${missing.map((m) => m.title).join(', ')}. `
    + `${missing.length === 1 ? 'That part' : 'Those parts'} didn't finish; the next analysis tries again.` }));
  // A finding marked to revalidate: its action waits for the next analysis.
  const held = (a.on_hold || []).filter((x) => x.kind === 'nudge' && !x.reason).length;
  if (heldF.length || held) {
    kids.push(h('h3', { text: 'On hold until the next analysis' }),
      heldF.length ? h('ol', { class: 'findings held todos' }, heldF.map((f) => card({ held: true, title: f.title,
        marks: tag(heldText(f), ((f.revalidate || {}).why || []).join(', ') || null), evidence: f.text }))) : null,
      held ? h('p', { class: 'cnote onhold', text: held > 1 ? `${held} steps are on hold until the next analysis judges their findings again.`
        : '1 step is on hold until the next analysis judges its finding again.' }) : null);
  }
  // Observations: what the data shows, nothing to do about it; smaller, apart.
  const pats = (a.patterns || []).map((p) => (typeof p === 'string' ? p : p.text)).filter(Boolean);
  if (obs.length || pats.length) {
    kids.push(h('details', { class: 'more obs' }, h('summary', { text: `What the data shows (${obs.length + pats.length})` }),
      h('div', { class: 'morebody' },
        obs.length ? h('ol', { class: 'findings obslist' }, obs.map((f) => h('li', {},
          h('div', { class: 'ftitle' }, h('span', { class: 'fname', text: f.title }), marks(f)),
          h('p', { text: f.text }), f.past ? h('p', { class: 'fcheck', text: f.past }) : null))) : null,
        pats.length ? h('ul', { class: 'patterns' }, pats.map((t) => h('li', { text: t }))) : null)));
  }
  // How the findings stay current (wowstats/analysis refresh_policy), and a current status.
  const rf = a.refresh;
  kids.push(sourcesLine(
    run && run.at ? h('p', { class: 'sub asof', text: `As of ${day(run.at)}, by ${run.kind === 'server' || run.by === 'server' ? 'the server' : 'you'}.` }) : null,
    st && st.state === 'current' ? [statusLine(st), promptRow(st)] : null,
    rf && (a.findings || []).length ? h('p', { class: 'refresh', text: rf.how
      + (rf.last_recheck ? ` Last recheck: ${when(rf.last_recheck)}.` : ' No nightly recheck yet.') }) : null));
  fill(body, kids);
}

// ------------------------------------------------------------ loot

// What the character looted, per dungeon run and per level, newest first
// (/zogzog/ and the full view). Green and better items stand out; the rest
// are summed in one line.
async function loadLoot(name) {
  const current = latestRequest('loot');
  const box = $('#loot');
  if (!box) return;
  try {
    const l = await getJSON(api('loot', { name }));
    if (current()) renderLoot(l);
  } catch (e) {
    if (!current()) return;
    box.hidden = false;
    fill($('#loot .body'), h('p', { class: 'err', text: `Couldn’t read the loot: ${e.message}.` }));
  }
}

function lootItem(i) {
  const q = i.quality ?? null;
  const extra = [i.zone ? `Looted in ${i.zone}` : null, i.t ? when(i.t) : null].filter(Boolean);
  return h('li', { class: 'litem' + (q !== null ? ` q${q}` : '') },
    itemChip({ ...i, extra: extra.length ? [extra.join(', ')] : null }),
    i.count > 1 ? h('span', { class: 'sub', text: ` ×${i.count}` }) : null);
}

function renderLoot(l) {
  const box = $('#loot');
  const body = $('#loot .body');
  box.hidden = false;
  const groups = l.groups || [];
  if (!groups.length) {
    emptyNote(body, 'No loot recorded.', 'Polestar_Recorder writes a record for each corpse or chest you loot; they show up after the next shipped session.');
    return;
  }
  fill(body,
    headline(`${fmtNum(l.total)} items looted, ${l.notable} of them green or better.`),
    more(h('ol', { class: 'loot' }, groups.slice(0, 40).map((g, gi) => {
      const notable = g.items.filter((i) => (i.quality ?? 0) >= 2);
      const rest = g.items.filter((i) => (i.quality ?? 0) < 2);
      const title = g.kind === 'dungeon' ? g.name : `Level ${g.level ?? '?'}`;
      const det = h('details', {},
        h('summary', {}, h('span', { class: 'lgroup', text: title }),
          g.kind === 'dungeon' && g.level ? h('span', { class: 'tag', text: `level ${g.level}` }) : null,
          h('span', { class: 'sub', text: ` ${day(g.t)}, ${g.items.length} item${g.items.length === 1 ? '' : 's'}` }),
          notable.length ? h('span', { class: 'lnote', text: `${notable.length} green or better` }) : null),
        notable.length ? h('ul', { class: 'lnotable' }, notable.map(lootItem)) : null,
        rest.length ? h('div', { class: 'sub lrest' }, h('span', { text: 'Also: ' }),
          h('ul', { class: 'chips' }, rest.slice(0, 30).map((i) => h('li', {}, itemChip(i),
            i.count > 1 ? h('span', { class: 'sub', text: ` ×${i.count}` }) : null))),
          rest.length > 30 ? h('span', { text: `and ${rest.length - 30} more` }) : null) : null);
      if (gi === 0) det.open = true;
      return h('li', {}, det);
    }))));
}

// ------------------------------------------------------------ people

// Who was in a run's party (wowstats.storemodels.run_party): the names
// ForeverDB_Helper's journal saved, and how many the Recorder counted.
function partyMate(p) {
  const what = [p.level ? `${p.level}` : null, p.class, p.role].filter(Boolean).join(' ');
  return h('li', {}, h('span', { text: p.player }), what ? h('span', { class: 'sub', text: ` ${what}` }) : null);
}

function partyLine(r) {
  const party = r.party || [];
  if (!party.length) return null;
  return h('div', { class: 'sub party' }, 'With: ', h('ul', { class: 'chips' }, party.map(partyMate)),
    r.names_known ? h('span', { text: ` (${r.names_known})` }) : null);
}

async function loadPeople(name) {
  const current = latestRequest('people');
  const el = $('#people-runs');
  if (!el) return;
  try {
    const p = await getJSON(api('people', { name }), { panel: $('#people-runs'), what: 'your dungeon groups' });
    if (!current()) return;
    const runs = p.runs || [];
    // Folded like the rest of the block: the groups of each dungeon run.
    fill(el, h('details', { class: 'more' }, h('summary', { text: 'Dungeon groups' }), h('div', { class: 'morebody' },
      runs.length ? h('ul', { class: 'runs' }, runs.map((r) => h('li', {},
        h('b', { text: r.name }), ` at level ${r.level}, ${day(r.t)}: ${dur(r.seconds)}`,
        r.party_size ? `, a group of ${r.party_size}` : '', r.bosses ? `, ${r.bosses} bosses` : '',
        r.wipes ? `, ${r.wipes} wipes` : '', r.deaths ? `, ${r.deaths} deaths` : '', partyLine(r)))) : h('p', { class: 'sub', text: 'No dungeon runs yet.' }),
      p.roster_note ? h('p', { class: 'sub', text: p.roster_note }) : null)));
  } catch (e) {
    if (!current()) return;
    fill(el, h('p', { class: 'err', text: `Couldn’t read the dungeon groups: ${e.message}.` }));
  }
}

// What named the people (players.sources: the combat log, ForeverDB_Helper's
// journal, Polestar's version probe), why a second day may not show (only
// the combat log names a person day after day) and what isn't counted (the
// first names an old shipper kept: sources[].uncounted).
function peopleSources(p) {
  const src = p.sources || [];
  if (!src.length) return null;
  const on = (d) => day(d + 'T12:00:00Z');
  const named = src.filter((x) => x.players)
    .map((x) => `${x.name}${x.first_day ? ` since ${on(x.first_day)}` : ''} (${fmtNum(x.players)})`).join(', ');
  const log = src.find((x) => x.source === 'combatlog');
  const rest = 'Polestar names a player once a week, ForeverDB_Helper only your groupmates';
  const parts = [named ? `Named by ${named}.` : null];
  if (!log || !log.players) parts.push(`Without the combat log (/combatlog in game) a second day can hardly show: ${rest}.`);
  else if (src.length > 1) parts.push(`Before ${on(log.first_day)} a second day could hardly show: ${rest}.`);
  const un = log && log.uncounted;
  if (un) {
    const span = un.first_day === un.last_day ? `on ${on(un.first_day)}` : `from ${on(un.first_day)} to ${on(un.last_day)}`;
    parts.push(`Not counted: ${fmtNum(un.sightings)} combat log sightings ${span}, when the shipper (up to 0.13.5) kept first names only. An up-to-date shipper reads those logs again by itself while it still has them.`);
  }
  return h('p', { class: 'sub sources', text: parts.filter(Boolean).join(' ') });
}

// Polestar Recorder names nobody: the combat log does, ForeverDB_Helper's
// journal (groupmates) and Polestar's version probe (docs audit, 30 Nov).
const PEOPLE_ON = 'Type /combatlog in game: the combat log names the players around you. ForeverDB_Helper names the people you group with.';
function renderPeople(d) {
  const body = $('#people .body');
  const p = d.players;
  if (!body || !p) return;
  if (!p.total) {
    emptyNote(body, 'Nobody yet.', PEOPLE_ON);
    return;
  }
  // The strip: the last 14 days that end on the latest day anyone was seen.
  const last = p.last_day ? new Date(p.last_day + 'T00:00:00Z') : new Date();
  const strip = [];
  for (let i = 13; i >= 0; i--) strip.push(new Date(last.getTime() - i * 86400000).toISOString().slice(0, 10));
  // How many came back, not how many rows fit (recurring holds the 30 seen on the most days).
  const back = p.recurring_total == null ? p.recurring.length : p.recurring_total;
  const lede = back
    ? `${fmtNum(p.total)} players crossed your path. ${fmtNum(back)} of them more than once; the rest only for a day.`
      + (back > p.recurring.length ? ` Here are the ${p.recurring.length} you saw on the most days.` : '')
    : `${fmtNum(p.total)} players crossed your path, none of them twice yet.`;
  const table = h('table', { class: 'people' },
    h('thead', {}, h('tr', {},
      h('th', { text: 'Player' }),
      h('th', { text: 'Last 14 days' }),
      h('th', { class: 'num', text: 'Grouped' }),
      h('th', { class: 'hide-s', text: 'Last seen' }),
      h('th', { class: 'hide-s', text: 'Zones' }))),
    h('tbody', {}, p.recurring.map((r) => {
      const seenDays = new Set(r.day_list);
      const grpDays = new Set(r.group_days);
      const who = [r.level ? `level ${r.level}` : null, r.race, r.class].filter(Boolean).join(' ');
      const z = r.zones || [];
      return h('tr', {},
        h('td', {}, h('div', { class: 'pname', text: r.player.replace(/-.*$/, '') }),
          h('div', { class: 'sub', text: who || r.player })),
        h('td', {}, h('span', { class: 'days', role: 'img', 'aria-label': `seen on ${r.days} days, grouped on ${r.group_days.length}` },
          strip.map((dd) => h('i', { class: grpDays.has(dd) ? 'grp' : seenDays.has(dd) ? 'on' : '', title: dd, 'aria-hidden': 'true' }))),
          h('div', { class: 'sub', text: `${r.days} day${r.days === 1 ? '' : 's'}` })),
        h('td', { class: 'num' }, grpDays.size ? `${grpDays.size} day${grpDays.size === 1 ? '' : 's'}` : '–'),
        h('td', { class: 'hide-s' }, h('span', { text: ago(r.last_seen) }), h('div', { class: 'sub', text: when(r.last_seen) })),
        h('td', { class: 'hide-s zones', text: z.slice(0, 3).join(', ') + (z.length > 3 ? `, ${z.length - 3} more` : '') }));
    })));
  fill(body, headline(lede),
    more(h('p', { class: 'legend' }, h('span', { class: 'dot seen', text: 'seen that day' }), h('span', { class: 'dot grp', text: 'grouped or in a dungeon together' })),
      p.recurring.length ? h('div', { class: 'tablewrap' }, table) : h('p', { class: 'empty', text: 'Once someone shows up on two different days, they get a row here.' })));
  // Under the dungeon groups (#people-runs, loadPeople): the block's foot.
  if ($('#people-src')) fill($('#people-src'), sourcesLine(peopleSources(p)));
}

// ------------------------------------------------------------ flights

function renderFlights(d) {
  const body = $('#flights .body');
  const f = d.flights;
  if (!f.count) {
    emptyNote(body, 'No flights yet.', RECORDER_ON);
    return;
  }
  const longest = f.longest ? f.longest.secs : f.longest_s;
  fill(body,
    headline(`${plural(f.count, 'flight')}, ${dur(f.total_s)} in the air${longest ? `, the longest ${dur(longest)}` : ''}.`),
    more(f.recent ? h('ul', { class: 'list' }, f.recent.slice(0, 8).map((r) =>
      h('li', {},
        h('div', {}, `${r.from_zone || '?'} to ${r.to_zone || 'somewhere (no landing seen)'}`,
          h('div', { class: 'sub', text: when(r.t) })),
        h('div', { class: 'r', text: dur(r.secs) })))) : null));
}

// ------------------------------------------------------------ price history (full view)

// An item's every scan day (wowstats/pricehistory.py through /api/price-history; the static page has the price
// list's own days): the day's lowest minimum buyout as the line, its highest as the top of the band, the most
// listed as columns under it. Opened from the price list, an auction price or the gold ledger, one at a time,
// right after what opened it.
function historyButton(it, label) {
  const b = h('button', { type: 'button', class: 'phbtn', title: 'Price history' }, label);
  b.addEventListener('click', (ev) => { ev.preventDefault(); ev.stopPropagation(); openHistory(it, b.closest('li') || b); });
  return b;
}
function localSeries(key) {
  const it = ((state.prices && state.prices.items) || []).find((x) => String(x.item_key) === String(key));
  return it ? { item: it.name, houses: [{ ruleset: it.ruleset, faction: null, series: it.series }] } : null;
}
async function openHistory(it, anchor) {
  document.querySelectorAll('.phist').forEach((x) => x.remove());
  const close = h('button', { type: 'button', class: 'cmpclose', 'aria-label': 'Close the price history', text: '×' });
  const body = h('div', { class: 'phbody' }, h('p', { class: 'sub', text: 'Reading the scans…' }));
  const head = h('div', { class: 'cmphead' }, h('h3', { text: it.item || `Item ${it.item_key}` }), close);
  const box = h('section', { class: 'cmp phist', 'aria-label': `Price history of ${it.item || it.item_key}`, tabindex: '-1' }, head, body);
  close.addEventListener('click', () => box.remove());
  if (anchor.tagName === 'LI') box.classList.add('inrow');
  anchor.after(box);
  box.focus({ preventScroll: true });
  box.scrollIntoView({ block: 'nearest', behavior: reduceMotion ? 'auto' : 'smooth' });
  let got = null;
  try {
    got = STATIC ? localSeries(it.item_key) : await getJSON(api('price-history', { item: it.item_key }));
  } catch (e) {
    got = localSeries(it.item_key);
  }
  if (!box.isConnected) return;
  if (got && got.item) head.querySelector('h3').textContent = got.item;
  const houses = ((got && got.houses) || []).filter((x) => x.series && x.series.length);
  if (!houses.length) { fill(body, h('p', { class: 'sub', text: (got && got.note) || 'No scan has this item yet.' })); return; }
  const draw = (hs) => {
    const sr = hs.series;
    const last = sr[sr.length - 1];
    const lows = sr.map((x) => x.lo);
    const where = [hs.ruleset, hs.faction].filter(Boolean).join(' ');
    return [h('dl', { class: 'kpis small' },
      kpi(priceText(last.lo), 'latest lowest', day(last.day + 'T12:00:00')),
      kpi(priceText(Math.min(...lows)), 'lowest seen', null),
      kpi(priceText(Math.max(...lows)), 'highest low', null),
      kpi(String(sr.length), sr.length === 1 ? 'scan day' : 'scan days', where || null)),
    chartHost('phchart', priceHistoryChart(sr, `${got.item || it.item || 'Item'}: lowest buyout per scan day`)),
    legend([['phl', 'lowest buyout'], ['phb', 'up to the day\u2019s highest'], ['mk c0', 'most listed']])];
  };
  if (houses.length === 1) { fill(body, ...draw(houses[0])); return; }
  let at = 0;
  const pick = h('div', { class: 'order', role: 'group', 'aria-label': 'Auction house' });
  const show = () => {
    fill(pick, houses.map((hs, i) => {
      const b = h('button', { type: 'button', 'aria-pressed': String(i === at), text: [hs.ruleset, hs.faction].filter(Boolean).join(' ') || 'house' });
      b.addEventListener('click', () => { at = i; show(); });
      return b;
    }));
    fill(body, pick, ...draw(houses[at]));
  };
  show();
}
function priceHistoryChart(series, label) {
  return (W) => {
    const H = 190, m = { l: 52, r: 10, t: 10, b: 22 }, qh = 30;
    const n = series.length;
    const base = H - m.b - qh - 10;  // the price area's floor; the listed columns sit under it
    // The prices' own span, padded, not from 0: a 52s-to-53s item read as a flat line at the top.
    const top = Math.max(...series.map((p) => (p.hi ?? p.lo)), 1);
    const bottom = Math.min(...series.map((p) => p.lo));
    const pad = Math.max((top - bottom) * 0.15, top * 0.02, 1);
    const minP = Math.max(0, bottom - pad), maxP = top + pad;
    const maxQ = Math.max(...series.map((p) => p.available || 0), 1);
    const x = (i) => m.l + (n === 1 ? (W - m.l - m.r) / 2 : i * (W - m.l - m.r) / (n - 1));
    const y = (v) => base - ((v - minP) / (maxP - minP)) * (base - m.t);
    const svg = svgOf(W, H, label);
    const { wrap, bind } = plot(svg, W);
    for (const v of [minP, (minP + maxP) / 2, maxP]) {
      svg.append(s('line', { class: v > minP ? 'grid-line' : 'baseline', x1: m.l, x2: W - m.r, y1: y(v), y2: y(v) }),
        s('text', { class: 'axis n', x: m.l - 5, y: y(v) + 4, 'text-anchor': 'end', text: priceText(Math.round(v)) }));
    }
    const lo = series.map((p, i) => `${x(i)},${y(p.lo)}`);
    if (n > 1) {
      svg.append(s('polygon', { class: 'phband', points: [...series.map((p, i) => `${x(i)},${y(p.hi ?? p.lo)}`), ...lo.slice().reverse()].join(' ') }),
        s('polyline', { class: 'phline', points: lo.join(' ') }));
    }
    const step = n > 1 ? (W - m.l - m.r) / (n - 1) : W - m.l - m.r;
    const bw = Math.max(1, Math.min(10, step * 0.6));
    const qbase = H - m.b;
    series.forEach((p, i) => {
      const cx = x(i);
      const g = s('g', { class: 'col' }, s('rect', { class: 'hit', x: cx - step / 2, y: 0, width: step, height: H }));
      if (p.available) g.append(s('path', { class: 'mk c0', d: colPath(cx - bw / 2, bw, qbase, qbase - (p.available / maxQ) * qh) }));
      g.append(s('circle', { class: 'phdot', cx, cy: y(p.lo), r: n > 45 ? 1.5 : 3 }));
      bind(g, [`${priceText(p.lo)} lowest`, p.hi != null && p.hi !== p.lo ? `up to ${priceText(p.hi)}` : null,
        p.available != null ? `${fmtNum(p.available)} listed` : null, day(p.day + 'T12:00:00')], cx);
      svg.append(g);
    });
    svg.append(s('text', { class: 'axis', x: x(0), y: H - 4, 'text-anchor': n > 1 ? 'start' : 'middle', text: day(series[0].day + 'T12:00:00') }));
    if (n > 1) svg.append(s('text', { class: 'axis', x: x(n - 1), y: H - 4, 'text-anchor': 'end', text: day(series[n - 1].day + 'T12:00:00') }));
    return [wrap, twin(label, ['Day', 'Lowest', 'Highest', 'Listed'],
      series.map((p) => [p.day, priceText(p.lo), p.hi != null ? priceText(p.hi) : '', p.available ?? '']))];
  };
}

// ------------------------------------------------------------ prices (full view)

async function loadPrices() {
  const current = latestRequest('prices');
  try {
    const p = await getJSON(api('prices'));
    if (current()) renderPrices(p, null);
  } catch (e) {
    if (current()) renderPrices(null, e.message);
  }
}

function renderPrices(p, err) {
  const el = $('#prices');
  if (!el) return;
  el.hidden = false;
  if (err) { fill(el, h('p', { class: 'note', text: `Auctionator scans are unavailable: ${err}.` })); return; }
  if (!p || !p.total) {
    fill(el, h('p', { class: 'note', text: 'No prices yet. Scan the auction house with Auctionator or Forever Profiteer, then /reload.' }));
    return;
  }
  state.prices = p;
  const list = h('ul', { class: 'ahlist' });
  const search = h('input', { type: 'search', class: 'psearch', placeholder: 'Find an item', 'aria-label': 'Find an item' });
  const row = (i) => h('li', {
    title: `${i.scans} scan day${i.scans === 1 ? '' : 's'}, lowest ${fmtNum(i.min)} to ${fmtNum(i.max)} copper`,
  }, historyButton({ item_key: i.item_key, item: i.name || `item ${i.item_key}` }, i.name || `item ${i.item_key}`),
    h('span', { class: 'r' }, (i.series || []).length > 1 ? sparkline(i.series.map((x, k) => [k, x.lo]), 56, 16) : null, ' ', coins(i.price),
      h('small', { text: ` ${day(i.day + 'T12:00:00')}` + (i.change ? `, ${i.change > 0 ? '+' : '−'}${fmtNum(Math.abs(i.change))}c` : '') })));
  // The list holds the first items by name (views.build_prices): a search on the server covers every scanned
  // item (/api/price-history?q=, wowstats/pricehistory.py search); the static page searches the list it has.
  const partial = p.items.length < p.total;
  const local = (q) => {
    const items = p.items.filter((i) => !q || (i.name || i.item_key).toLowerCase().includes(q));
    fill(list, items.length ? items.slice(0, 60).map(row) : [h('li', { class: 'more', text: `No scanned item holds “${q}”.` })]);
    if (items.length > 60) list.append(h('li', { class: 'more', text: `${items.length - 60} more: type to narrow it down.` }));
    if (q && partial && STATIC) list.append(h('li', { class: 'more', text: `Searching the first ${fmtNum(p.items.length)} of ${fmtNum(p.total)} items by name.` }));
  };
  let timer = null;
  const show = () => {
    const q = search.value.trim().toLowerCase();
    clearTimeout(timer);
    const current = latestRequest('price-search');  // a reply to an older text is dropped
    if (!q || !partial || STATIC) { local(q); return; }
    timer = setTimeout(async () => {
      try {
        const got = await getJSON(api('price-history', { q }));
        if (!current()) return;
        const items = (got.items || []).filter((i) => i.price != null).map((i) => ({ ...i, name: i.item }));
        fill(list, items.length ? items.map(row) : [h('li', { class: 'more', text: `No scanned item holds “${q}”.` })]);
      } catch (e) { if (current()) local(q); }
    }, 250);
  };
  search.addEventListener('input', show);
  fill(el, h('details', { class: 'm ahbox' },
    h('summary', {}, h('span', { class: 'ahsum', text: `Auctionator scans: ${fmtNum(p.total)} items, last scan ${day(p.last_scan + 'T12:00:00')}` })),
    search, list));
  show();
}

// ------------------------------------------------------------ journal

function renderJournal(j, err) {
  const list = $('#journal-list');
  const lede = $('#journal-lede');
  if (err) { fill(list); lede.textContent = `Couldn’t load the journal: ${err}.`; return; }
  const ss = j.sessions || [];
  if (!ss.length) {
    fill(list);
    lede.textContent = 'No sessions yet. ' + RECORDER_ON;
    return;
  }
  const total = ss.reduce((a, b) => a + b.played_s, 0);
  // Without the Recorder: one entry per logout, the time played estimated
  // from the level times (wowstats/journal.py by_logout).
  // Switched on later: the Recorder's sessions, then the logouts before
  // its first record, with one marker between.
  const recd = ss.filter((x) => !x.estimated).length;
  lede.textContent = recd === 0
    ? `${ss.length} logout${ss.length === 1 ? '' : 's'}, about ${dur(total)} played (estimated from your level times).`
    : `${recd} session${recd === 1 ? '' : 's'}${recd < ss.length ? ` and ${ss.length - recd} earlier logout${ss.length - recd === 1 ? '' : 's'}` : ''}, ${dur(total)} in all. A session ends when the recorder goes quiet for more than ${j.gap_s} seconds.`;
  const cut = recd && recd < ss.length ? ss.findIndex((x) => x.estimated) : -1;
  fill(list, ss.map((s) => {
    const lv = s.level_start !== null && s.level_end !== null && s.level_end !== s.level_start
      ? `level ${s.level_start} to ${s.level_end}` : (s.level_end !== null ? `level ${s.level_end}` : '');
    const facts = [
      h('div', {}, h('dt', { text: 'Played' }), h('dd', { text: dur(s.played_s) })),
      h('div', {}, h('dt', { text: 'Levels' }), h('dd', { text: s.levels_gained ? `+${s.levels_gained}` : '0' })),
      s.xp === null ? null : h('div', {}, h('dt', { text: 'XP' }), h('dd', { text: fmtK(s.xp) })),
      s.estimated ? null : h('div', {}, h('dt', { text: 'Quests' }), h('dd', { text: s.quests.length })),
      s.estimated ? null : h('div', {}, h('dt', { text: 'Deaths' }), h('dd', { text: s.deaths.total })),
    ].filter(Boolean);
    // No logout snapshot around this day: no Gold line rather than a "?".
    if (s.gold_delta_copper !== undefined && s.gold_delta_copper !== null) {
      const g = s.gold_delta_copper;
      facts.push(h('div', { title: 'From the snapshots the game saves at logout' }, h('dt', { text: 'Gold' }),
        h('dd', {}, [g < 0 ? '−' : '+', coins(Math.abs(g))])));
    }
    const parts = [];
    if (s.zones.length) {
      parts.push(h('h3', { text: 'Zones' }), barRows(s.zones.slice(0, 6), {
        name: (r) => r.zone, value: (r) => r.secs, valueSub: (r) => [dur(r.secs), ''],
      }));
    }
    if (s.quests.length) {
      // The name (wowstats/forever.py fills what the shipper didn't), then
      // the quest's level and where it was handed in, muted. Chain parts
      // share a title ("The Missing Diplomat" 1 to 17): their part when
      // forever-db orders them, else the id, so two lines never read the same.
      const seen = {};
      for (const q of s.quests) if (q.name) seen[q.name] = (seen[q.name] || 0) + 1;
      const tag = (q) => (Array.isArray(q.part) && q.part.length === 2 ? `${q.part[0]} of ${q.part[1]}`
        : q.name && seen[q.name] > 1 ? `#${q.quest_id}` : '');
      parts.push(h('h3', { text: 'Quests handed in' }), h('ul', { class: 'qlist' },
        s.quests.map((q) => h('li', { title: when(q.t) },
          h('span', { class: 'qn' + (q.name ? '' : ' unknown') },
            q.name || `Unknown quest (${q.quest_id})`,
            tag(q) ? h('span', { class: 'qp', text: ` · ${tag(q)}` }) : null),
          (q.level || q.zone) ? h('span', { class: 'qm', text: [q.level ? `level ${q.level}` : null, q.zone].filter(Boolean).join(' · ') }) : null))));
    }
    if (s.dungeons.length) {
      parts.push(h('h3', { text: 'Dungeons' }), h('ul', { class: 'list' }, s.dungeons.map((r) =>
        h('li', {}, h('div', {}, r.name || 'Dungeon', r.level ? h('span', { class: 'tag', text: `level ${r.level}` }) : null),
          h('div', { class: 'r', text: dur(r.seconds) })))));
    }
    if (s.deaths.total) {
      parts.push(h('h3', { text: 'Deaths' }), h('p', { class: 'sub', text: s.deaths.by_zone.map((z) => `${z.zone} ${z.n}`).join(', ') }));
    }
    if (s.players && s.players.length) {
      parts.push(h('h3', { text: 'Players around' }), h('p', { class: 'sub' },
        s.players.slice(0, 20).flatMap((p, i) => [i ? ', ' : '', h(p.grouped ? 'strong' : 'span', { text: p.player.replace(/-.*$/, '') })]),
        s.players.length > 20 ? ` and ${s.players.length - 20} more` : ''));
    }
    const start = toDate(s.start);
    return h('li', { class: 'jentry' },
      h('details', {},
        h('summary', {},
          h('span', { class: 'jday', text: dayFmt.format(start) }),
          h('span', { class: 'jtime', text: s.played_s ? `${timeFmt.format(start)} to ${timeFmt.format(toDate(s.end))}` : `logout ${timeFmt.format(toDate(s.end))}` }),
          h('span', { class: 'jlv', text: lv }),
          h('span', { class: 'jzone', text: s.zones.length ? s.zones[0].zone : '' })),
        h('dl', { class: 'sum' }, facts),
        // Play in this session's level the Recorder missed (wowstats/coverage.py): its counts are a floor.
        s.recorder_off ? h('p', { class: 'sub covnote', text: `The Recorder missed about ${dur(s.recorder_off.off_s)} of your level${s.recorder_off.levels.length > 1 ? 's' : ''} ${s.recorder_off.levels.join(', ')}: deaths, quests and zones from then aren’t counted.` }) : null,
        parts));
  }));
  if (cut > 0) {
    list.children[cut].before(h('li', { class: 'jmark', text: `Recorder on since ${dayFmt.format(toDate(ss[cut - 1].start))}. Before: times estimated from your level times.` }));
  }
  const first = list.querySelector('details');
  if (first) first.open = true;
}

async function loadJournal(quiet) {
  const current = latestRequest('journal');
  try {
    const j = await getJSON(api('journal', { name: state.char }), quiet ? {} : { panel: $('#journal-list'), what: 'your journal' });
    if (!current()) return;
    state.journal = j;
    renderJournal(j, null);
  } catch (e) {
    if (current() && (!quiet || !state.journal)) renderJournal(null, e.message);
  }
}

if (PUBLIC) $('#ovtop').classList.add('plate', 'banner');
const TABS = Object.fromEntries([...document.querySelectorAll('.tabs [role="tab"]')]
  .map(el => [el.id.slice(4), '#' + el.getAttribute('aria-controls')]));
const HOME = 'home';
const categoryMemory = new Map();
// The panel on screen: the open tab's open category, or the tab itself.
function shownPanel() {
  const tab = $(TABS[state.tab] || TABS[HOME]);
  return tab && (tab.querySelector(':scope > [role="tabpanel"]:not([hidden])') || tab);
}

function setTab(tab, { category, first = false, replace = false, section = '' } = {}) {
  if (!Object.hasOwn(TABS, tab)) tab = HOME;
  const panel = $(TABS[tab]);
  if (!panel) return;
  for (const [k, sel] of Object.entries(TABS)) {
    const on = k === tab;
    const host = $(sel);
    if (host) host.hidden = !on;
    const button = $('#tab-' + k);
    button.setAttribute('aria-selected', String(on));
    button.tabIndex = on ? 0 : -1;
  }
  const buttons = [...panel.querySelectorAll('.categories [role="tab"]')];
  const wanted = category || categoryMemory.get(tab);
  const chosen = buttons.find(el => el.id === 'cat-' + wanted) || buttons[0];
  for (const button of buttons) {
    const on = button === chosen;
    button.setAttribute('aria-selected', String(on));
    button.tabIndex = on ? 0 : -1;
    document.getElementById(button.getAttribute('aria-controls')).hidden = !on;
  }
  state.tab = tab;
  state.category = chosen ? chosen.id.slice(4) : null;
  if (state.category) categoryMemory.set(tab, state.category);
  const u = new URL(location.href);
  if (tab === HOME) u.searchParams.delete('tab'); else u.searchParams.set('tab', tab);
  if (state.category) u.searchParams.set('category', state.category); else u.searchParams.delete('category');
  if (SEALED && section) u.searchParams.set('section', section.slice(1)); else u.searchParams.delete('section');
  if (!SEALED) u.hash = section;
  if (u.href !== location.href) history[first || replace ? 'replaceState' : 'pushState'](null, '', u);
  if (!first && state.data) drawCategory();
}

// A move can name an upgrade row before the selected character's gear has loaded.
function destination(link) {
  const id = link.slice(1);
  if (Object.hasOwn(TABS, id)) return [id];
  const el = document.getElementById(id);
  const host = el && el.closest('.category-page, #main, #home, #session, #journal, #timeline');
  if (host) {
    const category = el.closest('[id^="panel-"]');
    return [host.id === 'main' ? 'overview' : host.id, category?.id.slice(6)];
  }
  if (!PUBLIC && /^up-\d+$/.test(id)) return ['overview', 'upgrades'];
  if (id === 'meta') return ['overview', 'talents'];
  if (id === 'records') return PUBLIC ? null : ['leveling', 'route'];
  if (id === 'news' || id === 'moves') return PUBLIC ? null : ['session'];
  return null;
}

function goTo(link, settled = false) {
  if (!link || link[0] !== '#') return;
  if (link === '#records') link = '#zones';
  if (link === '#moves') link = '#sessionmoves';
  const dest = destination(link);
  if (!dest) return;
  if (!settled) setTab(dest[0], { category: dest[1], section: Object.hasOwn(TABS, link.slice(1)) ? '' : link });
  if (state.tab !== dest[0] || (dest[1] && dest[1] !== state.category)) return;
  if (Object.hasOwn(TABS, link.slice(1))) { window.scrollTo({ top: 0 }); return; }
  const el = document.getElementById(link.slice(1));
  if (!el || el.closest('[hidden]')) {
    if (!settled && state.drawn) {
      const address = location.href;
      state.drawn.then(() => { if (location.href === address) goTo(link, true); });
    } else if (link.startsWith('#up-')) goTo('#advice');
    return;
  }
  jumpTo(el, link.startsWith('#up-') ? 'center' : 'start');
  el.classList.remove('lit');
  void el.offsetWidth;
  el.classList.add('lit');
  setTimeout(() => el.classList.remove('lit'), 2400);
}

function bindTabList(list) {
  const buttons = [...list.querySelectorAll('[role="tab"]')];
  for (const button of buttons) {
    button.addEventListener('click', () => {
      if (button.id.startsWith('cat-')) setTab(state.tab, { category: button.id.slice(4) });
      else setTab(button.id.slice(4));
    });
    button.addEventListener('keydown', e => {
      const i = buttons.indexOf(button);
      const positions = { ArrowRight: (i + 1) % buttons.length, ArrowLeft: (i + buttons.length - 1) % buttons.length,
        Home: 0, End: buttons.length - 1 };
      if (!Object.hasOwn(positions, e.key)) return;
      e.preventDefault();
      const next = buttons[positions[e.key]];
      next.focus();
      next.click();
    });
  }
}

// ------------------------------------------------------------ overview (home)

// One way to write a pace ratio, here and on the Character tab: 2.0×.
const fmtX = ratioText;

// A game object's name, linked to its Wowhead Forever page from an address
// the server wrote (wowstats/links.py). No Wowhead script, no referrer.
function whRef(ref, text) {
  if (!ref) return null;
  const a = whLink(ref.url, text || ref.name);
  if (ref.url) a.title = `${text || ref.name} on Wowhead (new tab)`;
  return a;
}
function itemWithLink(i) {
  return h('span', { class: 'mitem' }, itemChip(i),
    i.url ? h('a', { class: 'wh whsmall', href: i.url, target: '_blank', rel: 'noopener noreferrer', referrerpolicy: 'no-referrer',
      'aria-label': `${i.name || 'The item'} on Wowhead (new tab)`, text: 'Wowhead' }) : null);
}

// The play analysis is read by the Character tab too: one request a minute.
let analysisMemo = { name: null, at: 0, p: null };
function getAnalysis(name) {
  if (analysisMemo.name !== name || Date.now() - analysisMemo.at > 55000) {
    analysisMemo = { name, at: Date.now(), p: getJSON(api('analysis', { name })).catch(() => null) };
  }
  return analysisMemo.p;
}

async function loadOverview(quiet) {
  const current = latestRequest('overview');
  const name = state.char;
  try {
    const ov = await getJSON(api('overview', { name }), quiet ? {} : { panel: $('#ovtop'), what: 'your overview' });
    if (!current()) return;
    state.overview = ov;
    renderOverview(ov);
  } catch (e) {
    if (current() && (!quiet || !state.overview)) renderOverview(null, e.message);
  }
}

// The Rested tile by what the Recorder read (wowstats/views.py rested_state):
// a value, a real "none", or unread (nobody knows: say so, and the planner's
// estimate when it has one, as an estimate).
function restedTile(hd, restLv) {
  if (hd.rested_state === 'unread') {
    const est = hd.rested_estimate_xp && hd.xp_max ? hd.rested_estimate_xp : null;
    const seen = hd.rested_seen_level ? `not read since level ${hd.rested_seen_level}` : 'not read at this level';
    if (est) return { value: `about ${(est / hd.xp_max).toFixed(2)} levels`, sub: `${fmtNum(est)} XP, an estimate (${seen})` };
    return { value: 'unknown', sub: seen };
  }
  if (restLv) return { value: `${restLv.toFixed(2)} level${restLv.toFixed(2) === '1.00' ? '' : 's'}`, sub: `${fmtNum(hd.rested_xp)} XP banked, double XP from kills` };
  return { value: 'none', sub: 'nothing banked' };
}

// A move: what kind, what (named and linked), why, and the section that
// holds it. The kinds are wowstats/insights.py's; /zogzog/ gets only those
// of redact.ZOGZOG_MOVE_KINDS.
const MOVE_KIND = {
  upgrade: ['Upgrade', 'See the upgrade'], dungeon: ['Dungeon', 'See the dungeon'], profession: ['Profession', 'See professions'],
  riding: ['Riding', 'See the gear'],
  deaths_zone: ['Deaths', 'See deaths'], deaths_creature: ['Deaths', 'See deaths'], deaths_level_gap: ['Deaths', 'See deaths'],
  slow_steps: ['Guide', 'See guide steps'], talents: ['Talents', 'See talents'], enchant: ['Enchants', 'See the gear'],
  slow_level: ['Pace', 'See the climb'], prep: ['Prepare', 'See what’s coming'],
  analysis: ['Your play', 'See how you play'], route: ['Guide', 'Open route & travel'],
};
// The play analysis' to-dos as moves (its nudges: what, where, what blocks
// it, the next step), marked as the analysis' with its date.
function analysisMoves(an, currentRoute) {
  if (!an || !Array.isArray(an.nudges)) return [];
  const at = an.last_analysis && an.last_analysis.at;
  const route = an.route_changed && currentRoute?.anchor_step
    ? [{ kind: 'route', link: '#route-current', title: routeHeading(currentRoute), action: currentRoute.anchor_title }] : [];
  return route.concat(an.nudges.map((n) => ({ kind: 'analysis', link: '#analysis', title: n.text,
    detail: [n.where ? `Where: ${n.where}.` : null, n.blocked_by ? `Blocked by: ${n.blocked_by}.` : null].filter(Boolean).join(' ') || null,
    action: n.next_step || null, from: at ? `from your analysis, ${day(at)}` : 'from your analysis' })));
}
function sourceLine(src) {
  if (!src) return null;
  const z = src.zone;
  const lv = z && levelRange(z.levels) ? ` (levels ${levelRange(z.levels)})` : '';
  const block = src.blocker ? h('span', { class: 'mblock', text: ` (${src.blocker})` }) : null;
  const how = basisEl(src);
  if (src.kind === 'quest' && src.quest) return h('span', {}, 'Quest ', whRef(src.quest), z ? [' in ', whRef(z)] : null, how, block);
  if (src.kind === 'ah') return ahEl(src);
  if (src.kind === 'drop') return h('span', {}, `Drops from ${src.boss || 'a creature'}`, z ? [' in ', whRef(z), lv] : null, how, block);
  if (src.kind === 'craft') return h('span', { text: `You can make it with ${src.profession || 'a profession'}` });
  if (HELD[src.kind]) return h('span', { text: HELD[src.kind] });
  if (src.text) return h('span', {}, src.text, how, block);  // ForeverDB's other kinds: the server's words
  return null;
}
// Who trains it, where: the trainer (Wowhead), the zone (Wowhead) and the
// map coordinates. The full view puts the ones in the character's zone first;
// /zogzog/ has no zone for the character and keeps the data's order (by
// zone), so the list never says where the character is.
function trainerLine(t, here) {
  return h('li', { class: 'trainer' }, whRef(t), ', ', whRef(t.zone),
    t.x != null ? h('span', { class: 'sub', text: ` (${t.x.toFixed(1)}, ${t.y.toFixed(1)})` }) : null,
    here ? h('span', { class: 'pill', text: 'your zone' }) : null);
}
function trainersEl(ts, nowZone) {
  const here = (t) => !!nowZone && t.zone && t.zone.name === nowZone;
  const sorted = nowZone ? [...ts].sort((a, b) => here(b) - here(a)) : ts;
  return capped(sorted.map((t) => trainerLine(t, here(t))), 3, (n) => `${n} more trainer${n === 1 ? '' : 's'}`, 'trainers');
}
function met(ok) { return ok ? 'met' : 'not yet'; }
// A weapon setup's points are both hands': name the other one, and say
// where it is when it isn't still to get.
function withText(it) {
  const w = it.with;
  if (!w || !w.name) return '';
  if (w.price_copper) return `, with ${w.name} (buy for ${priceText(w.price_copper)} on the Auction House, ${w.seen_day})`;
  const where = { worn: ', which you wear', bags: ', in your bags', bank: ', in your bank' }[w.kind] || '';
  return `, with ${w.name} (${(w.slot_name || '').toLowerCase()}${where})`;
}
function moveEl(mv, nowZone) {
  const [label, go] = MOVE_KIND[mv.kind] || ['Note', 'See it'];
  let what;
  let why = [];
  if (mv.kind === 'upgrade' && mv.item) {
    const it = mv.item;
    what = itemWithLink(it);
    why = [h('span', { text: upText(it) + withText(it) }),
      sourceLine(mv.source), creditEl()];
  } else if (mv.kind === 'dungeon' && mv.zone) {
    const its = mv.items || [];
    what = h('span', {}, whRef(mv.zone), levelRange(mv.zone.levels) ? h('span', { class: 'pill', text: `levels ${levelRange(mv.zone.levels)}` }) : null);
    why = [mv.detail ? h('span', { text: mv.detail }) : null, vsGuide(mv.vs_guide, true), gainLine(mv.gain),
      mv.gain?.forecast_note ? h('span', { class: 'sub', text: mv.gain.forecast_note }) : null,
      gainQuests(mv.gain), tripHandins(mv.gain), moveRewards(mv.quest_rewards),
      its.length ? h('span', { text: `Drops ${its.length} upgrade${its.length === 1 ? '' : 's'} you could wear now` + (mv.blocker ? ` (${mv.blocker}):` : ':') }) : null,
      h('ul', { class: 'ditems' }, its.slice(0, 3).map((it) => h('li', {}, itemWithLink(it),
        h('span', { class: 'sub', text: upText(it) + withText(it) })))),
      its.length > 3 ? h('span', { class: 'sub', text: `and ${its.length - 3} more in the gear advice` }) : null,
      creditEl()];
  } else if ((mv.kind === 'profession' || mv.kind === 'riding') && mv.skill) {
    const sk = mv.skill;
    const ts = sk.trainers || [];
    what = h('span', { class: 'mtitle', text: mv.title });
    const needs = [sk.need_level ? `level ${sk.need_level} (${sk.level_ok ? 'met' : 'you are ' + ((state.overview || {}).header || {}).level})` : null,
      sk.need_skill ? `${sk.name} ${sk.need_skill} (${met(sk.skill_ok)})` : null].filter(Boolean);
    // The bag, in words with units, apart from the price: "You have 3g 40s;
    // 96g 60s to go." (the server rounds the bag to silver, so they add up).
    const have = sk.money_copper != null && sk.cost_copper
      ? h('span', { text: sk.money_copper >= sk.cost_copper ? `You have ${coinText(sk.money_copper)}: enough.`
        : `You have ${coinText(sk.money_copper)}; ${coinText(sk.cost_copper - sk.money_copper)} to go.` }) : null;
    // A cap not read in game this login (the Recorder's last record or the
    // trainer tier): what it last saw, said before the trainer.
    why = [mv.detail ? h('span', { text: mv.detail }) : null,
      ts.length ? trainersEl(ts, nowZone)
        : h('span', {}, 'Trainer location not in our data: ', sk.search_url ? whRef({ url: sk.search_url, name: 'search Wowhead' }) : null),
      needs.length ? h('span', { text: `Needs ${needs.join(' and ')}.` }) : null,
      // Where a price comes from stays in the data; a caveat that changes
      // what to bring stays, in a few words.
      sk.cost_copper ? h('span', { text: `Costs ${coinText(sk.cost_copper)}${/reputation/i.test(sk.cost_scope || '') ? ' (less with reputation)' : ''}.` }) : null,
      have,
      // A cap not read in game: how to get it read.
      mv.action ? h('span', { class: 'mact', text: mv.action }) : null];
  } else if (mv.kind === 'deaths_zone' && mv.zone) {
    what = h('span', { class: 'mtitle' }, mv.title.replace(mv.zone.name, '').trim() + ' ', whRef(mv.zone));
    why = [mv.detail ? h('span', { text: mv.detail }) : null, mv.action ? h('span', { class: 'mact', text: mv.action }) : null];
  } else if (mv.kind === 'enchant') {
    what = h('span', { class: 'mtitle', text: mv.title });
    // The meta's enchant for each bare slot (wowstats/classmeta.py), when it names one.
    const ens = (mv.enchants || []).filter((e) => e.name);
    why = [h('span', { class: 'mitems' }, ...(mv.items || []).flatMap((it, i) => [i ? ', ' : '', it.url ? whRef(it) : it.name])),
      ens.length ? h('span', {}, ...ens.flatMap((e, i) => [i ? '; ' : '', `${e.slot}: `, e.url ? whRef(e) : e.name, e.note ? ` (${e.note})` : ''])) : null,
      mv.action ? h('span', { class: 'mact', text: mv.action }) : null];
  } else if (mv.kind === 'prep') {
    // Before an event (wowstats/news.py): what, where (the first quest),
    // what blocks it, the next step.
    what = h('span', { class: 'mtitle', text: mv.title });
    why = [mv.quest ? h('span', {}, 'Starts with ', whRef({ url: mv.quest.url, name: mv.quest.name }), mv.quest.zone ? ` in ${mv.quest.zone}` : '') : (mv.where ? h('span', { text: mv.where }) : null),
      mv.detail ? h('span', { class: 'sub', text: mv.detail }) : null,
      mv.blocker ? h('span', { class: 'mblock', text: `Needs ${mv.blocker}.` }) : null,
      mv.action ? h('span', { class: 'mact', text: mv.action }) : null];
  } else {
    what = h('span', { class: 'mtitle', text: mv.title || mv.text });
    const tl = (mv.talents || []).filter((t) => t.name);
    why = [mv.detail ? h('span', { text: mv.detail }) : (mv.title && mv.text && mv.text !== mv.title ? h('span', { text: mv.text }) : null),
      tl.length ? h('span', {}, ...tl.flatMap((t, i) => [i ? ', ' : '', t.url ? whRef(t) : t.name])) : null,
      (mv.trainers || []).length ? trainersEl(mv.trainers, nowZone) : null,
      mv.action ? h('span', { class: 'mact', text: mv.action }) : null];
  }
  const target = mv.kind === 'profession' && mv.link === '#gear' ? '#professions' : mv.link;
  const a = h('a', { class: 'mgo', href: target, text: go });
  a.addEventListener('click', (ev) => { ev.preventDefault(); goTo(target); });
  return h('li', { class: 'move k-' + mv.kind },
    h('span', { class: 'mk', text: label }),
    h('div', { class: 'mbody' }, h('div', { class: 'mwhat' }, what, mv.from ? h('span', { class: 'pill', text: mv.from }) : null),
      why.filter(Boolean).length ? h('div', { class: 'mwhy' }, why) : null),
    a);
}

// Our dungeon against Polestar's dungeons for the level
// (wowstats/plan/vsguide.py): the server's line when they differ, with its
// measured reason; on a move, a short "on Polestar's list too" when they agree.
function vsGuide(v, agreeLine) {
  if (!v) return null;
  if (v.text) return h('span', { class: 'vsg', text: v.text });
  return agreeLine && v.agrees ? h('span', { class: 'vsg ok', text: `On Polestar’s list for level ${v.numbers.level} too.` }) : null;
}

// A dungeon move's quest rewards: item, gain, the quest that pays it.
function moveRewards(rw) {
  if (!rw || !rw.length) return null;
  return h('div', { class: 'mrewards' }, h('span', { text: 'Quest rewards you could use:' }),
    h('ul', { class: 'ditems' }, rw.slice(0, 3).map((r) => h('li', {}, itemWithLink(r),
      h('span', { class: 'sub' }, `${upLine(r)}${r.fit && r.fit.for_you === 'spec' ? '; not made for your spec' : ''}, from `,
        whLink(r.quest.url, r.quest.name || `quest ${r.quest.quest_id}`))))),
    rw.length > 3 ? h('span', { class: 'sub', text: `and ${rw.length - 3} more in Dungeons` }) : null);
}

// One more run of a dungeon (wowstats/plan/dungeongain.py): the line is the
// server's, word for word, so the move, the Dungeons panel and the MCP say
// the same numbers.
function gainText(g) {
  const t = cap(g.summary) + '.';
  return g.lead && t.startsWith(cap(g.lead)) ? [h('b', { text: cap(g.lead) }), t.slice(g.lead.length)] : t;
}
function gainLine(g) {
  if (!g) return null;
  if (!g.summary) return null;
  return h('span', { class: 'mgain' }, gainText(g));
}
// The dungeon's quests to take along: who gives each and where, the XP it
// pays now; three in sight, the rest folded. Those already in the log are
// counted, not listed.
function gainQuests(g) {
  if (!g || !g.quests || !g.quests.length) return null;
  const pick = g.quests.filter((q) => q.state === 'new');
  const inLog = g.quests.length - pick.length;
  const log = inLog ? `${plural(inLog, 'quest')} already in your log` : null;
  if (!pick.length) return h('span', { class: 'sub', text: cap(log) + '.' });
  const row = (q) => h('li', {}, whLink(q.url, q.name || `quest ${q.quest_id}`),
    q.starts.length ? [' from ', npcs(q.starts.slice(0, 1))] : null,
    q.xp_now ? h('span', { class: 'sub', text: `, ${fmtK(q.xp_now)} XP` }) : null);
  return h('div', { class: 'mquests' }, h('span', { text: 'Pick up first:' }),
    capped(pick.map(row), g.quests_shown || 3, (n) => `${n} more quest${n === 1 ? '' : 's'}`, 'gquests'),
    log ? h('span', { class: 'sub', text: `Plus ${log}.` }) : null);
}

function tripHandins(g) {
  if (!g?.handins?.length) return null;
  const total = (rows) => rows.reduce((n, q) => n + (q.xp || 0), 0);
  const amount = (rows, xp) => {
    if (rows.every((q) => q.xp == null)) return 'XP unknown';
    return `${fmtNum(xp)} ${rows.some((q) => q.xp == null) ? 'known XP' : 'XP'}`;
  };
  const beforeCap = total(g.handins);
  const group = (rows, label) => rows.length ? h('div', {},
    h('b', { text: `${label} (${rows.length}), ${amount(rows, total(rows))}` }),
    h('ul', { class: 'gquests' }, rows.map((q) => h('li', {},
      whLink(q.url, q.name || `quest ${q.quest_id}`), q.xp == null ? ' (XP unknown)' : ` · ${fmtNum(q.xp)} XP`)))) : null;
  return h('details', { class: 'dgmore' },
    h('summary', { text: `${plural(g.handins.length, 'hand-in')} this trip (${amount(g.handins, g.xp_quests)})` }),
    group(g.handins.filter((q) => q.prerequisite), 'Prerequisites'),
    group(g.handins.filter((q) => !q.prerequisite), 'Dungeon quests'),
    beforeCap > g.xp_quests ? h('p', { class: 'sub', text: `${fmtNum(beforeCap - g.xp_quests)} XP above the level cap.` }) : null);
}

// Coins as text with their units, for a sentence: 3g 40s, without the empty
// ones (100g, not 100g 0s 0c). Prices, the bag and what is left to go all use
// it, so a move never mixes coin icons with letters.
function coinText(copper) {
  const parts = [[Math.floor(copper / 10000), 'g'], [Math.floor((copper % 10000) / 100), 's'], [copper % 100, 'c']].filter(([n]) => n);
  return parts.length ? parts.map(([n, u]) => `${fmtNum(n)}${u}`).join(' ') : '0c';
}

// At most a few on show: the rest behind one "N more", the data complete.
function capped(items, shown, more, cls) {
  const list = h('ul', { class: cls }, items.slice(0, shown));
  if (items.length <= shown) return list;
  const rest = h('ul', { class: cls + ' more', hidden: true }, items.slice(shown));
  const b = h('button', { type: 'button', class: 'morebtn', 'aria-expanded': 'false', text: more(items.length - shown) });
  b.addEventListener('click', () => {
    const open = rest.hidden;
    rest.hidden = !open;
    b.setAttribute('aria-expanded', String(open));
    b.textContent = open ? 'Show fewer' : more(items.length - shown);
  });
  return h('div', {}, list, rest, b);
}

function xpBar(hd) {
  if (hd.at_level_cap) return h('p', { class: 'xpline', text: 'Level cap reached' });
  const pctv = hd.xp_max > 0 && hd.xp != null ? Math.max(0, Math.min(1, hd.xp / hd.xp_max)) : null;
  const rested = hd.rested_xp && pctv !== null ? Math.min(hd.rested_xp, hd.xp_max - (hd.xp || 0)) : 0;
  const exact = pctv !== null ? `${fmtNum(hd.xp)} / ${fmtNum(hd.xp_max)} XP` : null;
  const percent = pctv > 0 && pctv < 0.01 ? '<1%' : `${Math.floor(pctv * 100)}%`;
  const fillEl = h('i', { class: 'fill', 'width%': pctv === null ? 0 : pctv * 100 });
  const rest = rested > 0 ? h('i', { class: 'rest', 'width%': Math.min(100, (pctv || 0) * 100 + (rested / hd.xp_max) * 100),
    title: `${fmtNum(hd.rested_xp)} rested XP: kills give double until it runs out` }) : null;
  const rt = restedTile(hd, hd.rested_xp && hd.xp_max ? hd.rested_xp / hd.xp_max : null);
  return h('div', { class: 'xpwrap ovxp' },
    h('div', { class: 'xpline' },
      h('span', {}, pctv !== null ? h('strong', { text: percent, title: exact }) : 'No XP reading yet',
        pctv !== null ? ` of level ${hd.level}` : null),
      hd.eta_s ? h('span', {}, 'level ', h('strong', { text: hd.level + 1 }), ` in ${dur(hd.eta_s)} of play`) : null),
    pctv !== null ? h('div', { class: 'xpbar' + (rested > 0 ? ' rested' : ''), role: 'progressbar', 'aria-label': 'Experience this level',
      'aria-valuemin': 0, 'aria-valuemax': hd.xp_max || 0, 'aria-valuenow': hd.xp, 'aria-valuetext': exact, title: exact }, rest, fillEl, h('i', { class: 'ticks' })) : null,
    hd.rested_state || hd.rested_xp != null ? h('p', { class: 'xpline sub', title: rt.sub,
      text: rested > 0 ? `${fmtNum(hd.rested_xp)} rested XP`
        : rt.value === 'none' ? (hd.resting ? 'Resting · no banked XP yet' : 'No rested XP') : `Rested XP: ${rt.value}` }) : null);
}
// One thing to do in the next session: its number, what, where, and the link.
function sessionMove(mv, nowZone) {
  const [label, go] = MOVE_KIND[mv.kind] || ['Note', 'See it'];
  const fg = mv.figure;
  const target = mv.kind === 'profession' && mv.link === '#gear' ? '#professions' : mv.link;
  const a = h('a', { class: 'mgo', href: target, text: go });
  a.addEventListener('click', (ev) => { ev.preventDefault(); goTo(target); });
  let where = null;
  if (mv.kind === 'upgrade' && mv.source) where = sourceLine(mv.source);
  else if ((mv.kind === 'riding' || mv.kind === 'profession') && (mv.skill?.trainers || []).length) {
    const t = mv.skill.trainers[0];
    where = h('span', {}, 'Trainer: ', whRef(t), t.zone ? [', ', whRef(t.zone)] : null,
      t.x != null ? h('span', { class: 'sub', text: ` (${t.x.toFixed(1)}, ${t.y.toFixed(1)})` }) : null);
  } else if (mv.kind === 'dungeon' && mv.zone) where = h('span', {}, whRef(mv.zone), levelRange(mv.zone.levels) ? ` levels ${levelRange(mv.zone.levels)}` : '');
  else if (mv.kind === 'deaths_zone' && mv.zone) where = h('span', {}, 'In ', whRef(mv.zone));
  else if ((mv.kind === 'analysis' || mv.kind === 'slow_steps') && mv.detail) where = h('span', { text: mv.detail });
  else if (mv.kind === 'enchant' && (mv.items || []).length) {
    // The bare slots' items, and the meta's enchant for each when it names one (as moveEl).
    const ens = (mv.enchants || []).filter((e) => e.name);
    where = h('span', {}, h('span', {}, ...mv.items.flatMap((it, i) => [i ? ', ' : '', it.url ? whRef(it) : it.name])),
      ens.length ? h('span', { class: 'sub' }, '. ', ...ens.flatMap((e, i) => [i ? '; ' : '', `${e.slot}: `, e.url ? whRef(e) : e.name, e.note ? ` (${e.note})` : ''])) : null);
  }
  const title = mv.kind === 'upgrade' && mv.item ? itemWithLink(mv.item) : h('span', { class: 'mtitle', text: mv.title || mv.text });
  return h('li', { class: 'smove k-' + mv.kind },
    h('div', { class: 'sfig' }, fg ? [h('b', { text: fg.value }), h('span', { text: fg.label })] : h('span', { class: 'skind', text: label })),
    h('div', { class: 'sbody' }, h('div', { class: 'swhat' }, title),
      where ? h('div', { class: 'swhere' }, where) : null,
      mv.action ? h('div', { class: 'sact', text: mv.action }) : null),
    a);
}
// Pace against Polestar's route per level (insights.on_track per_level):
// each level's played over planned time from the 1.0× line, in the
// server's tone for that level, the ratio printed on the newest.
function paceTrend(rows) {
  return (W) => {
    const got = rows.filter((r) => r.ratio != null);
    if (!got.length) return null;
    const H = 150;
    const m = { l: 34, r: 6, t: 16, b: 22 };
    // Round ends (half steps): the axis reads 0.5×, 1×, 2×, never 1.6×.
    const hi = Math.ceil(Math.max(1.5, ...got.map((r) => r.ratio)) * 2) / 2;
    const lo = Math.floor(Math.min(0.5, ...got.map((r) => r.ratio)) * 2) / 2;
    const y = (v) => m.t + (H - m.t - m.b) * (1 - (v - lo) / (hi - lo));
    const band = (W - m.l - m.r) / rows.length;
    const bw = Math.max(4, Math.min(20, band - 4));
    const svg = svgOf(W, H, `Played time over Polestar’s route time per level, levels ${rows[0].level} to ${rows[rows.length - 1].level}`);
    const { wrap, bind } = plot(svg, W);
    for (const v of [lo, 1, hi].filter((v, i, a) => a.indexOf(v) === i)) {
      svg.append(s('line', { class: v === 1 ? 'baseline' : 'grid-line', x1: m.l, x2: W - m.r, y1: y(v), y2: y(v) }),
        s('text', { class: 'axis', x: m.l - 6, y: y(v) + 4, 'text-anchor': 'end', text: `${+v.toFixed(1)}×` }));
    }
    rows.forEach((r, i) => {
      const cx = m.l + band * (i + 0.5);
      const g = s('g', { class: 'col' }, s('rect', { class: 'hit', x: cx - band / 2, y: m.t, width: band, height: H - m.t - m.b }));
      if (r.ratio != null) {
        g.append(s('path', { class: `mk ${TONE[r.tone] || 'c1'}`, d: colPath(cx - bw / 2, bw, y(1), y(r.ratio)) }));
        if (i === rows.length - 1) g.append(s('text', { class: 'vlabel', x: cx, y: r.ratio >= 1 ? y(r.ratio) - 5 : y(r.ratio) + 14, 'text-anchor': 'middle', text: fmtX(r.ratio) }));
      }
      g.append(s('text', { class: 'axis', x: cx, y: H - 5, 'text-anchor': 'middle', text: r.level }));
      bind(g, [`Level ${r.level}: ${r.ratio != null ? fmtX(r.ratio) : 'no ratio'}`, `${dur(r.seconds)} played, ${dur(r.route_s)} on the route`], cx);
      svg.append(g);
    });
    return wrap;
  };
}
function paceCard(ov) {
  const tr = ov.on_track || {};
  const rows = tr.per_level || [];
  const lv = tr.route_levels || [];
  const kids = [h('h2', { text: 'Pace' })];
  if (!tr.route_ratio) {
    kids.push(h('p', { class: 'empty', text: cap(tr.verdict_why || 'Finish a level with Polestar on to see your pace against its route') + '.' }));
    return h('section', { class: 'block ovcard ovpace', 'aria-label': 'Pace' }, kids);
  }
  const tones = [...new Map(rows.filter((r) => r.tone).map((r) => [r.tone, r.verdict || ''])).entries()];
  kids.push(h('dl', { class: 'kpis small' }, kpi(fmtX(tr.route_ratio), 'Polestar’s route time',
    `${cap(tr.verdict)}, level${lv.length > 1 ? `s ${lv[0]}-${lv[lv.length - 1]}` : ` ${lv[0]}`}`)),
  rows.length ? chartHost('pace', paceTrend(rows)) : null,
  rows.length ? legend([['tick', '1.0×: on the route'], ...tones.map(([t, words]) => [`mk ${TONE[t]}`, cap(words)])]) : null,
  rows.length ? twin('Pace per level', ['Level', 'Played', 'Route', 'Ratio'], rows.map((r) => [r.level, dur(r.seconds), dur(r.route_s), r.ratio != null ? fmtX(r.ratio) : ''])) : null);
  const a = h('a', { class: 'mgo', href: '#levels', text: 'See the climb' });
  a.addEventListener('click', (ev) => { ev.preventDefault(); goTo('#levels'); });
  kids.push(a);
  return h('section', { class: 'block ovcard ovpace', 'aria-label': 'Pace' }, kids);
}
// The Kill speed card (/api/fights): the speed never alone, its level gap
// and pull size beside it and the newest build's like-for-like index, or
// why there is none. `f` undefined: not read yet.
function killCard(f) {
  const kids = [h('h2', { text: 'Kill speed' })];
  const go = (text) => {
    const a = h('a', { class: 'mgo', href: '#fights', text });
    a.addEventListener('click', (ev) => { ev.preventDefault(); goTo('#fights'); });
    return a;
  };
  if (f === undefined) return [...kids, h('p', { class: 'empty', text: 'Reading your fights…' })];
  if (!f || !f.basis) return [...kids, h('p', { class: 'empty', text: 'Unknown: no fight in the combat log and no combat record yet.' }), f && f.do ? go('Turn the combat log on') : null];
  if (f.do && f.do.rule !== 'combatlog') kids.push(fightDo(f));
  if (f.basis === 'recorder') {
    return [...kids, h('dl', { class: 'kpis small' }, kpi(secs(f.s_per_kill), 'in combat a kill', 'counted by Polestar Recorder')),
      h('p', { class: 'cnote', text: 'No combat log yet: no level gap, pull size or build comparison.' }), go('See fights')];
  }
  const mx = f.mix || {};
  const mixed = mx.level_gap != null || mx.pull_creatures != null;
  kids.push(h('dl', { class: 'kpis small' },
    kpi(secs(f.s_per_kill), 'a kill', `${fmtNum(f.fights)} fights`),
    mixed && mx.level_gap != null ? kpi(`${mx.level_gap > 0 ? '+' : ''}${Number(mx.level_gap).toFixed(1)}`, 'levels, mobs against you') : null,
    mixed && mx.pull_creatures != null ? kpi(Number(mx.pull_creatures).toFixed(1), 'mobs a pull') : null));
  const bs = f.builds || [];
  const lf = (bs[bs.length - 1] || {}).like_for_like;
  const name = (b) => `${b.spec || ''} ${b.build || ''}`.trim();
  if (lf && (lf.index != null || lf.dps_index != null)) {
    const sk = Array.isArray(lf.s_per_kill) && lf.s_per_kill[0] != null && lf.s_per_kill[1] != null ? lf.s_per_kill : null;
    kids.push(h('p', { class: 'kline' }, 'Since ', h('b', { text: name(bs[bs.length - 1]) }), ', on like fights'),
      sk ? chartHost('idx', killPair(sk, lf.word)) : null,
      h('p', { class: 'kline' },
        lf.index != null ? [h('b', { text: `${Number(lf.index).toFixed(2)}×` }), ` time a kill, ${lf.word}`] : null,
        lf.index != null && lf.dps_index != null ? '; ' : null,
        lf.dps_index != null ? [h('b', { text: `${Number(lf.dps_index).toFixed(2)}×` }), ` damage, ${lf.dps_word}`] : null),
      Array.isArray(lf.fights_used) ? h('p', { class: 'cnote', text: `${fmtNum(lf.fights_used[1])} like fights after the change, ${fmtNum(lf.fights_used[0])} before` }) : null);
  } else if (bs.length >= 2 && lf) {
    kids.push(h('p', { class: 'kline' }, h('b', { text: 'Since your last talent change: can’t tell yet. ' }), h('span', { class: 'sub', text: cap(lf.why || 'too few like fights') + '.' })));
  } else {
    kids.push(h('p', { class: 'kline sub', text: 'One talent build so far: nothing to compare yet.' }));
  }
  kids.push(go('See fights'));
  return kids;
}
// The newest talent change on like fights: seconds a kill before (ring) and
// after (dot) on one labelled line, the server's word beside it.
function killPair(pair, word) {
  return (W) => {
    const [a, c] = pair.map(Number);
    const lo = Math.min(a, c);
    const hi = Math.max(a, c);
    const pad = Math.max((hi - lo) * 0.6, hi * 0.05, 0.5);
    const H = 40;
    const m = { l: 30, r: 30 };
    const sx = (v) => m.l + ((v - (lo - pad)) / (hi - lo + 2 * pad)) * (W - m.l - m.r);
    const svg = svgOf(W, H, `Seconds a kill: ${a} before, ${c} after, ${word}`);
    svg.append(s('line', { class: 'grid-line', x1: m.l, x2: W - m.r, y1: 12, y2: 12 }),
      s('g', { class: 'dumb' }, s('line', { class: 'stem', x1: sx(a), x2: sx(c), y1: 12, y2: 12 }),
        s('circle', { class: 'before', cx: sx(a), cy: 12, r: 5 }), s('circle', { class: 'after', cx: sx(c), cy: 12, r: 6 })),
      s('text', { class: 'axis', x: W / 2, y: 34, 'text-anchor': 'middle', text: `${a.toFixed(1)} s a kill before, ${c.toFixed(1)} s after` }));
    return svg;
  };
}
function overviewKill(f) {
  const el = $('#combat-evidence');
  if (el && !STATIC) fill(el, h('section', { class: 'block ovcard ovkill', 'aria-label': 'Kill speed' }, ...killCard(f)));
}
// Gold against the mount goal (/api/plan tiers, wowstats/plan): the purse
// and the share saved, the time to it at the measured rate.
function goldNet(rows) {
  return (W) => {
    const H = 80;
    const m = { l: 34, r: 4, t: 8, b: 16 };
    const got = rows.filter((r) => r.gold?.net_copper != null);
    const max = Math.max(...got.map((r) => Math.abs(r.gold.net_copper)), 1);
    const y0 = m.t + (H - m.t - m.b) / 2;
    const k = (H - m.t - m.b) / 2 / max;
    const band = (W - m.l - m.r) / rows.length;
    const bw = Math.max(1, Math.min(22, band * .7));
    const every = Math.max(1, Math.ceil(24 / band));
    const svg = svgOf(W, H, `Net gold over the last ${rows.length} levels`);
    const { wrap, bind } = plot(svg, W);
    // The scale: 0 and a round amount of gold each way.
    const tk = roundBelow(max / 10000);
    svg.append(s('line', { class: 'baseline', x1: m.l, x2: W - m.r, y1: y0, y2: y0 }),
      s('text', { class: 'axis', x: m.l - 5, y: y0 + 4, 'text-anchor': 'end', text: '0' }));
    if (tk) {
      for (const sg of [1, -1]) {
        const yy = y0 - sg * tk * 10000 * k;
        svg.append(s('line', { class: 'grid-line', x1: m.l, x2: W - m.r, y1: yy, y2: yy }),
          s('text', { class: 'axis', x: m.l - 5, y: yy + 4, 'text-anchor': 'end', text: `${sg > 0 ? '+' : '−'}${tk}g` }));
      }
    }
    rows.forEach((r, i) => {
      const g = r.gold || {};
      const cx = m.l + band * (i + 0.5);
      const el = s('g', { class: 'col' }, s('rect', { class: 'hit', x: cx - band / 2, y: 0, width: band, height: H }),
        s('text', { class: 'axis', x: cx, y: H - 3, 'text-anchor': 'middle', text: i % every === 0 ? r.level : '' }));
      if (g.net_copper == null) {
        // No figure for that level: a visible gap, the server's why on hover.
        el.append(s('text', { class: 'axis', x: cx, y: y0 + 4, 'text-anchor': 'middle', text: '–' }));
        bind(el, [`Level ${r.level}: no figure`, g.why || null], cx);
      } else {
        const up = g.net_copper >= 0;
        el.append(s('path', { class: `mk ${up ? 'c1' : 'c0'}`, d: colPath(cx - bw / 2, bw, y0, y0 - g.net_copper * k) }));
        bind(el, [`Level ${r.level}: ${up ? '+' : '−'}${coinText(Math.abs(g.net_copper))} net`,
          g.to_level ? `Purse readings through level ${g.to_level}` : null], cx);
      }
      svg.append(el);
    });
    return wrap;
  };
}
// Where the money comes from and goes (wowstats/analysis/pages.py gold_ledger: ForeverDB_Helper's ledger by
// source, the MCP character_summary's play.gold): per source the gold in (right) and out (left) an online hour,
// over the recent sessions or all time. The auction lines open what the house's mail says sold or was bought,
// each item with its price history.
const AH_OUTCOME = { 'mail in (auction sales, money sent)': 'sale', 'auction purchases and deposits': 'buy' };
function goldLedger(led) {
  const box = h('div', { class: 'gledger' });
  let view = led.recent ? 'recent' : 'all_time';
  let open = null;
  const mail = led.auction_mail || [];
  const draw = () => {
    const w = led[view];
    const hours = (w.online_s || 0) / 3600;
    const per = (c) => (hours > 0 ? Math.round(c / hours) : c);
    const rows = (w.by_source || []).filter((r) => r.in_copper || r.out_copper);
    const net = rows.reduce((a, r) => a + r.net_copper, 0);
    const toggle = led.recent ? h('div', { class: 'order', role: 'group', 'aria-label': 'Ledger window' },
      [['recent', 'Recent'], ['all_time', 'All time']].map(([k, t]) => {
        const b = h('button', { type: 'button', 'aria-pressed': String(view === k), text: t });
        b.addEventListener('click', () => { view = k; draw(); });
        return b;
      })) : null;
    const sign = (c) => (c >= 0 ? '+' : '\u2212') + priceText(Math.abs(c));
    const items = open && mail.filter((m) => m.outcome === AH_OUTCOME[open]);
    fill(box, h('div', { class: 'gl-head' }, h('h3', { text: 'Where the gold goes' }), toggle),
      h('p', { class: 'kline', text: hours > 0 ? `${sign(per(net))} an hour net, ${dur(w.online_s)} online` + (view === 'recent' ? ' (recent sessions)' : '')
        : `${sign(net)} net` }),
      rows.length ? chartHost('gledgerc', ledgerChart(rows, per, hours > 0, (src) => { open = open === src ? null : src; draw(); }, open))
        : h('p', { class: 'sub', text: 'No money moved through a window the ledger names.' }),
      legend([['c1', 'in'], ['mk c0', 'out'], hours > 0 ? null : ['note', 'totals: no online time measured']]),
      items && items.length ? h('ul', { class: 'gl-items', 'aria-label': open }, items.slice(0, 12).map((m) => h('li', {},
        m.item_id ? historyButton({ item_key: String(m.item_id), item: m.item }, m.item || `item ${m.item_id}`) : h('span', { text: m.item || 'unnamed item' }),
        h('span', { class: 'r', text: `${m.qty ? fmtNum(m.qty) + ' × ' : ''}${priceText(m.price_copper)}` + (m.cut_copper ? `, cut ${priceText(m.cut_copper)}` : '') + `, net ${priceText(Math.abs(m.net_copper))}` })))) : null,
      items && !items.length ? h('p', { class: 'sub', text: 'The auction house mail names no item for this line yet.' }) : null);
  };
  draw();
  return box;
}
function ledgerChart(rows, per, hourly, onPick, open) {
  return (W) => {
    const rowH = 26, lab = Math.min(190, W * 0.38), m = { l: lab, r: 64, t: 4, b: 4 };
    const H = m.t + m.b + rows.length * rowH;
    const maxIn = Math.max(...rows.map((r) => per(r.in_copper)), 0);
    const maxOut = Math.max(...rows.map((r) => per(r.out_copper)), 0);
    const span = W - m.l - m.r;
    const x0 = m.l + span * (maxIn + maxOut ? maxOut / (maxIn + maxOut) : 0.5);
    const k = (maxIn + maxOut) ? span / (maxIn + maxOut) : 0;
    const svg = svgOf(W, H, 'Gold in and out by source');
    const { wrap, bind } = plot(svg, W);
    svg.append(s('line', { class: 'baseline', x1: x0, x2: x0, y1: m.t, y2: H - m.b }));
    rows.forEach((r, i) => {
      const y = m.t + i * rowH, bh = 14, by = y + (rowH - bh) / 2;
      const inV = per(r.in_copper), outV = per(r.out_copper);
      const ah = r.source in AH_OUTCOME;
      const g = s('g', { class: 'col' + (ah ? ' pickable' : '') + (open === r.source ? ' sel' : '') },
        s('rect', { class: 'hit', x: 0, y, width: W, height: rowH }),
        s('text', { class: 'axis', x: lab - 8, y: y + rowH / 2 + 4, 'text-anchor': 'end', text: (ah ? '\u25B8 ' : '') + r.source }));
      if (inV) g.append(s('rect', { class: 'mk c1', x: x0, y: by, width: Math.max(1, inV * k), height: bh, rx: 3 }));
      if (outV) g.append(s('rect', { class: 'mk c0', x: x0 - Math.max(1, outV * k), y: by, width: Math.max(1, outV * k), height: bh, rx: 3 }));
      g.append(s('text', { class: 'vlabel', x: W - 4, y: y + rowH / 2 + 4, 'text-anchor': 'end',
        text: (r.net_copper >= 0 ? '+' : '\u2212') + priceText(Math.abs(per(r.net_copper))) }));
      bind(g, [`${r.source}: ${r.net_copper >= 0 ? '+' : '\u2212'}${priceText(Math.abs(per(r.net_copper)))} net${hourly ? ' an hour' : ''}`,
        `in ${priceText(inV)}, out ${priceText(outV)}${hourly ? ' an hour' : ''}`, `${fmtNum(r.changes)} money changes`,
        ah ? 'Click for the items' : null], x0);
      if (ah) g.addEventListener('click', () => onPick(r.source));
      svg.append(g);
    });
    return [wrap, twin('Gold by source', ['Source', 'In', 'Out', 'Net'],
      rows.map((r) => [r.source, priceText(per(r.in_copper)), priceText(per(r.out_copper)), priceText(Math.abs(per(r.net_copper)))]))];
  };
}

function goldActivity(rows) {
  const sources = { measured: 'Share of trainer visit', 'game price': 'Trainer quote', 'forever price': 'Server price',
    estimated: 'Estimated price', 'quest turn-in': 'Reward received' };
  const names = { flight: 'Flight', recipe: 'Recipe', 'other learned': 'Spell', 'quest reward': 'Quest' };
  function entry(row) {
    const reward = row.kind === 'quest reward';
    const fallback = names[row.kind] || cap(row.kind);
    return h('li', {},
      h('strong', { text: row.name || (row.ref_id ? `${fallback} #${row.ref_id}` : fallback) }),
      h('span', { class: 'amount', text: row.copper == null ? 'Price unknown' : (reward ? '+' : '−') + coinText(row.copper) }),
      h('small', { text: `${when(row.at)} · ${row.kind}` }),
      row.copper != null && h('small', { class: 'amount', text: sources[row.basis] || row.basis }));
  }
  const spending = rows.filter(row => row.kind !== 'quest reward');
  const rewards = rows.filter(row => row.kind === 'quest reward');
  return h('div', { class: 'gold-activity' }, h('h3', { text: 'Recent training and travel' }),
    spending.length ? h('ol', {}, spending.slice(0, 5).map(entry)) : h('p', { class: 'sub', text: 'No training or travel recorded yet.' }),
    spending.length > 5 && h('details', {}, h('summary', { text: `Earlier activity (${spending.length - 5})` }),
      h('ol', {}, spending.slice(5).map(entry))),
    rewards.length > 0 && h('details', {}, h('summary', { text: `Recent quest rewards (${rewards.length})` }),
      h('ol', {}, rewards.map(entry))),
    h('p', { class: 'cnote', text: 'Quest turn-ins record the reward. Training costs use the source beside each amount. Vendor and auction purchases, repairs and mail have no receipts in these saves.' }));
}

function goldCard(s, data) {
  const hd = data?.header;
  const host = $('#economy-evidence');
  if (!host) return;
  const el = h('section', { class: 'block ovcard ovgold', 'aria-label': 'Gold' });
  fill(host, el);
  const kids = [h('h2', { text: 'Gold' })];
  const purse = hd && 'money_copper' in hd ? coins(hd.money_copper) : s && s.gold ? s.gold : null;
  kids.push(h('dl', { class: 'kpis small' }, h('div', { title: hd?.money_at ? `Purse saved ${when(hd.money_at)}` : null }, h('dt', { text: 'in your purse' }), h('dd', {}, purse || 'unknown')),
    s && s.gold_rate ? kpi(s.gold_rate, 'net', s.gold_rate_window ? `over ${s.gold_rate_window}` : null) : null));
  if (data?.gold_ledger?.all_time) kids.push(goldLedger(data.gold_ledger));
  if (Array.isArray(data?.gold_activity)) kids.push(goldActivity(data.gold_activity));
  const t = s && s.available ? (s.tiers || []).find((x) => !x.bought) : null;
  if (t && !t.quest) {
    kids.push(h('div', { class: 'goal' },
      h('p', { class: 'goalline' }, h('b', { text: `Riding at ${t.level}` }), `: ${t.need} needed, `, h('b', { text: t.left }), ' to go'),
      t.pct != null ? meter(t.pct / 100, 'c1', `${t.pct}% saved`) : null,
      h('p', { class: 'cnote', text: t.pct != null ? `${t.pct}% saved` + (t.eta ? `, about ${t.eta} of play at ${s.gold_rate}` : t.purse_fell ? `; the purse fell over ${s.gold_rate_window}` : t.eta_why ? `; time ${t.eta_why}` : '') : '' })));
  } else if (s && !s.available) {
    kids.push(h('p', { class: 'cnote', text: s.why ? `No mount goal yet: ${s.why}.` : 'No mount goal yet.' }));
  }
  // Gold per level (the char answer's levels[].gold, server-made): the net of
  // the last levels as small bars.
  const lv = (data?.levels || [])
    .filter((l) => l.gold).slice(-8);
  if (lv.filter((l) => l.gold.net_copper != null).length >= 2) {
    kids.push(h('p', { class: 'kline', text: `Net gold, the last ${lv.length} levels` }),
      chartHost('goldnet', goldNet(lv)));
  }
  fill(el, ...kids);
}

// A saved Overview can outlive an auction scan. The same age check applies
// to the landing suggestion and the longer Session list.
function availableMoves(ov) {
  return (ov.moves || []).filter(mv =>
    (mv.source?.kind !== 'ah' || recentListing(mv.source)) &&
    (!mv.item?.with?.price_copper || recentListing(mv.item.with)));
}

function overviewLink(target, label) {
  const link = h('a', { class: 'mgo', href: target, text: label });
  link.addEventListener('click', ev => { ev.preventDefault(); goTo(target); });
  return link;
}

function routeHeading(route) {
  return [route.guide_title || route.guide, `Step ${route.anchor_step}`].filter(Boolean).join(' · ');
}

function renderOverview(ov, err) {
  const el = $('#ovtop');
  if (err) { fill(el, h('p', { class: 'err', text: `Couldn’t read the overview: ${err}.` })); return; }
  const hd = ov.header || {};
  const name = hd.name || (state.char || '').split('-')[0];
  const zone = (ov.now || []).find(c => c.zone)?.zone;
  const moves = availableMoves(ov);
  const route = !hd.at_level_cap && ov.current_route?.anchor_step ? ov.current_route : null;
  const guideHost = $('#route-current');
  if (guideHost) {
    guideHost.hidden = !route;
    if (route) fill(guideHost, h('section', { class: 'block' }, h('h2', { text: 'Current guide step' }),
      h('p', { class: 'headline', text: routeHeading(route) }), route.anchor_title && h('p', { text: route.anchor_title })));
  }
  const next = h('section', { class: 'ovnext ovmoves', 'aria-label': 'Next step' },
    h('h2', { text: route ? 'Resume your guide' : 'Next step' }));
  if (route) {
    next.append(h('p', { class: 'routestep', text: routeHeading(route) }));
    if (route.anchor_title) next.append(h('p', { class: 'routetitle', text: route.anchor_title }));
    next.append(overviewLink('#route-current', 'Open route & travel'));
  } else {
    const action = moves.find(mv => ['upgrade', 'profession', 'talents', 'enchant', 'riding', 'dungeon', 'prep'].includes(mv.kind));
    if (action) next.append(h('ol', { class: 'smoves' }, sessionMove(action, zone?.name)));
    else next.append(h('p', { text: hd.at_level_cap ? 'Review your equipped gear and choose a PvE or PvP goal.'
      : hd.level ? 'No confirmed guide step or upgrade in this save.' : 'No character progress recorded yet. Play with Polestar Recorder on, then /reload.' }));
    if (!action && hd.at_level_cap) next.append(overviewLink('#gear', 'Review equipment'));
  }
  const last = ov.last_session;
  const identity = [hd.level ? `Level ${hd.level}` : null, [hd.race, hd.spec, hd.class].filter(Boolean).join(' ')].filter(Boolean).join(' · ');
  const status = h('div', { class: 'ovident' }, h('h1', { text: name }), h('p', { class: 'line', text: identity }),
    zone || hd.zone ? h('p', { class: 'ovzone' }, zone ? whRef(zone) : hd.zone) : null,
    xpBar(hd), h('div', { class: 'ovstamp' },
      hd.seen ? h('time', { datetime: hd.seen, title: when(hd.seen), text: `Last recorded ${ago(hd.seen)}` }) : null,
      last?.seconds > 0 ? h('span', { title: when(last.end), text: `Last session ${dur(last.seconds)}` }) : null));
  const banner = h('section', { class: 'plate banner ovbanner progression' }, status, next);
  const colour = classColour(hd.class);
  if (colour) banner.style.setProperty('--class', colour);
  const links = h('nav', { class: 'ovlinks', 'aria-label': 'Character shortcuts' }, feat('plan') ? overviewLink('#planbox', 'Plan a session') : overviewLink('#session', 'Session suggestions'));
  if (route) {
    const upgrade = moves.find(mv => mv.kind === 'upgrade' && mv.item?.name);
    if (upgrade) {
      const source = upgrade.source;
      links.append(h('span', { class: 'ovupgrade' }, overviewLink(upgrade.link || '#advice', `Upgrade: ${upgrade.item.name}`),
        source?.kind === 'ah' && source.price_copper != null ? h('small', {
          text: `${coinText(source.price_copper)} · ${SEEN[ahAge(source)] || 'last scan'}`, title: source.seen_day }) : null));
    }
  }
  fill(el, banner, links);
  const progress = $('#progress-evidence');
  if (progress) fill(progress, paceCard(ov));
}

async function loadSession(name, overview) {
  const current = latestRequest('session');
  const host = $('#sessionmoves');
  const done = panelWait(host, 'your session suggestions');
  let analysis;
  try {
    [analysis] = await Promise.all([getAnalysis(name), overview]);
  } finally {
    done();
  }
  if (!current() || name !== state.char) return;
  const ov = state.overview;
  if (!ov) {
    fill(host, h('p', { class: 'empty', text: 'Session suggestions could not be read.' }));
    return;
  }
  const served = availableMoves(ov);
  const mine = analysisMoves(analysis?.available && (!analysis.char || analysis.char === name) ? analysis : null,
    ov.header?.at_level_cap ? null : ov.current_route);
  const moves = [...served.slice(0, 2), ...mine.slice(0, 1), ...served.slice(2), ...mine.slice(1)];
  const zone = (ov.now || []).find(c => c.zone)?.zone?.name;
  fill(host, h('section', { class: 'block ovmoves', 'aria-label': 'Session suggestions' }, h('h2', { text: 'Session suggestions' }),
    moves.length ? h('ol', { class: 'smoves' }, moves.slice(0, 3).map(mv => sessionMove(mv, zone)))
      : h('p', { class: 'empty', text: 'No suggestions in this save.' }),
    moves.length > 3 ? h('details', { class: 'ovmore' }, h('summary', { text: `Also worth doing (${moves.length - 3})` }),
      h('ul', { class: 'moves' }, moves.slice(3).map(mv => moveEl(mv, zone)))) : null));
}

// ------------------------------------------------------------ this week on Forever

// The weekly digest (wowstats/news.py): one line per piece of news in our
// words, what concerns your characters first; the earlier weeks a click
// away. Dates and actions only: the sources stay in the data and the MCP.
const NEWS_CAT = { opening: 'Opening', phase: 'Phase', event: 'Event', patch: 'Patch', hotfix: 'Hotfix', class: 'Class',
  meta: 'Meta', 'known-issue': 'Known issue', pvp: 'PvP', economy: 'Economy', announcement: 'Coming' };
function loadSessionNews() {
  const box = $('#ovnews');
  const host = box.firstElementChild || h('section', { class: 'block ovnews', id: 'news', 'aria-label': 'This week on Forever', hidden: true });
  if (!host.parentNode) box.append(host);
  return loadNews(host, null);
}
async function loadNews(host, week) {
  const name = state.char;
  const current = latestRequest('news');
  try {
    const n = await getJSON(api('news', { name, week }));
    if (current()) renderNews(host, n);  // the last week asked for
  } catch (e) { if (current()) host.hidden = true; }
}
function newsLine(it) {
  // Something to do: a dated event that concerns you (its prep is in the
  // meta box), or a change to your class. An undated announcement has none.
  const dated = it.event && it.event.starts;
  const go = it.for_you && (dated || it.category === 'class' || it.category === 'meta')
    ? h('a', { class: 'mgo', href: '#meta', text: dated ? 'See what to prepare' : 'See the meta' }) : null;
  if (go) go.addEventListener('click', (ev) => { ev.preventDefault(); goTo('#meta'); });
  const when = it.event ? (it.event.starts ? `on ${metaDate(it.event.starts)}` : it.event.window ? `${it.event.window}, no date yet` : 'announced, no date') : null;
  return h('li', { class: 'move nwitem' + (it.for_you ? ' you' : '') },
    h('span', { class: 'mk', text: NEWS_CAT[it.category] || 'News' }),
    h('div', { class: 'mbody' },
      h('div', { class: 'mwhat' }, h('span', { class: 'mtitle', text: it.title }), it.for_you ? h('span', { class: 'pill', text: 'for you' }) : null),
      h('div', { class: 'mwhy' }, h('span', { text: it.text }), when ? h('span', { class: 'mact', text: cap(when) + '.' }) : null,
        it.date ? h('span', { class: 'sub', text: metaDate(it.date) }) : null)),
    go);
}
// What players are saying (wowstats/news.py community): the week's busiest
// forum and r/wowforever threads, our one line each, a link to the thread.
// Opinions, set apart from the news and never shown as fact.
function communityLine(it) {
  const n = it.replies ? `${it.replies} ${it.replies === 1 ? 'reply' : 'replies'}` : null;
  return h('li', { class: 'move nwsaid' + (it.for_you ? ' you' : '') },
    h('span', { class: 'mk', text: 'Players' }),
    h('div', { class: 'mbody' },
      h('div', { class: 'mwhat' }, h('a', { class: 'mtitle', href: it.url, target: '_blank', rel: 'noopener noreferrer', text: it.title }),
        it.for_you ? h('span', { class: 'pill', text: 'your class' }) : null),
      h('div', { class: 'mwhy' }, it.text ? h('span', { text: it.text }) : null,
        h('span', { class: 'sub', text: [it.where, n, it.date ? metaDate(it.date) : null].filter(Boolean).join(' · ') }))));
}
function renderCommunity(list) {
  if (!(list || []).length) return null;
  return h('details', { class: 'nwcommunity more' },
    h('summary', {}, `What players are saying (${list.length} threads)`, h('span', { class: 'metawhen', text: ' opinions, not facts' })),
    h('ul', { class: 'moves' }, ...list.map(communityLine)));
}
function renderNews(host, n) {
  if (!n || !n.available || !((n.items || []).length || (n.community || []).length)) { host.hidden = true; return; }
  host.hidden = false;
  const others = (n.weeks || []).filter((w) => w.week !== n.week);
  const nav = others.length ? h('p', { class: 'nwweeks' }, 'Earlier weeks: ', ...others.slice(0, 8).flatMap((w, i) => {
    const b = h('button', { type: 'button', class: 'linkish', text: `week to ${metaDate(w.week)}` });
    b.addEventListener('click', () => loadNews(host, w.week));
    return [i ? ', ' : '', b];
  })) : null;
  const latest = (n.weeks || [])[0];
  const back = latest && n.week !== latest.week ? h('button', { type: 'button', class: 'linkish', text: 'Back to this week' }) : null;
  if (back) back.addEventListener('click', () => loadNews(host, null));
  fill(host, h('h2', {}, n.week === (latest || {}).week ? 'This week on Forever' : `Forever, week to ${metaDate(n.week)}`,
    n.week ? h('span', { class: 'metawhen', text: ` week to ${metaDate(n.week)}` }) : null),
  (n.items || []).length ? capped([...n.items.filter((x) => x.for_you), ...n.items.filter((x) => !x.for_you)].map(newsLine),
    2, (k) => `${k} more this week`, 'moves') : null,
  renderCommunity(n.community), nav, back);
}

// ------------------------------------------------------------ timeline and back in time

const TL_NAMES = { level: 'Levels', session: 'Sessions', dungeon: 'Dungeons', death: 'Deaths', gear: 'Gear', profession: 'Professions', guide: 'Guides' };
async function loadTimeline() {
  const current = latestRequest('timeline');
  try {
    const t = await getJSON(api('timeline', { name: state.char }), { panel: $('#timeline'), what: 'your timeline' });
    if (!current()) return;
    state.timeline = t;
    renderTimeline(t, null);
  } catch (e) {
    if (current()) renderTimeline(null, e.message);
  }
}

function renderTimeline(t, err) {
  const el = $('#timeline');
  if (err) { fill(el, h('p', { class: 'err', text: `Couldn’t read the timeline: ${err}.` })); return; }
  if (!t.events) {
    // The public view: the level slider, the gear and the 3D look at each level.
    fill(el, h('div', { class: 'jhead' }, h('h2', { text: 'Level by level' }),
      h('p', { class: 'lede', text: t.levels.length ? 'Slide through the levels: what it wore at each one, and how it looked when the character sheet of that time was saved.'
        : 'Nothing recorded level by level for this character yet: Polestar’s splits fill this page once it has played with them on.' })),
      t.levels.length ? backInTime(t) : null);
    return;
  }
  state.tlOff = state.tlOff || new Set();
  const chips = h('div', { class: 'chips', role: 'group', 'aria-label': 'Show' }, t.kinds.map((k) => {
    const n = t.events.filter((e) => e.type === k).length;
    const b = h('button', { type: 'button', class: 'chip', 'aria-pressed': String(!state.tlOff.has(k)), text: `${TL_NAMES[k] || k} ${n}` });
    b.addEventListener('click', () => { if (state.tlOff.has(k)) state.tlOff.delete(k); else state.tlOff.add(k); renderTimeline(t, null); });
    return b;
  }));
  const shown = t.events.filter((e) => !state.tlOff.has(e.type));
  const list = shown.length ? h('ol', { class: 'tl' }, shown.slice(0, 300).map((e) => {
    const a = h('a', { href: e.link, text: e.text });
    a.addEventListener('click', (ev) => { ev.preventDefault(); goTo(e.link); });
    return h('li', { class: 'tl-' + e.type }, h('time', { datetime: e.t, text: `${day(e.t)} ${timeFmt.format(new Date(e.t))}` }), a);
  })) : h('p', { class: 'sub', text: t.events.length ? 'Nothing of those kinds.' : 'Nothing recorded yet. ' + RECORDER_ON });
  const kids = [h('div', { class: 'jhead' }, h('h2', { text: 'Timeline' }),
    h('p', { class: 'lede', text: 'Everything recorded, newest first. ' + (t.gear_history_since
      ? `Gear changes are known from ${day(t.gear_history_since)}, the first character sheet the shipper sent.`
      : 'No character sheet yet, so no gear changes.') }))];
  if (t.levels.length) kids.push(backInTime(t));
  kids.push(chips, list);
  fill(el, ...kids);
}

function backInTime(t) {
  const lv = t.levels;
  const cur = state.snapLevel && lv.includes(state.snapLevel) ? state.snapLevel : lv[lv.length - 1];
  state.snapLevel = cur;
  // The facts and gear, then the 3D model (kept from level to level: the
  // frame isn't reloaded: the 3D script dresses it again), then the talents.
  const info = h('div', { 'aria-live': 'polite' });
  const holder = h('div', { class: 'snapframe' });
  const tail = h('div');
  const out = h('div', { class: 'snapbody' }, info, holder, tail);
  out.parts = { info, holder, tail };
  const label = h('output', { text: `Level ${cur}` });
  const slider = h('input', { type: 'range', min: 0, max: lv.length - 1, step: 1, value: lv.indexOf(cur), 'aria-label': 'Level' });
  let tm;
  slider.addEventListener('input', () => {
    const l = lv[Number(slider.value)];
    // A timeline redraw can replace this slider before its timer fires.
    state.snapLevel = l;
    label.textContent = `Level ${l}`;
    clearTimeout(tm);
    tm = setTimeout(() => { if (out.isConnected && state.char === t.char) loadSnapshot(l, out); }, 200);
  });
  loadSnapshot(cur, out);
  return h('section', { class: 'plate snap' }, h('h2', { class: 'rule-title', text: 'Back in time' }),
    h('div', { class: 'snapctl' }, slider, label), out);
}

async function loadSnapshot(level, out) {
  const current = latestRequest('snapshot');
  try {
    const sn = await getJSON(api('snapshot', { name: state.char, level }));
    if (current()) {
      renderSnapshot(sn, out);
      out.dataset.level = level;
    }
  } catch (e) {
    if (current()) fill(out.parts.info, h('p', { class: 'err', text: `Couldn’t read level ${level}: ${e.message}.` }));
  }
}

// A past level's gear: "exact" from a character sheet, "likely" from the
// replay of what the recorder saw the character get (wowstats/history.py),
// with how it was got; slots it knows nothing about are listed as unknown.
// A reconstruction is never shown as fact.
const SNAP_SLOTS = [1, 2, 3, 15, 5, 9, 10, 6, 7, 8, 11, 12, 13, 14, 16, 17, 18];
function snapSource(src) {
  const s = src || {};
  if (s.kind === 'quest') return s.quest ? `quest reward from ${s.quest}` : 'quest reward';
  if (s.kind === 'loot') return 'looted' + (s.npc ? ` from ${s.npc}` : '') + (s.zone ? ` in ${s.zone}` : '');
  if (s.kind === 'craft') return 'crafted';
  if (s.kind === 'enchant') return 'enchanted then, so already owned';
  if (s.kind === 'sheet') return 'already had it';
  return 'had it then';
}
function snapGear(sn) {
  const items = (sn.gear.items || []).filter((i) => i.item_id);
  if (!sn.gear_reconstructed) {
    return [h('div', { class: 'worn cert-exact' }, h('b', { text: 'Worn: ' }),
      h('ul', { class: 'chips' }, items.map((i) => h('li', {}, itemChip(i)))))];
  }
  const have = new Set(items.map((i) => i.slot));
  const unknown = SNAP_SLOTS.filter((sl) => !have.has(sl)).map((sl) => SLOT_NAME[sl]);
  // Likely items: the icon and tooltip like any item, the word "likely" and
  // where it came from under the name and in the tooltip, never as fact.
  const chip = (i) => {
    const exact = i.certainty === 'exact';
    const why = exact ? 'worn' : `likely: ${snapSource(i.source)}`;
    return h('li', { class: `cert-${i.certainty || 'likely'}`, 'data-slot': i.slot },
      itemChip({ ...i, extra: [`${i.slot_name || SLOT_NAME[i.slot] || ''}, ${why}`] },
        { sub: `${i.slot_name || SLOT_NAME[i.slot] || ''}, ${exact ? 'worn' : 'likely'}` }));
  };
  return [
    h('p', { class: 'sub partial', text: 'Likely gear: rebuilt from what the character looted.' }),
    h('ul', { class: 'snapgear chips' }, items.map(chip)),
    unknown.length ? h('p', { class: 'sub cert-unknown', text: `Unknown: ${unknown.join(', ')}.` }) : null,
  ].filter(Boolean);
}

function renderSnapshot(sn, out) {
  const { info, holder, tail } = out.parts;
  if (!sn.available) { fill(info, h('p', { class: 'sub', text: sn.why })); holder.replaceChildren(); fill(tail); return; }
  const facts = 'seconds' in sn ? [
    ['Time', sn.seconds ? dur(sn.seconds) + (sn.so_far ? ' so far' : sn.partial_time ? ' (partly recorded)' : '') : sn.to ? 'not recorded' : 'in progress'],
    ['Route plans', sn.route_s ? dur(sn.route_s) : 'no data'],
    ['Quests, kills', sn.counts && Object.keys(sn.counts).length ? `${sn.counts.turnin || 0} quests, ${sn.counts.kill || 0} kills` : 'not recorded'],
    // null: no Recorder record in the level, so no count (wowstats/insights.py).
    ['Deaths', sn.deaths === null ? 'not recorded' : String(Array.isArray(sn.deaths) ? sn.deaths.length : sn.deaths || 0)],
  ] : [['Level', String(sn.level)]];
  if (sn.gear && sn.gear.item_level) facts.push(['Item level', String(sn.gear.item_level)]);
  const kids = [h('dl', { class: 'snapfacts' }, facts.map(([k, v]) => h('div', {}, h('dt', { text: k }), h('dd', { text: v }))))];
  if ((sn.zones || []).length) kids.push(h('p', {}, h('b', { text: 'Zones: ' }), sn.zones.map((z) => `${z.zone} ${dur(z.secs)}`).join(', ')));
  if (sn.gear) {
    kids.push(...snapGear(sn));
    if (sn.bis && sn.bis.upgrades && sn.bis.upgrades.length) {
      kids.push(h('p', {}, h('b', { text: 'Best upgrades then: ' }), sn.bis.upgrades.slice(0, 3).map((u) => `${u.name} (${upText(u)})`).join(', '),
        ' ', creditEl()));
    }
    if (window.wowPastLevel) window.wowPastLevel(holder, state.char, sn.level, sn.picture);
  } else {
    holder.replaceChildren();
    if ((sn.looted_gear || []).length) kids.push(h('p', { class: 'sub partial', text: 'Looted at this level:' }));
    if ((sn.looted_gear || []).length) kids.push(h('ul', { class: 'looted chips' }, sn.looted_gear.map((g) => h('li', {}, itemChip(g)))));
  }
  fill(info, ...kids);
  fill(tail);
}

// ------------------------------------------------------------ ask your assistant and debug (full view)

// "Ask Claude" and "Ask ChatGPT": a new chat with an instruction filled in,
// never data. The user's own assistant runs the analysis through the wow
// connector (the MCP's `analyse` tool); the user reads it and sends it.
const ASK = {
  askclaude: 'https://claude.ai/new?q=',
  // ?prompt= fills the box and waits; ?q= sends at once (checked 2026-11-18).
  askchatgpt: 'https://chatgpt.com/?prompt=',
};

// The Ask links carry the words the server gives (analysis_status.refresh.
// assistant): never retyped here.
function setAsk(text) {
  const box = $('#askbox');
  if (!box || !feat('mcp') || !text) return;
  box.hidden = false;
  const q = encodeURIComponent(text).slice(0, 1900);
  for (const [id, base] of Object.entries(ASK)) {
    const a = document.getElementById(id);
    if (a) a.href = base + q;
  }
}

// The words to paste in your own assistant, with a copy control. Copying
// can fail (no clipboard permission, an old browser): then the words are
// selected, ready for a manual copy, and the button says so.
function copyRow(text, cls) {
  const code = h('code', { text });
  const copy = h('button', { type: 'button', class: 'coachbtn', text: 'Copy' });
  copy.addEventListener('click', () => {
    const pick = () => {
      const r = document.createRange();
      r.selectNodeContents(code);
      const sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(r);
      copy.textContent = 'Selected: press Ctrl+C or ⌘C';
    };
    let job;
    try { job = navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject(new Error('no clipboard')); } catch (e) { job = Promise.reject(e); }
    job.then(() => {
      copy.textContent = 'Copied';
      setTimeout(() => { copy.textContent = 'Copy'; }, 1500);
    }, pick);
  });
  return h('div', { class: `nudgecmd ${cls || ''}`.trim() }, code, copy);
}

// The nudge: the character's play since its last analysis nears the
// server's own refresh, which the host pays for (owner, 2026-11-22: "be
// nice to me"). One card above the Ask links with the prompt to paste in
// your own assistant; dismissed for the browser session. Full view only:
// /api/nudge doesn't exist anywhere else.
function nudgeOff(name) {
  try { return sessionStorage.getItem(`wow-nudge:${name}`) === '1'; } catch (e) { return false; }
}

async function loadNudge(name) {
  const current = latestRequest('nudge');
  const box = $('#nudgebox');
  if (!box || PUBLIC || STATIC) return;
  let n = null;
  if (!nudgeOff(name)) {
    try { n = (await getJSON(api('nudge', { name }))).nudge; } catch (e) { n = null; }
  }
  if (!current()) return;
  box.hidden = !n;
  if (!n) { box.replaceChildren(); return; }
  const payer = n.you_pay ? 'your own credit' : `${n.operator}’s credit`;
  const what = n.never_refreshed ? 'runs the first one' : 'refreshes it';
  const head = n.never_refreshed ? `${dur(n.played_since_s)} of play and no analysis yet.`
    : `Your analysis is ${dur(n.played_since_s)} of play old.`;
  // Due: the timer is checked when new play lands, so that is when it starts.
  const when = n.server_in_s > 0 ? `In about ${dur(n.server_in_s)} of play the server ${what} on ${payer}.`
    : `The server ${what} after your next /reload or logout, on ${payer}.`;
  const ask = `${n.you_pay ? 'Cheaper' : `Be nice to ${n.operator}`}: ask your own assistant to run it${
    n.server_in_s > 0 ? '' : '; the server waits while it does'}.`;
  const close = h('button', { type: 'button', class: 'nudgeclose', 'aria-label': 'Hide until the next visit', text: '×' });
  close.addEventListener('click', () => {
    try { sessionStorage.setItem(`wow-nudge:${name}`, '1'); } catch (e) { /* private mode */ }
    box.hidden = true;
  });
  // The words to paste with their copy control: here, in place of the ones
  // under the status line (one copy control in the block, never two).
  fill(box, close, h('p', { class: 'nudgehead', text: head }), h('p', { text: `${when} ${ask}` }), copyRow(n.ask));
  document.querySelectorAll('#analysis .anaprompt').forEach((el) => el.remove());
  // The card is How you play's: the block shows with it.
  const sec = box.closest('#analysis');
  if (sec) sec.hidden = false;
}

// The session planner (wowstats/plan): the mount goal, how the last plan
// went, and a plan for the next hours. Full view only.
async function loadPlan(name) {
  const current = latestRequest('plan');
  const box = $('#planbox');
  if (!box) return;
  const out = $('#planstatus');
  let s = null;
  try {
    s = await getJSON(api('plan', { char: name }), { current, waiting: (line) => {
      box.hidden = false;
      fill(out, h('p', { class: 'sub', text: line || 'Updating plan status…' }));
    } });
  } catch (e) { s = null; }
  if (!current()) return;
  box.hidden = false;
  state.plan = s;
  goldCard(s, state.data?.char === name ? state.data : null);
  if (!s || !s.available) {
    fill(out, h('p', { class: 'sub', text: s && s.why ? `No plan data yet: ${s.why}.` : 'No plan data yet.' }));
    return;
  }
  const tiers = (s.tiers || []).filter((t) => !t.bought).slice(0, 2).map((t) => h('div', { class: 'tier' },
    // may_be_trained: no read of the game saw it (the Recorder misses a
    // training it didn't see): a hedge, never "not trained".
    h('div', { text: t.quest ? `${t.quest.name} at level ${t.level}. ${t.quest.action} Paid trainer alternative: ${t.trainer_alternative}.` :
      `Riding at ${t.level}${t.may_be_trained ? ', if not trained yet' : ''}: ${t.need} needed, ${t.left} to go` +
      (t.eta ? ` (about ${t.eta} of play at ${s.gold_rate}${t.eta_level ? `, level ${t.eta_level}` : ''}` +
        (t.eta_all_time && s.gold_rate_all_time ? `; ${t.eta_all_time} at the all-time ${s.gold_rate_all_time}` : '') + ')' :
        // The purse fell over the window: no time at that rate, the all-time one stands next to it.
        t.purse_fell ? ` (the purse fell over ${s.gold_rate_window}` + (s.purse_fell_why ? `: ${s.purse_fell_why}` : '') +
          (t.eta_all_time && s.gold_rate_all_time ? `; about ${t.eta_all_time} of play at the all-time ${s.gold_rate_all_time}` : '') +
          (t.eta_income && s.gold_income_rate ? `; about ${t.eta_income} at the ${s.gold_income_rate} that came in, if nothing more is spent` : '') + ')' :
        s.gold_rate ? '' : ` (time ${t.eta_why || 'unknown: no gold rate measured yet'})`) + (t.behind ? '. Behind your level pace.' : '.') }),
    t.pct != null ? h('div', { class: 'bar', role: 'img', 'aria-label': `${t.pct}% saved` },
      h('i', { 'width%': Math.max(0, Math.min(100, t.pct)) })) : null));
  const r = s.review;
  const rev = r ? h('p', { text: `Last plan (${r.hours} h): ` + (r.ratio ? `you needed ${r.ratio}× the planned time` :
    'not far enough in to compare') + (r.end_actual != null ? `; level ${r.end_actual} at its end, ${r.end_planned} planned.` :
    '.') }) : h('p', { class: 'sub', text: 'No plan compared yet: make one, play past its first checkpoint.' });
  const head = h('p', { class: 'planline' }, h('b', { text: 'Plan your next hours' }),
    s.review && s.review.ratio ? `: your last plan took ${s.review.ratio}× its planned time.` : '.');
  fill(out, head, more(h('p', { text: `Gold ${s.gold}` + (s.gold_rate ? `, ${s.gold_rate} net over ${s.gold_rate_window || `${s.gold_rate_n} logouts`}` +
    (s.gold_rate_all_time ? ` (${s.gold_rate_all_time} all-time)` : '') +
    (s.gold_income_rate ? `, ${s.gold_income_rate} before the training the records price.` : '.') :
    (s.gold_rate_why ? `; no gold rate: ${s.gold_rate_why}.` : '.')) }),
    ...tiers, rev, ...dungeonForecastLines(s.dungeon_forecasts)));
}

function dungeonForecastLines(report) {
  if (!report) return [];
  const rows = [h('h4', { text: 'Dungeon forecasts' })];
  if (!report.reviews.length) {
    rows.push(h('p', { class: 'sub', text: 'Make a session plan before your next dungeon to track its time and XP.' }));
    return rows;
  }
  rows.push(h('p', { class: 'sub', text: 'Includes other dungeons that fit your saved plan.' }));
  for (const [basis, title] of [['modeled', 'Modeled'], ['personal_runs', 'Personal runs']]) {
    const g = report.by_basis[basis];
    const error = g.n ? `. Mean absolute error ${dur(g.mean_absolute_error_s)} and ${fmtNum(g.mean_absolute_error_xp)} XP.` : '.';
    rows.push(h('p', { text: `${title}: ${g.n} matched trip${g.n === 1 ? '' : 's'}${error}` }));
    const timed = report.timing?.[basis];
    if (timed && timed.n > g.n) rows.push(h('p', { class: 'sub',
      text: `Including trips with missing XP, ${timed.n} timed. Mean absolute time error ${dur(timed.mean_absolute_error_s)}.` }));
  }
  if (report.xp_order) {
    rows.push(h('h5', { text: 'Did the faster dungeon stay faster?' }));
    let any = false;
    for (const [basis, title] of [['modeled', 'Modeled'], ['personal_runs', 'Personal runs'], ['mixed', 'Mixed sources']]) {
      const order = report.xp_order[basis];
      if (!Object.values(order).some(Boolean)) continue;
      any = true;
      rows.push(h('p', { text: `${title}: ${order.held} held, ${order.reversed} reversed, ${order.tied} tied.` +
        (order.changed_forecast ? ` A later plan revised the forecast for ${plural(order.changed_forecast, 'pair')}.` : '') }));
    }
    rows.push(h('p', { class: 'sub', text: any
      ? 'Pairs compare whole-trip XP per hour for two dungeons you actually ran at the same level.'
      : 'No comparable pair yet. Both dungeons must fit the same goal and have a recorded trip at that level.' }));
  }
  const counts = report.counts;
  rows.push(h('p', { class: 'sub', text: `First picks: ${counts.pending} pending, ${counts.incomplete} incomplete, ` +
    `${counts.ambiguous} ambiguous, ${counts.abandoned} abandoned.` }));
  return rows;
}

// The plan's Markdown (headings, bullets, one nested level, **bold**) as DOM
// nodes built from text: never parsed as HTML.
function planNodes(md) {
  const inline = (s) => s.split(/\*\*(.+?)\*\*/).map((part, i) => (i % 2 ? h('strong', { text: part }) : part));
  const out = [];
  let list = null;
  let last = null;
  for (const line of md.split('\n')) {
    const m = line.match(/^(#{2,3}) (.*)$/);
    if (m) { list = null; out.push(h(m[1] === '##' ? 'h3' : 'h4', { text: m[2] })); continue; }
    const li = line.match(/^( *)- (.*)$/);
    if (li) {
      if (li[1].length && last) {
        let sub = last.querySelector('ul');
        if (!sub) { sub = h('ul'); last.append(sub); }
        sub.append(h('li', {}, ...inline(li[2])));
        continue;
      }
      if (!list) { list = h('ul'); out.push(list); }
      last = h('li', {}, ...inline(li[2]));
      list.append(last);
      continue;
    }
    list = null;
    if (line.trim()) out.push(h('p', {}, ...inline(line)));
  }
  return out;
}

function initPlan() {
  const form = $('#planform');
  if (!form) return;
  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const btn = $('#planbtn');
    const out = $('#planout');
    const current = latestRequest('plan-submit');
    btn.disabled = true;
    fill(out, h('p', { class: 'loading', text: 'Planning. Up to a minute.' }));
    const release = hold();
    try {
      const r = await fetch('/api/plan', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ char: state.char, hours: Number($('#planhours').value), constraints: $('#planwhat').value }),
      });
      const body = await r.json().catch(() => null);
      if (!current()) return;
      if (!r.ok) throw new Error((body && (body.why || body.error)) || `${r.status} ${r.statusText}`);
      fill(out, h('div', { class: 'plantext' }, ...planNodes(body.markdown || '')));
      loadPlan(state.char);
    } catch (e) {
      if (current()) fill(out, h('p', { class: 'err', text: `No plan: ${e.message}.` }));
    } finally {
      if (current()) btn.disabled = false;
      release();
    }
  });
}

function initDebug() {
  const form = $('#debugform');
  if (!form) return;
  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const out = $('#debugout');
    out.textContent = 'Running';
    try {
      const r = await getJSON('/api/logsql?q=' + encodeURIComponent($('#debugq').value));
      out.textContent = r.rows.map((x) => JSON.stringify(x)).join('\n') || 'No rows.';
    } catch (e) {
      out.textContent = e.message;
    }
  });
}

// ------------------------------------------------------------ footer

// Config is read once, including on an empty dashboard. Keep this disclosure
// outside the character footer so switching characters preserves its open state.
function renderSourceVersions(config) {
  const { version, data_versions: data = {} } = config;
  const rows = [];
  function add(label, value) {
    if (value != null && value !== '') rows.push(h('dt', { text: label }), h('dd', { text: value }));
  }
  const v = data || {};
  add(STATIC ? 'Publisher version' : 'Server version', version);
  add('Last accepted source change', v.checked);
  add('Watched Forever client', v.watched_client_build);
  const builds = new Map();
  for (const [name, build] of Object.entries(v.client_build || {})) {
    if (!builds.has(build)) builds.set(build, []);
    builds.get(build).push(name);
  }
  for (const [build, names] of builds) add('Client tables · ' + names.join(', '), build);
  add('Spell hotfix push', v.spell_hotfix_push);
  add('Polestar routes', v.polestar);
  add('Forever quest database', v.forever_db?.version);
  add('Quest database client', v.forever_db?.client_build);
  add('ForeverDB.net item sources', v.foreverdb?.data_version);
  add('ForeverDB.net addon', v.foreverdb?.addon_version);
  add('ForeverDB.net client', v.foreverdb?.build);
  add('Gear model · client build', v.gear_weights?.client_build);
  add('Gear model · specs', v.gear_weights?.specs);
  add('ForeverDB.net set bonuses', v.foreverdb?.weights_data_version);
  add('Set bonuses fetched', v.foreverdb?.weights_fetched);
  add('ForeverDB.net fingerprint', v.foreverdb?.fingerprint);
  add('Oldest KB statement review', v.kb_statement_reviews?.oldest);
  add('Newest KB statement review', v.kb_statement_reviews?.newest);
  add('Dungeon XP observations', v.observations?.dungeon_xp_as_of);
  add('Dungeon XP · EG Link revision', v.observations?.dungeon_eg_link_commit);
  add('Gear drops reviewed', v.observations?.gear_reviewed);
  add('Gear drops · EG Link revision', v.observations?.gear_eg_link_commit);
  add('Profession sources reviewed', v.observations?.profession_reviewed);
  add('Latest profession capture build', v.observations?.profession_latest_capture_build);
  add('Profession sources · EG Link revision', v.observations?.profession_eg_link_commit);
  for (const [name, revision] of Object.entries(v.profession_file_versions || {})) {
    add('Profession evidence · ForeverDB.net ' + name, revision);
  }
  add('News digest week', v.kb_digest_week?.news);
  add('Community digest week', v.kb_digest_week?.community);
  for (const [name, release] of Object.entries(v.checked_addons || {})) add(name + ' · watched release', release);
  for (const [name, revision] of Object.entries(v.wowsims || {})) add('WoWSims ' + name + ' revision', revision);
  const summary = version ? `wow-stats ${version} · Data sources` : 'Version and data sources';
  const disclosure = h('details', { class: 'source-versions' }, h('summary', { text: summary }),
    rows.length ? h('dl', {}, ...rows) : h('p', { text: 'Source information is unavailable.' }),
    v.observations ? h('p', {}, 'EG Link data from ', h('a', { href: 'https://efficient.games', text: 'Efficient Games' }),
      ', licensed under ', h('a', { href: 'https://creativecommons.org/licenses/by/4.0/', text: 'CC BY 4.0' }), '.') : null);
  // Older published HTML has only the footer. Mount both sections on startup.
  fill($('#foot'), h('div', { id: 'foot-status' }), h('div', { id: 'foot-sources' }, disclosure));
}

function characterSourceTimes(d) {
  if (PUBLIC || !d?.coverage) return null;
  const rows = [];
  const names = { recorder: 'Polestar Recorder', polestar: 'Polestar character sheet', gear: 'Gear and bags',
    quests: 'Quest history', prices: 'Auctionator scans', battlenet: 'Battle.net',
    foreverdb: 'ForeverDB_Helper records', foreverdb_armory: 'ForeverDB_Helper character sheet' };
  // The combat log's state is the Fights block's (its Sources and method line).
  const fl = state.fights && state.fights.coverage;
  if (fl && fl.state) rows.push(h('dt', { text: 'Combat log' }), h('dd', { text: [fl.state, fl.as_of].filter(Boolean).join(' · ') }));
  for (const [key, label] of Object.entries(names)) {
    const source = d.coverage[key];
    if (!source?.state) continue;
    rows.push(h('dt', { text: label }), h('dd', { text: [source.state, source.as_of].filter(Boolean).join(' · ') }));
    if (key === 'gear') {
      for (const [part, title] of [['items', 'Equipment'], ['bags', 'Bags'], ['bank', 'Bank']]) {
        if (source.parts?.[part]) rows.push(h('dt', { text: title }), h('dd', { text: source.parts[part] }));
      }
    }
  }
  return rows.length ? h('details', { class: 'source-versions' },
    h('summary', { text: 'Character data sources' }), h('dl', {}, ...rows)) : null;
}

function renderFoot(d, err) {
  const kids = [];
  if (err) kids.push(h('p', { class: 'warn', text: `Couldn’t refresh: ${err}.` }));
  if (d && d.stale) kids.push(h('p', { class: 'warn', text: `Showing the last good answer: ${d.error}.` }));
  if (d && d.sources && d.sources.archive === 'unreachable') {
    kids.push(h('p', { class: 'warn', text: `History older than ${d.sources.archive_after_days} days is missing: the archive VictoriaLogs didn’t answer.` }));
  }
  if (d?.generated_at) kids.push(h('p', { text: STATIC ? `Character view as of ${day(d.generated_at)} ${timeFmt.format(new Date(d.generated_at))}.`
    : `Dashboard updated ${when(d.generated_at)}.` }));
  const sources = characterSourceTimes(d);
  if (sources) kids.push(sources);
  fill($('#foot-status'), ...kids);
}

// ------------------------------------------------------------ new data

// The live view used to redraw every section each minute: it closed what
// the reader had opened, dropped a comparison and typed text, and moved the
// page under them (owner, 2026-11-19: "it just messes up with what i'm
// doing"). Now it only asks, every few minutes while the tab is in view,
// whether the character's answer changed, and says so in a pill; the page
// changes when the reader clicks it, and keeps their place.
const NEWS_EVERY_MS = 3 * 60 * 1000;
const news = { shown: null, at: 0, timer: null, pill: null };

// The answer without its clock: generated_at moves on every build.
function newsSig(d) {
  if (!d) return null;
  const { generated_at: _g, stale: _s, error: _e, refreshing: _r, built_at: _b, ...rest } = d;
  return JSON.stringify(rest);
}

function newsWatch() {
  news.at = Date.now();
  newsSchedule();
  document.addEventListener('visibilitychange', newsSchedule);
}

// One timer, only while the tab is visible: a hidden tab asks nothing, and
// one that comes back late asks once, right away.
function newsSchedule() {
  if (STATIC) return;  // Switching characters also calls newsHide; a bundle has no live feed.
  clearTimeout(news.timer);
  news.timer = null;
  if (document.visibilityState !== 'visible' || (news.pill && !news.pill.hidden)) return;
  news.timer = setTimeout(newsCheck, Math.max(0, NEWS_EVERY_MS - (Date.now() - news.at)));
}

async function newsCheck() {
  const current = latestRequest('freshness');
  news.timer = null;
  if (document.visibilityState !== 'visible') return;
  news.at = Date.now();
  const name = state.char;
  const release = hold();
  try {
    // Its own fetch, not getJSON: a lapsed login must not reload the page.
    const url = api('char', { name });
    const r = await fetch(url, { headers: { Accept: 'application/json' }, credentials: 'same-origin' });
    const d = r.ok || r.status === 503 ? await r.json() : null;
    if (r.status === 503 && d && d.rebuilding) rebuilding(d, r, url);  // new data: the page waits for its rebuild
    // 202: the fresh answer is being worked out; checked again after Retry-After.
    else if (working(r, d)) news.at = Date.now() - NEWS_EVERY_MS + 1000 * (Number(r.headers.get('Retry-After')) || 5);
    else if (r.ok && d && current() && news.shown && newsSig(d) !== news.shown) newsShow();
  } catch (e) { /* offline or logged out: the next check asks again */ }
  release();
  newsSchedule();
}

function newsShow() {
  if (!news.pill) {
    const b = h('button', { type: 'button', class: 'newsbtn' }, 'New data', h('span', { class: 'newsdot', 'aria-hidden': 'true', text: '·' }), h('b', { text: 'Show' }));
    b.addEventListener('click', newsApply);
    news.pill = h('div', { class: 'newspill', role: 'status', hidden: true }, b);
    document.body.append(news.pill);
  }
  news.pill.hidden = false;
}

function newsHide() {
  if (news.pill) news.pill.hidden = true;
  newsSchedule();
}

// What the reader set, to put back once the new answer is drawn: the
// scroll, the open folds, the fields, the focus. A fold is known by its
// section and its summary without numbers ("3 more upgrades" may be "4").
function foldKey(el) {
  const sec = el.closest('[id]');
  const sum = el.querySelector(':scope > summary');
  return `${sec ? sec.id : ''}|${sum ? sum.textContent.replace(/\d+/g, '#').trim() : ''}`;
}
function fieldKey(el) {
  if (el.id) return '#' + el.id;
  const sec = el.closest('[id]');
  return `${sec ? sec.id : ''}|${el.tagName}.${el.className}|${el.getAttribute('aria-label') || ''}`;
}
function keepView() {
  const open = {};
  for (const d of document.querySelectorAll('details')) {
    const k = foldKey(d);
    (open[k] = open[k] || []).push(d.open);
  }
  const fields = new Map();
  for (const f of document.querySelectorAll('input:not([type=hidden]), select, textarea')) {
    const k = fieldKey(f);
    if (!fields.has(k)) fields.set(k, f.type === 'checkbox' ? f.checked : f.value);
  }
  const act = document.activeElement;
  const focus = act && act !== document.body && act.matches('input, select, textarea') ? fieldKey(act) : null;
  return { x: window.scrollX, y: window.scrollY, open, fields, focus };
}
function restoreView(v) {
  const seen = {};
  for (const d of document.querySelectorAll('details')) {
    const k = foldKey(d);
    const i = (seen[k] = (seen[k] || 0) + 1) - 1;
    if (v.open[k] && i < v.open[k].length && d.open !== v.open[k][i]) d.open = v.open[k][i];
  }
  for (const f of document.querySelectorAll('input:not([type=hidden]), select, textarea')) {
    const k = fieldKey(f);
    if (!v.fields.has(k)) continue;
    const was = v.fields.get(k);
    if (f.type === 'checkbox' ? f.checked === was : f.value === was) continue;
    // A select only takes a value it still offers; the redraw already
    // honours the saved ones ("Scored for" lives in localStorage).
    if (f.tagName === 'SELECT' && ![...f.options].some((o) => o.value === was)) continue;
    if (f.type === 'checkbox') f.checked = was; else f.value = was;
    if (f.tagName !== 'SELECT') f.dispatchEvent(new Event('input', { bubbles: true }));  // a search filters again
  }
  if (v.focus) {
    const f = [...document.querySelectorAll('input, select, textarea')].find((x) => fieldKey(x) === v.focus);
    if (f) f.focus({ preventScroll: true });
  }
  window.scrollTo(v.x, v.y);
}

async function newsApply() {
  const current = latestRequest('refresh');
  const v = keepView();
  if (news.pill) news.pill.hidden = true;
  await loadChar(state.char, true);
  await state.drawn;
  if (current()) restoreView(v);
  news.at = Date.now();
  newsSchedule();
}

// ------------------------------------------------------------ flow

// A category draws from the character answer already on hand. Other answers
// (including the full auction scan) are requested only by the panels that use them.
function drawCategory(quiet) {
  const d = state.data;
  if (!d) return;
  const jobs = state.categoryJobs;
  const name = state.char;
  const work = [];
  function once(key, fn) {
    if (!jobs.has(key)) {
      // Defer until synchronous renderers can install their panel first.
      jobs.set(key, Promise.resolve().then(() => state.data === d && fn()));
    }
    work.push(jobs.get(key));
  }
  function draw(key, fn) { once(key, () => fn(d)); }
  if (state.tab === 'home') {
    if (PUBLIC) once('public-home', () => renderHero(d, $('#ovtop')));
    else once('overview', () => loadOverview(quiet));
  } else if (state.tab === 'session') {
    once('overview', () => loadOverview(quiet));
    once('session', () => loadSession(name, jobs.get('overview')));
    once('analysis', () => loadAnalysis(name));
    if (feat('plan')) once('plan', () => loadPlan(name));
    if (!STATIC) {
      once('nudge', () => loadNudge(name));
      once('news', loadSessionNews);
    }
  } else if (state.tab === 'timeline') once('timeline', () => loadTimeline());
  else if (state.tab === 'journal') once('journal', () => loadJournal(quiet));
  else switch (state.category) {
    case 'equipment':
      draw('gear-doll', renderGear);
      if (!PUBLIC) once('advice', () => loadAdvice(name));
      break;
    case 'upgrades':
      draw('tracked', renderTrackedUpgrades);
      once('advice', () => loadAdvice(name));
      break;
    case 'talents':
      draw('talent-frame', renderTalents);
      draw('class-guide', renderClassGuide);
      draw('meta-card', renderMeta);
      once('talent-history', () => loadTalentHistory(name));
      if (!PUBLIC && !STATIC) once('meta', () => loadMeta(name));
      break;
    case 'professions':
      draw('professions', renderProfessions);
      break;
    case 'economy':
      draw('purse', d => goldCard(state.plan, d));
      if (feat('market')) once('market', () => loadMarket());
      if (feat('prices')) once('prices', () => loadPrices());
      if (feat('plan')) once('plan', () => loadPlan(name));
      break;
    case 'progress':
      draw('levels', renderLevels);
      if (!PUBLIC) once('overview', () => loadOverview(true));
      break;
    case 'combat':
      draw('deaths', renderDeaths);
      if (!STATIC) once('fights', () => loadFights(name));
      break;
    case 'dungeons':
      draw('dungeon-record', renderDungeons);
      if (!PUBLIC) once('dungeon-advice', () => loadDungeons(name));
      break;
    case 'route':
      if (!state.overview) once('overview', () => loadOverview(true));
      draw('guide', renderGuide);
      draw('zones', renderZones);
      draw('flights', renderFlights);
      break;
    case 'loot':
      if (feat('loot')) once('loot', () => loadLoot(name));
      if (feat('people')) {
        draw('people', renderPeople);
        once('people-record', () => loadPeople(name));
      } else $('#people').hidden = true;
      break;
  }
  state.drawn = Promise.allSettled(work);
}

async function loadMarket() {
  const current = latestRequest('market');
  try {
    const m = await getJSON(api('market'), { panel: $('#market'), what: 'the ruleset status and the WoW Token' });
    if (current()) renderMarket(m, null);
  } catch (e) {
    if (current()) renderMarket(null, e.message);
  }
}

function selectChar(name) {
  requests.clear();
  news.shown = null;  // Compare the new character only after its own answer is on screen.
  Object.assign(state, { char: name, data: null, advice: null, dungeons: null, thist: null,
    journal: null, overview: null, session: null, plan: undefined, fights: null, timeline: null, snapLevel: null, categoryJobs: new Map() });
  analysisMemo = { name: null, at: 0, p: null };
  // While the new character loads (or if it fails), its tabs cannot show
  // the previous character's content or leave their controls clickable.
  for (const el of document.querySelectorAll('#gear, #talents, #classguide, #meta, #analysis, #nudgebox, #askbox, #planbox, #loot')) {
    el.hidden = true;
  }
  for (const el of document.querySelectorAll('#main .body, #leveling .body, #analysis .body, #journal-list, #planout, #foot-status, #advice, #prices, #market, #professions, #tracked-upgrades, #progress-evidence, #combat-evidence, #economy-evidence, #favor-plan, #sessionmoves, #route-current')) el.replaceChildren();
  if ($('#ovnews')) $('#ovnews').replaceChildren();
  for (const el of document.querySelectorAll('#hero, #ovtop, #timeline, #journal-lede')) {
    fill(el, h('span', { class: 'loading', text: `Reading the logs for ${name.split('-')[0]}` }));
  }
  if ($('#planbtn')) $('#planbtn').disabled = false;
}

async function loadChar(name, quiet) {
  const current = latestRequest('char');
  try {
    const d = await getJSON(api('char', { name }), quiet ? {} : { panel: shownPanel(), top: true, what: `the page for ${name.split('-')[0]}` });
    if (!current()) return;
    state.data = d;
    state.categoryJobs = new Map();
    renderHero(d);
    const c = state.chars.find(x => x.char === name);
    $('#demo').hidden = !(c && c.demo);
    document.title = `${d.header.name} ${d.header.level ?? ''}`.trim() + (d.header.title ? ' · ' + d.header.title : '');
    renderFoot(d, null);
    news.shown = newsSig(d);
    drawCategory(quiet);
  } catch (e) {
    if (!current()) return;
    if (!quiet || !state.data) {
      const host = state.tab === 'home' ? $('#ovtop') : $('#hero');
      fill(host, h('p', { class: 'err', text: `Couldn’t load ${name}: ${e.message}.` }));
    }
    renderFoot(state.data, e.message);
  }
}

// No character yet (a first visit, before the first data arrives): one
// panel with the next install step, wherever the page would have opened,
// instead of a page that keeps "Reading the logs". With several people,
// the step comes from the person's own progress (/api/me).
async function renderNoChars() {
  let me = null;
  if (!STATIC && !PUBLIC) {
    try { me = await getJSON('/api/me'); } catch (e) { me = null; }
  }
  // /start shows the step the person is at (account.js): no step number or anchor here.
  const step = (what) => h('p', {}, h('a', { class: 'coachbtn', href: '/start', text: what }));
  let next;
  if (STATIC || PUBLIC) {
    next = [h('p', { text: 'Nothing here yet. The page fills in after the first session played with the addons on.' })];
  } else if (me && !me.slug) {
    next = [h('p', { text: me.owner ? 'Your page has no address: set WOW_OWNER_SLUG and restart wow-stats.'
      : "Your page's address needs a fix from the person who runs this site. Nothing to do on your side: this page carries on once it's fixed." })];
  } else if (me && !me.shipper_set_at) {
    next = [h('p', { text: 'Next: install the shipper on the computer you play on.' }), step('Open the start page: run the install command')];
  } else if (me) {
    next = [h('p', { text: 'The shipper is installed. Play a few minutes with Polestar and Polestar Recorder on, then /reload: your character shows up here within 5 minutes.' }),
      step('Open the start page: play 5 minutes')];
  } else {
    next = [h('p', { text: 'Install the shipper on the computer you play on and point it at this server (the start page, /start, walks you through it). Then play a few minutes with Polestar and Polestar Recorder on and /reload.' })];
  }
  const panel = h('div', { class: 'who nochars' }, h('h1', { text: 'No character yet' }), ...next);
  $('.tabs').hidden = true;
  const home = $('#home');
  if (home) {
    // The full view opens on the Overview: the panel goes there.
    home.hidden = false;
    fill($('#ovtop'), h('section', { class: 'plate banner' }, panel));
    $('#main').hidden = true;
  } else {
    $('#main').hidden = false;
    fill($('#hero'), panel);
  }
  for (const id of ['#leveling', '#session', '#timeline', '#journal']) {
    const el = $(id);
    if (el) el.hidden = true;
  }
}

async function start() {
  // The tabs are in the page before anything loads: a click on one while
  // the config is on its way was lost, and the page stayed on its first tab
  // (the 0.7.0 release gate, on a loaded runner). setTab keeps the choice in
  // the address, which the first draw below reads.
  for (const list of document.querySelectorAll('[role="tablist"]')) bindTabList(list);
  window.addEventListener('popstate', () => {
    const u = new URL(location.href);
    const name = u.searchParams.get('char') || state.chars[0]?.char;
    const change = name !== state.char && state.chars.some(c => c.char === name);
    if (change) {
      selectChar(name);
      $('#char').value = name;
      newsHide();
    }
    const link = SEALED ? '#' + (u.searchParams.get('section') || '') : u.hash;
    const dest = link && destination(link);
    setTab(dest ? dest[0] : u.searchParams.get('tab') || HOME, {
      category: dest ? dest[1] : u.searchParams.get('category'), replace: true, section: dest ? link : '',
    });
    if (change) loadChar(name).then(() => { if (dest) goTo(link); });
    else if (dest) goTo(link);
  });
  // The bar's home link (wowstats/bar.py): the first tab, without leaving
  // the page. On /zogzog/ following ./ would drop the key in the fragment.
  $('.bar-home').addEventListener('click', (ev) => {
    ev.preventDefault();
    setTab(HOME);
    window.scrollTo({ top: 0 });
  });
  if (SEALED) {
    // No key, or not this bundle's: the same empty page either way.
    try { state.config = await getJSON(api('config')); } catch (e) { locked(); return; }
  } else {
    try {
      state.config = await getJSON(api('config'));
    } catch (e) {
      state.config = { view: 'public' };
    }
  }
  if (STATIC && $('#cat-combat')) $('#cat-combat').textContent = 'Deaths';
  if ($('#cat-loot') && !feat('people')) $('#cat-loot').textContent = 'Loot';
  renderSourceVersions(state.config);
  if (!PUBLIC && feat('plan')) initPlan();
  initDebug();
  await openChars();
  // No resize handler: every chart redraws itself on its host's resize (chartHost's ResizeObserver).
}

// The roster, then the character the address names: at the start, and again
// once a rebuild the page waited for is in (rebuildCheck).
let charsOpened = false;
async function openChars() {
  let chars;
  try {
    chars = (await getJSON(api('chars'))).chars;
  } catch (e) {
    fill($('#ovtop'), h('p', { class: 'err', text: `Couldn’t reach the logs: ${e.message}.` }));
    return;
  }
  const sel = $('#char');
  if (!chars.length) {
    fill(sel, h('option', { text: 'No characters yet' }));
    await renderNoChars();
    return;
  }
  state.chars = chars;
  fill(sel, ...chars.map((c) => h('option', { value: c.char, text: (c.level ? `${c.char.replace(/-.*$/, '')}, level ${c.level}` : c.char.replace(/-.*$/, '')) + (c.demo ? ' (demo)' : '') })));
  const params = new URLSearchParams(location.search);
  const wanted = params.get('char');
  state.char = chars.some((c) => c.char === wanted) ? wanted : chars[0].char;
  sel.value = state.char;
  if (charsOpened) {
    selectChar(state.char);
    await loadChar(state.char);
    return;
  }
  charsOpened = true;
  sel.addEventListener('change', () => {
    selectChar(sel.value);
    const u = new URL(location.href);
    u.searchParams.set('char', state.char);
    history.replaceState(null, '', u);
    window.scrollTo({ top: 0 });
    newsHide();
    loadChar(state.char);
  });
  if (PUBLIC) $('#tab-timeline').textContent = 'Level by level';
  const link = SEALED ? '#' + (params.get('section') || '') : location.hash;
  const dest = link && destination(link);
  setTab(dest ? dest[0] : params.get('tab') || HOME, {
    category: dest ? dest[1] : params.get('category'), first: true, section: dest ? link : '',
  });
  await loadChar(state.char);
  if (dest) goTo(link);
  if (!STATIC) newsWatch();
}

// The first draw holds the page busy from its first line (index.html's
// data-busy) to the end of start(), whichever way it ends.
start().finally(hold());
})();
