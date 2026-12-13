// issue-568 testing-plan T5 + T9 (+ T8 abuse cases 1 and 5): the walkthrough page, headless.
//
//   npm i --prefix docs/specs/issue-568/evidence/ui playwright@1 axe-core@4
//   (cd cli && uv run python ../docs/specs/issue-568/evidence/ui/fixture.py /tmp/wt)
//   node docs/specs/issue-568/evidence/ui/check.mjs /tmp/wt/walkthrough.html [outDir]
//
// Drives the page the CLI built from the fixture through every state of the
// evidence plan, in light and dark, and guided mode at 390 px. Checks: one stop
// per source file with its whole diff open, line numbers and syntax colours;
// each note sits at the line its declaration starts on; settings share one
// stop and tests share one stop; the hostile string in a diff, a file name, an
// explanation and the briefing is visible as text and runs nothing; the page
// makes no request with the network blocked, no page error, no serious or
// critical axe violation, the keyboard reaches every control, arrow keys move
// the stop, and reduced motion removes the animation.
// Screenshots land in outDir (default: this directory). Exit code 1 on failure.
// MODULES=<dir with node_modules> and CHROMIUM=<binary> override the defaults.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join, dirname, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const require = createRequire(join(process.env.MODULES || here, 'package.json'));
const { chromium } = require('playwright');
const axeSource = readFileSync(require.resolve('axe-core/axe.min.js'), 'utf8');

const url = pathToFileURL(resolve(process.argv[2])).href;
const out = resolve(process.argv[3] || here);
const failures = [];
const check = (ok, what) => { console.log(`${ok ? 'ok  ' : 'FAIL'} ${what}`); if (!ok) failures.push(what); };
const browser = await chromium.launch(
  process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : { channel: 'chrome' });

const text = (page, sel) => page.locator(sel).first().innerText();
const where = page => text(page, '#where');
const press = (page, label) => page.getByRole('button', { name: label, exact: true }).click();
const tabTo = async (page, label) => page.getByRole('tab', { name: label, exact: true }).click();
// Step forward until the card matches; fails the check if it never does.
async function stopAt(page, test, what) {
  for (let i = 0; i < 60; i++) {
    if (await page.evaluate(test)) return true;
    if (await page.locator('#next').isDisabled()) break;
    await page.locator('#next').click();
  }
  check(false, `reached ${what}`);
  return false;
}
async function axe(page, tag) {
  await page.evaluate(axeSource);
  const result = await page.evaluate(() => window.axe.run(document, { resultTypes: ['violations'] }));
  const bad = result.violations.filter(v => v.impact === 'serious' || v.impact === 'critical');
  check(bad.length === 0, `${tag}: no serious or critical axe violation` +
    (bad.length ? ' — ' + bad.map(v => `${v.id} (${v.nodes.length})`).join(', ') : ''));
}

for (const scheme of ['light', 'dark']) {
  const context = await browser.newContext({ viewport: { width: 1180, height: 900 }, colorScheme: scheme });
  // Abuse case 5: nothing but the file itself may be requested.
  const network = [];
  await context.route('**/*', route => {
    if (route.request().url().startsWith('file:')) return route.continue();
    network.push(route.request().url());
    return route.abort();
  });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push(String(e)));
  page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
  const shot = name => page.screenshot({ path: join(out, `${name}-${scheme}.png`) });
  await page.goto(url);

  // Overview: one row per pull request, and the call that crosses them.
  check((await page.getByRole('tab').count()) === 3, `${scheme}: overview and one tab per pull request`);
  const overview = await text(page, '#main');
  check(/PR #7[\s\S]*merged/.test(overview) && /PR #9[\s\S]*open/.test(overview), `${scheme}: overview lists each pull request with its state`);
  check(overview.includes('PR #9 pay') && overview.includes('PR #7 total'), `${scheme}: overview lists the call that crosses pull requests`);
  await axe(page, `${scheme} overview`);
  await shot('overview');

  // Guided: the briefing, then one stop per source file.
  await tabTo(page, 'PR #7');
  const briefing = await text(page, '#main');
  check(briefing.includes('Reviewer briefing') && briefing.includes('Review effort 2 / 5'), `${scheme}: the first stop is the briefing with its effort score`);
  check(briefing.includes('<img src=x onerror='), `${scheme}: hostile briefing text is visible as text`);
  check(/1 stale/.test(briefing), `${scheme}: the briefing counts the stale explanation`);
  check((await page.locator('.diagram .node').count()) === 3, `${scheme}: the briefing stop maps the three source files`);
  check((await page.locator('.diagram .edge').count()) >= 1, `${scheme}: the map draws the call between files`);
  check((await where(page)) === 'Stop 1 of 7', `${scheme}: seven stops — briefing, three source files, settings, tests, other files (${await where(page)})`);
  await axe(page, `${scheme} briefing`);
  await shot('briefing');

  // Every source file is one stop, and no stop is a single declaration.
  const names = [];
  for (let i = 0; i < 10 && !(await page.locator('#next').isDisabled()); i++) {
    await page.locator('#next').click();
    names.push(await text(page, '.card h2.name'));
  }
  check(names.length === 6 && names.slice(0, 3).every(n => n.endsWith('.py')) && new Set(names).size === 6,
    `${scheme}: each source file is one stop (${names.join(' | ')})`);
  check(names[3] === 'Settings' && names[4] === 'Changed test files', `${scheme}: settings share one stop and tests share one stop`);

  const named = n => `(() => { const h = document.querySelector('.card h2.name'); return !!h && h.textContent === '${n}'; })()`;
  await tabTo(page, 'PR #7');
  if (await stopAt(page, named('shop/cart.py'), 'the stop of shop/cart.py')) {
    const card = await text(page, '.card');
    // The whole diff of the file is open: no button to press first.
    check(card.includes('from shop.tax import rate_for') && card.includes('def total(n):') && card.includes('RATE = 3'),
      `${scheme}: the stop shows the whole diff of the file, code outside declarations included`);
    check((await page.locator('.code .l.a').count()) >= 10 && (await page.locator('.code .l.d').count()) >= 2,
      `${scheme}: added and removed lines are marked`);
    const numbers = await page.locator('.code .l.a .no').allInnerTexts();
    check(numbers.some(n => /^\d+$/.test(n.trim())), `${scheme}: the diff carries line numbers`);
    check(card.includes('# </script><script>window.__pwned=1</script>'), `${scheme}: hostile comment in the diff is visible as text`);
    check(card.includes("note='</script><script>window.__pwned=1</script>"), `${scheme}: hostile signature in the diff is visible as text`);
    check(card.includes('Explains this change. </script>'), `${scheme}: hostile explanation is visible as text`);
    // Syntax colours: a keyword, a string and a comment each have their own.
    const colours = await page.evaluate(() => { const c = k => { const e = document.querySelector('.code .t' + k); return e ? getComputedStyle(e).color : null; };
      const plain = getComputedStyle(document.querySelector('.code .tx')).color; return { plain, comment: c(1), string: c(2), keyword: c(3), number: c(4), call: c(5) }; });
    check(colours.keyword && colours.string && colours.comment && new Set(Object.values(colours)).size >= 5,
      `${scheme}: keywords, strings, comments and numbers have their own colours`);
    const kw = await page.locator('.code .t3').allInnerTexts();
    check(kw.includes('def') && kw.includes('return') && kw.includes('class'), `${scheme}: the coloured keywords are the language's own (${[...new Set(kw)].slice(0, 6).join(' ')})`);
    // Each note sits right above the line its declaration starts on.
    const placed = await page.evaluate(() => [...document.querySelectorAll('.hunk .note')].map(n => {
      const next = n.nextElementSibling; const line = next && next.querySelector('.l .tx'); return [n.querySelector('h3').textContent, line ? line.textContent : null]; }));
    const at = Object.fromEntries(placed);
    check((at.total || '').startsWith('def total(n, mode=Mode.NET') && (at.Mode || '').startsWith('class Mode(Enum)') && (at._round || '').startsWith('def _round(value)'),
      `${scheme}: each explanation sits above the line its declaration starts on`);
    check(placed.length === 5, `${scheme}: the stop carries a note for each changed declaration (${placed.length})`);
    const note = page.locator('.note[data-item="shop/cart.py::total::function"]');
    check((await note.locator('summary').innerText()).startsWith('Called by'), `${scheme}: callers, callees and tests fold under the note`);
    await note.locator('summary').click();
    const rel = await note.innerText();
    check(/Calls[\s\S]*_round/i.test(rel) && /Tests[\s\S]*test_total/i.test(rel), `${scheme}: an opened note lists callers, callees and tests`);
    check((await text(page, '.note[data-item="shop/cart.py::_round::function"] .stale')).startsWith('Explanation is stale'), `${scheme}: a stale explanation shows a notice, not its text`);
    check((await text(page, '.note[data-item="shop/cart.py::Mode::enum"]')).includes('enum'), `${scheme}: an enum has its own note`);
    await axe(page, `${scheme} source file stop`);
    await shot('module-stop');
    await note.scrollIntoViewIfNeeded();
    await shot('note-open');
    // A link in a note goes to the stop of the file that holds the target.
    await note.getByRole('button', { name: 'rate_for', exact: true }).click();
    check((await text(page, '.card h2.name')) === 'shop/tax.py', `${scheme}: a callee link opens the stop of its file`);
  }
  await tabTo(page, 'PR #7');
  if (await stopAt(page, `(() => { const h = document.querySelector('.card h2.name'); return !!h && h.textContent.includes('onerror'); })()`, 'the stop of the hostile file name')) {
    check((await text(page, '.card h2.name')) === 'shop/a<img src=x onerror=window.__pwned=1>.py', `${scheme}: hostile file name is visible as text`);
  }
  await tabTo(page, 'PR #7');
  if (await stopAt(page, named('Settings'), 'the settings stop')) {
    const card = await text(page, '.card');
    check(/retries/.test(card) && /Before[\s\S]*After/i.test(card) && /3[\s\S]*5/.test(card), `${scheme}: a setting shows old and new values`);
    check(card.includes('retries: 5') && (await page.locator('.code .t7').count()) >= 1, `${scheme}: the settings stop shows the file's diff with its keys coloured`);
    await axe(page, `${scheme} settings stop`);
    await shot('settings-stop');
  }
  if (await stopAt(page, named('Changed test files'), 'the tests stop')) {
    const card = page.locator('.card');
    check((await card.innerText()).includes('tests/test_cart.py'), `${scheme}: the tests stop lists each changed test file`);
    await card.locator('summary', { hasText: 'Changed tests' }).click(); await page.waitForTimeout(150); // the part is drawn on its toggle event
    check(/Exercises[\s\S]*total/i.test(await card.innerText()), `${scheme}: a test file lists what it exercises`);
    check((await page.locator('.card .code').count()) === 0, `${scheme}: a test diff is not drawn until it is opened`);
    await card.locator('summary', { hasText: 'Diff' }).click(); await page.waitForTimeout(150); // the part is drawn on its toggle event
    check((await card.innerText()).includes('assert total(1) == 3'), `${scheme}: a test file's diff opens in place`);
    await axe(page, `${scheme} tests stop`);
    await shot('tests');
  }
  if (await stopAt(page, `(() => { const k = document.querySelector('.card .kicker'); return !!k && k.textContent === 'Other changed files'; })()`, 'the other files')) {
    check((await text(page, '.card')).includes('Makefile'), `${scheme}: other changed files are listed`);
  }

  // By code flow: the file of the entry point first, then the files it calls into.
  await tabTo(page, 'PR #7');
  const byModule = [];
  for (let i = 0; i < 3; i++) { await page.locator('#next').click(); byModule.push(await text(page, '.card h2.name')); }
  await press(page, 'By code flow');
  const flow = [];
  for (let i = 0; i < 3; i++) { await page.locator('#next').click(); flow.push(await text(page, '.card h2.name')); }
  check(flow[0] === 'shop/cart.py' && flow.indexOf('shop/tax.py') > 0 && new Set(flow).size === 3,
    `${scheme}: by code flow starts at the file of the entry point (${flow.join(' › ')})`);
  check((await where(page)) === 'Stop 4 of 7', `${scheme}: by code flow keeps one stop per file`);
  await shot('by-flow');
  await press(page, 'By module');

  // Keyboard: arrows move the stop; Tab reaches the controls.
  await tabTo(page, 'PR #7');
  const before = await where(page);
  await page.locator('body').press('ArrowRight');
  const after = await where(page);
  await page.locator('body').press('ArrowLeft');
  check(before !== after && (await where(page)) === before, `${scheme}: arrow keys move the stop (${before} → ${after})`);
  const reached = new Set();
  const walk = async () => { await page.evaluate(() => document.activeElement && document.activeElement.blur());
    for (let i = 0; i < 60; i++) {
      await page.keyboard.press('Tab');
      reached.add(await page.evaluate(() => { const a = document.activeElement; if (!a) return ''; if (a.closest('svg')) return 'node'; return a.getAttribute('role') === 'tab' ? 'tab' : a.id || a.className || a.tagName; }));
    } };
  await walk();
  await stopAt(page, named('shop/cart.py'), 'the stop of shop/cart.py, for the keyboard');
  await walk();
  for (const want of ['tab', 'm-guided', 'm-explore', 'o-flow', 'n-full', 'internal', 'next', 'node', 'link', 'code', 'SUMMARY'])
    check(reached.has(want), `${scheme}: the keyboard reaches ${want}`);

  // The call diagram: who calls a function and what it calls, drawn when it comes into view.
  await tabTo(page, 'PR #7');
  await stopAt(page, named('shop/cart.py'), 'the stop of shop/cart.py, for the call diagrams');
  const fileFlow = page.locator('.card > svg.flow');
  check((await fileFlow.count()) === 1 && /cart\.py[\s\S]*tax\.py/.test(await fileFlow.textContent()), `${scheme}: a file stop draws the files it calls into`);
  const fnFlow = page.locator('.note[data-item="shop/cart.py::total::function"] svg.flow');
  await fnFlow.scrollIntoViewIfNeeded(); await page.waitForTimeout(1600);
  check((await fnFlow.count()) === 1 && /_round[\s\S]*rate_for/.test(await fnFlow.textContent()) && (await fnFlow.evaluate(s => s.classList.contains('in'))),
    `${scheme}: a function's note draws what it calls, once it is in view`);
  check((await fnFlow.locator('.wire').count()) === 2 && (await fnFlow.locator('animateMotion').count()) === 2, `${scheme}: each call is a line with a moving dot`);
  await shot('call-diagram');
  const roundFlow = page.locator('.note[data-item="shop/cart.py::_round::function"] svg.flow');
  check(/total[\s\S]*_round/.test(await roundFlow.textContent()), `${scheme}: a function's note draws who calls it`);
  await fnFlow.getByRole('button', { name: /rate_for/ }).click();
  check((await text(page, 'h2.name')) === 'shop/tax.py', `${scheme}: a node of the diagram opens the stop of that function`);

  // New code shows its interface: the body of an added callable is folded.
  await tabTo(page, 'PR #7');
  await stopAt(page, named('shop/cart.py'), 'the stop of shop/cart.py, for the bodies of new code');
  const body = page.locator('details.fold[data-body="shop/cart.py::_round::function"]');
  const lineShown = t => page.locator('.code .l', { hasText: t }).first().isVisible();
  check((await body.count()) === 1 && !(await body.evaluate(d => d.open)) && (await lineShown('def _round(value)'))
    && !(await lineShown('return int(value) + _STEP - 1')), `${scheme}: an added function shows its header, and its body is folded`);
  check((await page.locator('details.fold[data-body="shop/cart.py::total::function"]').count()) === 0 && (await lineShown('return n * RATE')),
    `${scheme}: a function that existed before keeps its changed lines open`);
  await page.waitForTimeout(500); await body.evaluate(d => d.scrollIntoView({ block: 'center' })); await shot('new-code-interfaces'); // after the card's entrance
  await body.locator('summary').click(); await page.waitForTimeout(150);
  check(await lineShown('return int(value) + _STEP - 1'), `${scheme}: one click opens the body of one added function`);
  await press(page, 'Full'); 
  check(await page.locator('details.fold').evaluateAll(a => a.length > 0 && a.every(d => d.open)), `${scheme}: the switch opens every folded body`);
  await press(page, 'New code: interfaces');
  check(await page.locator('details.fold').evaluateAll(a => a.length > 0 && a.every(d => !d.open)), `${scheme}: the switch folds every body again`);

  // Internal switch: the notes of internal declarations go, the diff stays.
  await tabTo(page, 'PR #7');
  await stopAt(page, named('shop/cart.py'), 'the stop of shop/cart.py, for the internal switch');
  await page.locator('#internal').uncheck();
  const withoutInternal = await text(page, '.card');
  check(/hidden/.test(await text(page, '#hiddencount')) && (await page.locator('.note[data-item="shop/cart.py::_round::function"]').count()) === 0
    && withoutInternal.includes('def _round(value)'), `${scheme}: the internal switch hides internal notes, says how many, and keeps the diff`);
  check(await page.locator('details.fold[data-body="shop/cart.py::_round::function"]').evaluateAll(a => a.length === 1 && !a[0].open)
    && !(await page.locator('.code .l', { hasText: 'return int(value) + _STEP - 1' }).first().isVisible()),
    `${scheme}: the body of a new internal function stays folded when internal notes are hidden`);

  // Explore: every file on one page, each opened where it stands.
  await press(page, 'Explore');
  const closed = await text(page, '#main');
  check(closed.includes('shop/cart.py') && closed.includes('shop/tax.py') && closed.includes('Changed test files') && (await page.locator('.code').count()) === 0,
    `${scheme}: explore mode lists every file, with no diff drawn until one is opened`);
  await page.locator('details.outline > summary', { hasText: 'shop/cart.py' }).click(); await page.waitForTimeout(150); // the part is drawn on its toggle event
  check((await text(page, '#main')).includes('def total(n, mode=Mode.NET') && (await page.locator('.note[data-item="shop/cart.py::_round::function"]').count()) === 0,
    `${scheme}: an opened file shows its diff and notes, internal hidden`);
  await axe(page, `${scheme} explore`);
  await shot('explore-internal-hidden');

  check(!(await page.evaluate(() => window.__pwned)), `${scheme}: no hostile string ran (abuse case 1)`);
  check(network.length === 0, `${scheme}: the page made no network request (abuse case 5)${network.length ? ' — ' + network[0] : ''}`);
  check(errors.length === 0, `${scheme}: no page error${errors.length ? ' — ' + errors[0] : ''}`);
  await context.close();
}

// 390 px: guided mode fits, no horizontal scroll.
{
  const page = await browser.newPage({ viewport: { width: 390, height: 844 }, colorScheme: 'light' });
  await page.goto(url);
  await tabTo(page, 'PR #7');
  for (let i = 0; i < 6 && (await page.locator('.card h2.name').first().innerText()) !== 'shop/cart.py'; i++) await page.locator('#next').click();
  const wide = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  check(wide <= 0, `390 px: no horizontal scroll (${wide} px over)`);
  await axe(page, '390 px guided');
  await page.waitForTimeout(400); // let the entering card settle before the picture
  await page.screenshot({ path: join(out, 'guided-mobile.png') });
  await page.close();
}

// Reduced motion: the entering card does not animate, and the stops still move.
{
  const page = await browser.newPage({ viewport: { width: 1180, height: 900 }, reducedMotion: 'reduce' });
  await page.goto(url);
  await tabTo(page, 'PR #7');
  await page.locator('#next').click();
  const animation = await page.evaluate(() => getComputedStyle(document.querySelector('.card')).animationName);
  check(animation === 'none', `reduced motion: the card does not animate (${animation})`);
  await page.close();
}
{
  const page = await browser.newPage({ viewport: { width: 1180, height: 900 } });
  await page.goto(url);
  await tabTo(page, 'PR #7');
  await page.locator('#next').click();
  const animation = await page.evaluate(() => getComputedStyle(document.querySelector('.card')).animationName);
  check(animation !== 'none', `default motion: the entering card animates (${animation})`);
  // Frames of the guided flow, for the animated capture.
  for (let i = 1; i <= 3; i++) { await page.locator('#next').click(); await page.waitForTimeout(350); await page.screenshot({ path: join(out, `flow-frame-${i}.png`) }); }
  await page.close();
}

await browser.close();
console.log(failures.length ? `\n${failures.length} FAILED` : '\nall checks passed');
process.exit(failures.length ? 1 : 0);
