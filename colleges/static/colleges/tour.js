// The demos' optional guided tour (decision 88), after the one in the sibling project nacp (web/src/components/Tour.tsx).
//
// Loaded only for the two demo logins (portal/base.html and staff/base.html, data-side="student" or "staff"). On the
// first page after each demo login (data-offer="1", set by the server, decision 90) a welcome card offers the tour or
// "Skip", so the visitor can look around on their own. The
// tour walks through the pages with a highlight and a card per step (Back / Next, the arrow keys, Esc to skip); where a
// step needs a click (choosing a sample student, submitting, opening a college), a visible cursor makes it, so the
// visitor only presses Next. It changes nothing but the visitor's own copy of the demo (sources/demo_admin.py), as a
// visitor would. Its place survives page loads (sessionStorage). "Guided tour" in the yellow demo banner starts it
// again.
(() => {
  const script = document.currentScript;
  const SIDE = script && script.dataset.side;
  if (!SIDE) return;
  const SEEN = `ugs-tour-${SIDE}`, STATE = 'ugs-tour-state', OFFER = script.dataset.offer === '1';
  const reduced = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
  const sleep = ms => new Promise(r => setTimeout(r, reduced() ? Math.min(ms, 60) : ms));
  const $ = s => { try { return document.querySelector(s); } catch (e) { return null; } };
  const store = {
    get(k, area = sessionStorage) { try { return JSON.parse(area.getItem(k)); } catch (e) { return null; } },
    set(k, v, area = sessionStorage) { try { area.setItem(k, JSON.stringify(v)); } catch (e) {} },
    drop(k, area = sessionStorage) { try { area.removeItem(k); } catch (e) {} },
  };
  const seen = () => store.get(SEEN, localStorage) !== null;
  const markSeen = how => store.set(SEEN, how, localStorage);

  // ------------------------------------------------------------------------------------------------ the steps
  // page: the path the step is shown on (the tour goes there first); target: what is highlighted (none: a centred
  // card); acts: what the cursor does before the step is shown, going forward only (a click that loads another page
  // ends the act: the step is shown when that page has loaded); enter: puts the page in the step's state, also going
  // back (opens a window the step explains); leave: undoes it when the step is left.
  const click = (at, run, navigates = false) => ({ at, run: run || (() => $(at)?.click()), navigates });
  const closeDialogs = () => document.querySelectorAll('dialog[open]').forEach(d => d.close());

  const STUDENT = [
    { page: '/portal/', target: '.card.demo-try', title: 'A sample student',
      body: 'Welcome to the student\'s side. Each visitor starts as a fictional student with a blank-ish form. The '
          + 'quickest way in is to fill it as one of five sample students, all strong applicants like UGS\'s own.' },
    { page: '/portal/', target: 'dialog.picker .picker-list', title: 'Five fictional students',
      body: 'Each has a full application (grades, tests, majors, activities, a self-description and 12 to 20 colleges) '
          + 'and results saved in advance. The demo never asks the AI. Let\'s take Mariia, from an IB school, with an '
          + 'SAT of 1480 and a magazine about teenagers in the war.',
      acts: () => [click('[data-open-picker]')],
      enter: () => { const d = $('#demo-picker'); if (d && !d.open) d.showModal(); },
      leave: closeDialogs },
    { page: '/portal/', target: '[data-tour="picked"]', title: 'The form, filled in',
      body: 'Mariia\'s answers are now in the form, section by section. Every answer has an Edit button, and the '
          + 'grades can be typed in or read from an uploaded transcript (turned off in the demo).',
      acts: () => [click('dialog.picker button[value="mariia"]', null, true)] },
    { page: '/portal/', target: '#submit-button', title: 'Submit',
      body: 'When the form is complete, the student submits it. On the real site the AI then reviews the application '
          + 'in the background, in about a minute. The demo shows Mariia\'s saved results at once.' },
    { page: '/portal/colleges/', target: '.card.glance', title: 'Your application at a glance',
      body: 'The student reads this first. It sums up the application and gives the advice that applies to every '
          + 'college, such as where to send the SAT.',
      acts: () => [click('#submit-button', () => { const b = $('#submit-button'); b.form.requestSubmit(b); }, true)] },
    { page: '/portal/colleges/', target: '.mylist tbody tr:first-child', title: 'The student\'s own list',
      body: 'Each college on the list has a fit out of 10 and a short comment on it. A fit is how well the college '
          + 'suits the student (majors, character, SAT), never a chance of admission. The last column counts the UGS '
          + 'students who locked in a list with it.' },
    { page: '/portal/colleges/', target: '#college-dialog .body', title: 'A college\'s window',
      body: 'A click on a name opens the college with its fit, the whole comment, how many UGS students are applying, '
          + 'and a button to move it on or off the list.',
      acts: () => [click('.mylist tbody tr:first-child [data-open]')],
      enter: () => { if (!$('#college-dialog')?.open) $('.mylist tbody tr:first-child [data-open]')?.click(); },
      leave: closeDialogs },
    { page: '/portal/colleges/', target: 'aside .consider', title: 'Consider these',
      body: 'The 20 best fits among the colleges not on the list, best first. A college where no UGS student was '
          + 'admitted in recent years is never in the first 10.' },
    { page: '/portal/colleges/', target: 'aside .consider li:first-child', title: 'Moving colleges',
      body: '"+ Add" puts a college at the end of the list, or the student drags it there. "Remove" sends one back. '
          + 'Within the list, dragging changes the order (most wanted first). Try it after the tour.' },
    { page: '/portal/colleges/', target: '.lockbar', title: 'Lock in your choices',
      body: 'When the list is final, the student locks it in. UGS college counseling is told, and the colleges count '
          + 'in "UGS students applying". The list can be unlocked to change it.' },
    { page: '/portal/colleges/', target: '.tabs', title: 'My application',
      body: 'The application stays editable, with up to three updates a day, each one reviewed again. In the demo, '
          + '"Choose a sample student" on that tab switches to another of the five.' },
    { page: null, target: null, title: 'Over to you',
      body: 'That is the student\'s side. Now look around on your own. Try another sample student, open colleges, '
          + 'move them and lock the list in. "Start over" in the yellow banner brings back the original, and '
          + '"Guided tour" shows this again.' },
  ];

  const STAFF = [
    { page: '/', target: '#grid thead', title: 'Colleges',
      body: 'Welcome to the counselors\' side. This table has every college on UGS\'s list (15 in the demo) with the '
          + 'facts the matching checks (SAT policy and range, Duolingo minimum, majors offered), what each college '
          + 'looks for, UGS\'s past results and how many students are applying.' },
    { page: '/', target: '#grid tbody tr:first-child td.editable[data-edit*="/vibe/"]', title: 'A college\'s vibe',
      body: 'What the college looks for in a student, written once by the AI and editable here. The matching compares '
          + 'it with what each student writes about themselves.' },
    { page: '/', target: '#edit-dialog .body', title: 'Editing a cell',
      body: 'A click on any cell opens it for editing, with a history of who changed what and when. '
          + 'Imports never overwrite a value edited by hand.',
      acts: () => [click('#grid tbody tr:first-child td.editable[data-edit*="/vibe/"]')],
      enter: async () => {
        if (!$('#edit-dialog')?.open) $('#grid tbody tr:first-child td.editable[data-edit*="/vibe/"]')?.click();
        await waitFor('#edit-dialog[open] .body form', 4000);
      },
      leave: closeDialogs },
    { page: '/', target: '#grid thead th[data-key]', title: 'Columns',
      body: 'A click on a column\'s name renames, describes or hides it. Dragging the header (⠿) moves it. '
          + 'The order is shared by everyone on the team.' },
    { page: '/students/', target: '#sgrid thead', title: 'Students',
      body: 'Every application, with its status (signed up, submitted, locked in), filters by role and by how far '
          + 'each student has got, and each student\'s college list. A click on an answer corrects it.' },
    { page: '/students/', target: '#sgrid thead th[data-key="academic"]', title: 'Academic strength',
      body: 'Worked out in code from the transcript, the curriculum, the tests and the olympiads. It is for '
          + 'counselors only. The student never sees it and the matching does not use it.' },
    { page: '/match/', target: 'form.toolbar', title: 'Match',
      body: 'Pick a student here to see exactly what they see, plus how each fit was made.' },
    { page: '/match/', target: '[data-tour="overview"]', title: 'What the student reads first',
      body: 'The overview the student sees above their colleges, and under it the academic strength with its reason.' },
    { page: '/match/', target: '[data-tour="list"] tbody tr:first-child', title: 'How a fit was made',
      body: 'The student sees the coloured fit and the comment. The grey lines are for counselors. They show the '
          + 'fit\'s parts (majors out of 3, vibe out of 4, SAT out of 3), the majors\' rankings, the SAT advice and '
          + 'UGS\'s admits at the college.' },
    { page: '/match/', target: '[data-tour="consider"] tbody tr:first-child', title: 'Consider these',
      body: 'The suggestions exactly as the student sees them, with the same details for counselors.' },
    { page: null, target: null, title: 'Over to you',
      body: 'That is the counselors\' side. Now look around on your own. Edit a cell, move a column, open a student '
          + 'or compare students on the Match tab. Nothing reaches the real site. "Start over" in the yellow banner '
          + 'brings back the original, and "Guided tour" shows this again.' },
  ];
  const STEPS = SIDE === 'staff' ? STAFF : STUDENT;
  const WELCOME = SIDE === 'staff'
    ? { title: 'The counselors\' side', route: ['Colleges', 'Students', 'Match'],
        text: 'A short tour of what UGS college counselors see. It covers the colleges table, every application and '
            + 'how each student was matched. The students are fictional and the notes made up.' }
    : { title: 'The student\'s side', route: ['A sample student', 'Submit', 'My colleges', 'Lock in'],
        text: 'A short tour of what a student sees. You fill in the application as a sample student, submit it and '
            + 'get colleges back, each with a fit out of 10. Everything is fictional.' };

  // ------------------------------------------------------------------------------------------------ the layer
  const css = `
  .tour-root { position:fixed; inset:0; z-index:2147483000; pointer-events:none; font:15px/1.5 -apple-system, "Segoe UI", Roboto, sans-serif; color:#1d2433; }
  .tour-root * { box-sizing:border-box; }
  .tour-root [hidden] { display:none !important; }
  .tour-blocker { position:fixed; inset:0; pointer-events:auto; }
  .tour-dim { position:fixed; inset:0; background:rgba(15,23,42,.45); }
  .tour-spot { position:fixed; border-radius:10px; box-shadow:0 0 0 9999px rgba(15,23,42,.45), 0 0 0 3px #e8a33d; transition:all .25s ease; }
  .tour-card { position:fixed; width:min(340px, calc(100vw - 24px)); background:#fff; border-radius:12px; padding:16px 18px 14px;
               box-shadow:0 20px 50px rgba(0,0,0,.28); border-top:4px solid #e8a33d; pointer-events:auto; transition:opacity .15s; }
  .tour-card.hidden { opacity:0; pointer-events:none; }
  .tour-head { display:flex; justify-content:space-between; align-items:center; font-size:12px; color:#667085; }
  .tour-x { border:none; background:none; font-size:20px; line-height:1; color:#667085; cursor:pointer; padding:0 2px; }
  .tour-bar { height:3px; background:#f1f3f6; border-radius:2px; margin:6px 0 10px; overflow:hidden; }
  .tour-bar i { display:block; height:100%; background:#e8a33d; transition:width .25s; }
  .tour-card h3 { margin:0 0 6px; font-size:17px; }
  .tour-card p { margin:0; font-size:14px; line-height:1.55; }
  .tour-actions { display:flex; justify-content:space-between; align-items:center; margin-top:14px; gap:8px; }
  .tour-actions .nav { display:flex; gap:8px; margin-left:auto; }
  .tour-btn { font:inherit; font-size:14px; border-radius:7px; padding:7px 14px; cursor:pointer; border:1px solid #cfd3dc; background:#fff; color:#1d2433; }
  .tour-btn.primary { background:#1f5fbf; border-color:#1f5fbf; color:#fff; font-weight:600; }
  .tour-btn:disabled { opacity:.5; cursor:default; }
  .tour-link { border:none; background:none; color:#667085; font:inherit; font-size:13px; cursor:pointer; padding:0; text-decoration:underline; }
  .tour-skip-float { position:fixed; right:16px; bottom:16px; pointer-events:auto; }
  .tour-welcome { position:fixed; left:50%; top:50%; transform:translate(-50%, -50%); width:min(500px, calc(100vw - 24px)); background:#fff;
                  border-radius:14px; padding:22px 24px 18px; box-shadow:0 24px 60px rgba(0,0,0,.3); border-top:4px solid #e8a33d; pointer-events:auto; }
  .tour-welcome h2 { margin:2px 0 8px; font-size:20px; }
  .tour-welcome p { margin:0 0 10px; font-size:14px; line-height:1.55; }
  .tour-kicker { font-size:12px; font-weight:600; text-transform:uppercase; letter-spacing:.07em; color:#b06d0b; margin:0 !important; }
  .tour-route { display:flex; flex-wrap:wrap; gap:6px; list-style:none; padding:0; margin:4px 0 14px; }
  .tour-route li { display:inline-flex; align-items:center; gap:6px; background:#fff6e8; color:#7a3e00; border-radius:999px; padding:3px 10px 3px 4px; font-size:13px; }
  .tour-route b { display:inline-flex; width:20px; height:20px; border-radius:50%; background:#e8a33d; color:#fff; font-size:12px; align-items:center; justify-content:center; }
  .tour-welcome .tour-actions { margin-top:16px; }
  .tour-cursor { position:fixed; left:0; top:0; width:22px; height:26px; transition-property:transform; transition-timing-function:ease-in-out; }
  .tour-cursor svg path { fill:#1d2433; stroke:#fff; stroke-width:1.5; }
  .tour-cursor .ripple { position:absolute; left:-9px; top:-9px; width:22px; height:22px; border-radius:50%; border:2px solid #e8a33d; opacity:0; }
  .tour-cursor.pressed .ripple { animation:tour-ripple .45s ease-out; }
  @keyframes tour-ripple { from { opacity:.9; transform:scale(.3); } to { opacity:0; transform:scale(1.6); } }
  @media (prefers-reduced-motion: reduce) { .tour-spot, .tour-bar i, .tour-cursor { transition:none !important; } }`;
  const style = document.createElement('style');
  style.textContent = css;
  document.head.appendChild(style);

  let root = null, spotEl = null, cardEl = null, cursorEl = null, index = 0, acting = false, token = 0, spotSel = null;
  let keyHandler = null;

  function host() {
    // inside an open modal window (the picker, a college, the cell editor), or the window would block the tour
    const modal = [...document.querySelectorAll('dialog[open]')].find(d => { try { return d.matches(':modal'); } catch (e) { return false; } });
    return modal || document.body;
  }

  function mount(html) {
    unmount();
    root = document.createElement('div');
    root.className = 'tour-root';
    root.setAttribute('aria-live', 'polite');
    root.innerHTML = html;
    host().appendChild(root);
    keyHandler = e => {
      if (!root) return;
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); end('skipped'); }
      else if (root.querySelector('.tour-card') && (e.key === 'ArrowRight' || e.key === 'ArrowLeft')) {
        e.preventDefault(); e.stopPropagation(); e.key === 'ArrowRight' ? next() : back();
      }
    };
    window.addEventListener('keydown', keyHandler, true);
  }

  function unmount() {
    if (keyHandler) window.removeEventListener('keydown', keyHandler, true);
    keyHandler = null;
    root?.remove();
    root = spotEl = cardEl = cursorEl = null;
  }

  // ------------------------------------------------------------------------------------------------ welcome
  function welcome() {
    mount(`<div class="tour-blocker tour-dim"></div>
      <div class="tour-welcome" role="dialog" aria-modal="true" aria-labelledby="tour-w-title">
        <p class="tour-kicker">Guided tour · about 2 minutes · optional</p>
        <h2 id="tour-w-title">${WELCOME.title}</h2>
        <p>${WELCOME.text}</p>
        <ol class="tour-route">${WELCOME.route.map((r, i) => `<li><b>${i + 1}</b>${r}</li>`).join('')}</ol>
        <p class="small" style="color:#667085">The tour clicks for you, so you only press Next. Esc stops it at any time.</p>
        <div class="tour-actions"><button type="button" class="tour-btn" data-skip>Skip, I'll look around</button>
          <div class="nav"><button type="button" class="tour-btn primary" data-start>Start the tour →</button></div></div>
      </div>`);
    root.querySelector('[data-skip]').addEventListener('click', () => end('skipped'));
    root.querySelector('[data-start]').addEventListener('click', start);
    root.querySelector('[data-start]').focus();
  }

  // ------------------------------------------------------------------------------------------------ running
  function waitFor(selector, timeout = 3000) {
    const until = Date.now() + timeout;
    return new Promise(resolve => {
      (function poll() {
        const el = $(selector);
        if (el && el.getClientRects().length && el.getBoundingClientRect().width > 0) return resolve(el);
        if (Date.now() > until) return resolve(null);
        setTimeout(poll, 50);
      })();
    });
  }

  function onPage(step) {
    return !step.page || location.pathname === step.page;
  }

  function running() {
    mount(`<div class="tour-blocker"></div><div class="tour-dim"></div><div class="tour-spot" hidden></div>
      <div class="tour-cursor" hidden aria-hidden="true"><svg width="22" height="26" viewBox="0 0 22 26"><path d="M2 2 L2 21 L7.2 16.4 L10.8 24 L14.2 22.4 L10.6 15 L18 15 Z"/></svg><span class="ripple"></span></div>
      <div class="tour-card hidden" role="dialog" aria-modal="true" aria-labelledby="tour-title" aria-describedby="tour-body">
        <div class="tour-head"><span data-progress></span><button type="button" class="tour-x" aria-label="Skip the tour" title="Skip the tour" data-skip>×</button></div>
        <div class="tour-bar"><i></i></div><h3 id="tour-title"></h3><p id="tour-body"></p>
        <div class="tour-actions"><button type="button" class="tour-link" data-skip>Skip the tour</button>
          <div class="nav"><button type="button" class="tour-btn" data-back>← Back</button>
          <button type="button" class="tour-btn primary" data-next>Next →</button></div></div>
      </div>
      <button type="button" class="tour-btn tour-skip-float" data-skip hidden>Skip the tour</button>`);
    spotEl = root.querySelector('.tour-spot');
    cardEl = root.querySelector('.tour-card');
    cursorEl = root.querySelector('.tour-cursor');
    root.querySelectorAll('[data-skip]').forEach(b => b.addEventListener('click', () => end('skipped')));
    root.querySelector('[data-back]').addEventListener('click', back);
    root.querySelector('[data-next]').addEventListener('click', next);
  }

  function ensureLayer() {
    if (!root || !cardEl) running();
    else if (root.parentNode !== host()) host().appendChild(root);   // a window opened or closed: follow it
  }

  async function moveCursor(x, y, ms = 650) {
    if (cursorEl.hidden) {
      cursorEl.style.transitionDuration = '0ms';
      cursorEl.style.transform = `translate(${x + 60}px, ${y + 80}px)`;
      cursorEl.hidden = false;
      await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
    }
    const dur = reduced() ? 0 : ms;
    cursorEl.style.transitionDuration = `${dur}ms`;
    cursorEl.style.transform = `translate(${x}px, ${y}px)`;
    await sleep(dur + 40);
  }

  async function perform(act, cancelled) {
    const el = act.at ? await waitFor(act.at, 2500) : null;
    if (cancelled()) return;
    if (el) {
      reveal(el);
      await sleep(250);
      const r = el.getBoundingClientRect();
      await moveCursor(r.left + Math.min(r.width / 2, 120), r.top + Math.min(r.height / 2, 24));
      if (cancelled()) return;
      cursorEl.classList.remove('pressed'); void cursorEl.offsetWidth; cursorEl.classList.add('pressed');
      await sleep(200);
    }
    if (act.navigates) store.set(STATE, { side: SIDE, i: index, ready: true });   // shown when the next page has loaded
    await act.run();
    await sleep(act.navigates ? 5000 : 400);   // a page load ends it; otherwise let the page settle
  }

  function reveal(el) {
    const r = el.getBoundingClientRect();
    const across = r.left < 0 || r.right > innerWidth;   // e.g. a column far right in a table that scrolls sideways
    if (across || r.top < 70 || r.bottom > innerHeight - 20) {
      el.scrollIntoView({ block: 'center', inline: across ? 'center' : 'nearest', behavior: reduced() ? 'auto' : 'smooth' });
    }
  }

  async function go(i, forward) {
    const my = ++token;
    const cancelled = () => my !== token || !root;
    const prev = STEPS[index];
    if (prev && prev !== STEPS[i] && prev.leave && !(forward && STEPS[i].acts)) prev.leave();
    index = i;
    const step = STEPS[i];
    const state = store.get(STATE) || {};
    const ready = state.i === i && state.ready;
    store.set(STATE, { side: SIDE, i, ready: !!ready });
    const acts = forward && step.acts && !ready;
    if (!acts && !onPage(step)) { location.href = step.page; return; }
    ensureLayer();
    acting = true;
    render();
    try {
      if (acts) {   // on the page the visitor is on: the click that leads to this step
        for (const act of step.acts()) {
          if (cancelled()) return;
          await perform(act, cancelled);
        }
        if (!onPage(step)) { store.set(STATE, { side: SIDE, i, ready: true }); location.href = step.page; return; }
      }
      if (cancelled()) return;
      if (prev && prev.leave && forward && step.acts) prev.leave();
      if (step.enter) await step.enter();
      if (cancelled()) return;
      store.set(STATE, { side: SIDE, i, ready: true });
      ensureLayer();
      const el = step.target ? await waitFor(step.target) : null;
      if (cancelled()) return;
      if (el) { reveal(el); await sleep(350); }
      if (!step.target && cursorEl) cursorEl.hidden = true;
      spotSel = el ? step.target : null;
    } catch (e) {
      console.error('Tour step failed', e);
      spotSel = null;
    }
    acting = false;
    render();
    cardEl.querySelector('[data-next]').focus({ preventScroll: true });
  }

  function render() {
    if (!cardEl) return;
    const step = STEPS[index], last = index === STEPS.length - 1;
    cardEl.classList.toggle('hidden', acting);
    root.querySelector('.tour-skip-float').hidden = !acting;
    root.querySelector('[data-progress]').textContent = `Step ${index + 1} of ${STEPS.length}`;
    root.querySelector('.tour-bar i').style.width = `${((index + 1) / STEPS.length) * 100}%`;
    cardEl.querySelector('#tour-title').textContent = step.title;
    cardEl.querySelector('#tour-body').textContent = step.body;
    cardEl.querySelector('[data-back]').hidden = index === 0;
    cardEl.querySelector('[data-back]').disabled = acting;
    cardEl.querySelector('[data-next]').disabled = acting;
    cardEl.querySelector('[data-next]').textContent = last ? 'Finish' : 'Next →';
    cardEl.querySelector('.tour-link').hidden = last;
    place();
  }

  // The card goes beside the highlight on the first side with room (right, left, below, above), never over it; for
  // a highlight too big for that, inside its lower right corner; without one, centred. Always on screen.
  function placeCard(t, card, view, gap = 14, m = 12) {
    const clamp = (v, lo, hi) => Math.min(Math.max(v, lo), Math.max(lo, hi));
    const maxL = view.w - card.w - m, maxT = view.h - card.h - m;
    if (!t) return { left: clamp((view.w - card.w) / 2, m, maxL), top: clamp((view.h - card.h) / 2, m, maxT) };
    const midY = clamp(t.top + t.height / 2 - card.h / 2, m, maxT), midX = clamp(t.left + t.width / 2 - card.w / 2, m, maxL);
    if (t.right + gap + card.w <= view.w - m) return { left: t.right + gap, top: midY };
    if (t.left - gap - card.w >= m) return { left: t.left - gap - card.w, top: midY };
    if (t.bottom + gap + card.h <= view.h - m) return { left: midX, top: t.bottom + gap };
    if (t.top - gap - card.h >= m) return { left: midX, top: t.top - gap - card.h };
    const corners = [[maxL, maxT], [maxL, m], [m, maxT], [m, m]].map(([left, top]) => {
      const w = Math.max(0, Math.min(left + card.w, t.right) - Math.max(left, t.left));
      const h = Math.max(0, Math.min(top + card.h, t.bottom) - Math.max(top, t.top));
      return { left, top, covered: w * h };
    });
    return corners.reduce((a, b) => (b.covered < a.covered ? b : a));
  }

  function place() {
    if (!root || !cardEl) return;
    const el = spotSel && !acting ? $(spotSel) : null;
    let box = null;
    if (el) {
      const r = el.getBoundingClientRect(), pad = 6;
      const left = Math.max(r.left - pad, 0), top = Math.max(r.top - pad, 0);
      const right = Math.min(r.right + pad, innerWidth), bottom = Math.min(r.bottom + pad, innerHeight);
      if (right > left && bottom > top) box = { left, top, right, bottom, width: right - left, height: bottom - top };
    }
    root.querySelector('.tour-dim').hidden = !!box;
    spotEl.hidden = !box;
    if (box) Object.assign(spotEl.style, { left: `${box.left}px`, top: `${box.top}px`, width: `${box.width}px`, height: `${box.height}px` });
    const pos = placeCard(box, { w: cardEl.offsetWidth || 340, h: cardEl.offsetHeight || 220 }, { w: innerWidth, h: innerHeight });
    Object.assign(cardEl.style, { left: `${pos.left}px`, top: `${pos.top}px` });
  }
  (function follow() {   // scrolling and resizing move the highlight
    try { place(); } catch (e) {}
    requestAnimationFrame(follow);
  })();

  function next() {
    if (acting) return;
    if (index >= STEPS.length - 1) end('done');
    else go(index + 1, true);
  }

  function back() {
    if (acting || index === 0) return;
    if (cursorEl) cursorEl.hidden = true;
    go(index - 1, false);
  }

  function start() {
    store.set(STATE, { side: SIDE, i: 0, ready: false });
    unmount();
    go(0, true);
  }

  function end(how) {
    token++;
    markSeen(how);
    store.drop(STATE);
    unmount();   // the page stays as it is (a window the tour opened too): the visitor goes on from there
    // skipped before choosing a sample student: offer the choice, as the demo does without the tour
    if (how === 'skipped' && $('[data-autopick="1"]')) $('[data-open-picker]')?.click();
  }

  document.addEventListener('click', e => {
    if (e.target.closest('[data-tour-start]')) { e.preventDefault(); closeDialogs(); start(); }
  });

  function boot() {
    const state = store.get(STATE);
    if (state && state.side === SIDE && STEPS[state.i]) { index = state.i; go(state.i, true); }
    else if (OFFER) { store.drop(STATE); closeDialogs(); welcome(); }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
  window.UGSTour = { start, seen };
})();
