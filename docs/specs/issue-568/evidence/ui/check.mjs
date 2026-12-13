// issue-568 testing-plan T5 + T9 (+ T8 abuse cases 1 and 5): the walkthrough page, headless.
//
//   npm i --prefix docs/specs/issue-568/evidence/ui playwright@1 axe-core@4
//   (cd cli && uv run python ../docs/specs/issue-568/evidence/ui/fixture.py /tmp/wt)
//   node docs/specs/issue-568/evidence/ui/check.mjs /tmp/wt/walkthrough.html [outDir]
//
// Drives the page the CLI built from the fixture through every state of the
// evidence plan, in light and dark, and guided mode at 390 px. Checks: each
// state shows what it should, the hostile string in a body, a file name, a
// signature, an explanation and the briefing is visible as text and runs
// nothing, the page makes no request with the network blocked, no page error,
// no serious or critical axe violation, the keyboard reaches every control,
// arrow keys move the stop, and reduced motion removes the animation.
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

  // Guided, by module: briefing, module stop, each kind of card.
  await tabTo(page, 'PR #7');
  const briefing = await text(page, '#main');
  check(briefing.includes('Reviewer briefing') && briefing.includes('Review effort 2 / 5'), `${scheme}: the first stop is the briefing with its effort score`);
  check(briefing.includes('<img src=x onerror='), `${scheme}: hostile briefing text is visible as text`);
  check(/1 stale/.test(briefing), `${scheme}: the briefing counts the stale explanation`);
  await shot('briefing');
  await page.locator('#next').click();
  const moduleStop = await text(page, '.card');
  check(/module/.test(moduleStop) && /changed in this module/.test(moduleStop), `${scheme}: a module stop opens each module`);
  await axe(page, `${scheme} module stop`);
  await shot('module-stop');

  // "By module" finishes a module before the next one starts.
  const files = [];
  await tabTo(page, 'PR #7');
  for (let i = 0; i < 60 && !(await page.locator('#next').isDisabled()); i++) {
    await page.locator('#next').click();
    const f = await page.evaluate(() => { const k = document.querySelector('.card .kicker span:last-child'); const b = document.querySelector('.card .badge.kind'); return b && b.textContent !== 'test' && k ? k.textContent : null; });
    if (f && files[files.length - 1] !== f) files.push(f);
  }
  check(new Set(files).size === files.length && files.length >= 3, `${scheme}: guided by module finishes a module before the next (${files.length} modules)`);

  const kind = k => `(() => { const b = document.querySelector('.card > .kicker .badge.kind'); return !!b && b.textContent === '${k}'; })()`;
  const named = n => `(() => { const h = document.querySelector('.card h2.name'); return !!h && h.textContent === '${n}'; })()`;
  await tabTo(page, 'PR #7');
  if (await stopAt(page, named('total'), 'the function card')) {
    const card = await text(page, '.card');
    check(card.includes("note='</script><script>window.__pwned=1</script>"), `${scheme}: hostile signature is visible as text`);
    check(card.includes('Explains this change. </script>'), `${scheme}: hostile explanation is visible as text`);
    check(/Called by/i.test(card) && /Calls[\s\S]*_round/i.test(card) && /Tests[\s\S]*test_total/i.test(card), `${scheme}: a function card lists callers, callees and tests`);
    check((await page.locator('.diagram .node.on').count()) === 1, `${scheme}: the diagram marks the current declaration`);
    check((await page.locator('.diagram .edge.path').count()) >= 1, `${scheme}: the diagram highlights the call path`);
    await shot('function-card');
    await page.getByRole('button', { name: 'Show body' }).click();
    const diff = await text(page, '.code');
    check(diff.includes('-def total(n):') && diff.includes('# </script><script>window.__pwned=1</script>'), `${scheme}: the body opens as a diff, hostile comment as text`);
    await shot('body-diff');
    await press(page, 'New code');
    const fresh = await text(page, '.code');
    check(!fresh.includes('def total(n):\n') && fresh.includes('def total(n, mode=Mode.NET'), `${scheme}: the body switches to the new code only`);
    await axe(page, `${scheme} function card, body open`);
    await shot('body-new');
  }
  await tabTo(page, 'PR #7');
  if (await stopAt(page, kind('enum'), 'the enum card')) {
    check((await text(page, '.card')).includes('class Mode(Enum)'), `${scheme}: an enum gets a card with its signature`);
    await shot('enum-card');
  }
  await tabTo(page, 'PR #7');
  if (await stopAt(page, named('_round'), 'the stale card')) {
    check((await text(page, '.card .stale')).startsWith('Explanation is stale'), `${scheme}: a stale explanation shows a notice, not its text`);
    await shot('stale-notice');
  }
  await tabTo(page, 'PR #7');
  if (await stopAt(page, named('odd_name'), 'the card of the hostile file name')) {
    check((await text(page, '.card .kicker')).includes('a<img src=x onerror=window.__pwned=1>.py'), `${scheme}: hostile file name is visible as text`);
  }
  await tabTo(page, 'PR #7');
  if (await stopAt(page, kind('setting'), 'the setting card')) {
    const card = await text(page, '.card');
    check(/retries/.test(card) && /Before[\s\S]*After/i.test(card) && /3[\s\S]*5/.test(card), `${scheme}: a setting card shows old and new values`);
    await shot('setting-card');
  }
  if (await stopAt(page, kind('test'), 'the tests section')) {
    check(/Exercises[\s\S]*total/i.test(await text(page, '.card')), `${scheme}: a test card lists what it exercises`);
    await shot('tests');
  }
  if (await stopAt(page, `(() => { const k = document.querySelector('.card .kicker'); return !!k && k.textContent === 'Other changed files'; })()`, 'the other files')) {
    check((await text(page, '.card')).includes('Makefile'), `${scheme}: other changed files are listed`);
  }

  // Guided, by code flow: the entry point first, then what it calls.
  await tabTo(page, 'PR #7');
  await press(page, 'By code flow');
  const flow = [];
  for (let i = 0; i < 4; i++) { await page.locator('#next').click(); flow.push(await text(page, '.card h2.name')); }
  check(flow[0] === 'total' && flow.indexOf('_round') > 0 && flow.indexOf('rate_for') > 0 && !flow.some(f => f.includes('/')), `${scheme}: by code flow traces total down its calls, with no module stop (${flow.join(' › ')})`);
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
  await page.locator('#next').click(); await page.locator('#next').click();
  await page.evaluate(() => document.activeElement && document.activeElement.blur());
  for (let i = 0; i < 80; i++) {
    await page.keyboard.press('Tab');
    reached.add(await page.evaluate(() => { const a = document.activeElement; if (!a) return ''; if (a.closest('svg')) return 'node'; return a.getAttribute('role') === 'tab' ? 'tab' : a.id || a.className || a.tagName; }));
  }
  for (const want of ['tab', 'm-guided', 'm-explore', 'o-flow', 'internal', 'next', 'bodybtn', 'node'])
    check(reached.has(want), `${scheme}: the keyboard reaches ${want}`);

  // Internal switch, then explore mode.
  await tabTo(page, 'PR #7');
  const all = await where(page);
  await page.locator('#internal').uncheck();
  check((await where(page)) !== all && /hidden/.test(await text(page, '#hiddencount')), `${scheme}: the internal switch hides internal declarations and says how many`);
  await press(page, 'Explore');
  const explore = await text(page, '#main');
  check(explore.includes('total') && !explore.includes('_round\n') && explore.includes('shop/tax.py'), `${scheme}: explore mode shows every module at once, internal hidden`);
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
  await page.locator('#next').click(); await page.locator('#next').click(); await page.locator('#next').click();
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
  await press(page, 'By code flow');
  for (let i = 1; i <= 3; i++) { await page.locator('#next').click(); await page.waitForTimeout(350); await page.screenshot({ path: join(out, `flow-frame-${i}.png`) }); }
  await page.close();
}

await browser.close();
console.log(failures.length ? `\n${failures.length} FAILED` : '\nall checks passed');
process.exit(failures.length ? 1 : 0);
