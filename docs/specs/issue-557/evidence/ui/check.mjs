// issue-557 testing-plan T5 + T9 (+ T8 abuse case 7): the quiz page template, headless.
//
//   npm i --prefix docs/specs/issue-557/evidence/ui playwright@1 axe-core@4
//   node docs/specs/issue-557/evidence/ui/check.mjs skills/the-loop/templates/quiz.html [outDir]
//
// Fills the template's one QUIZ block four ways — a spec quiz, a code quiz with
// no Part 1, a code quiz with Part 1 carried over, and one with Part 1
// regenerated — and checks each in light and dark: which parts and notes show,
// zero feedback before a selection, feedback after, the progress line, the
// hostile string in EVERY field rendered as text and never run, no network
// request, no page error, an axe-core pass, and the keyboard reaching an option
// and the Part 2 link. Then no horizontal scroll at 375 px, and the frames of
// the answer-and-jump flow. Screenshots land in outDir (default: this
// directory). Exit code 1 on any failure.
import { readFileSync, writeFileSync, mkdtempSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join, dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const require = createRequire(join(here, 'package.json'));
const { chromium } = require('playwright');
const axeSource = readFileSync(require.resolve('axe-core/axe.min.js'), 'utf8');

const template = resolve(process.argv[2]);
const out = resolve(process.argv[3] || here);
const HOSTILE = '</script><script>window.__pwned = true</script><img src=x onerror="window.__pwned=true">';
const question = (n) => ({
  q: `Q${n}: what crosses the boundary? ${HOSTILE}`,
  options: ['Only the login', `The comment text ${HOSTILE}`, 'Nothing at all'],
  answer: 0,
  why: `Only identity crosses. ${HOSTILE}`,
});
const three = [question(1), question(2), question(3)];
const forms = {
  'spec-quiz': { kind: 'spec', questions: three },
  'code-quiz-one-part': { kind: 'code', part2: { questions: three } },
  'code-quiz-carried': { kind: 'code', part1: { origin: 'carried', questions: three }, part2: { questions: three } },
  'code-quiz-regenerated': { kind: 'code', part1: { origin: 'regenerated', questions: three }, part2: { questions: three } },
};
// The authoring rule the template states: the QUIZ block writes every "<" as
// <, so no string can close the <script> element it sits in.
const block = (value) => JSON.stringify(value).replace(/</g, '\\u003c');
const source = readFileSync(template, 'utf8');
const dir = mkdtempSync(join(tmpdir(), 'quiz-'));
const fill = (name, data) => {
  const html = source
    .replace(/(<script type="application\/json" id="quiz">)[\s\S]*?(<\/script>)/, (_, a, b) => `${a}${block(data)}${b}`)
    .replace(/\{\{[^}]*\}\}/g, 'Fixture text');
  const file = join(dir, `${name}.html`);
  writeFileSync(file, html);
  return 'file://' + file;
};

const failures = [];
const check = (ok, what) => { console.log(`${ok ? 'ok  ' : 'FAIL'} ${what}`); if (!ok) failures.push(what); };
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || '/usr/bin/chromium' });

for (const [name, data] of Object.entries(forms)) {
  const url = fill(name, data);
  const twoParts = Boolean(data.part1);
  for (const scheme of ['light', 'dark']) {
    const tag = `${name} ${scheme}`;
    const page = await browser.newPage({ viewport: { width: 820, height: 1000 }, colorScheme: scheme });
    const errors = [], network = [];
    page.on('pageerror', e => errors.push(String(e)));
    page.on('request', r => { if (!r.url().startsWith('file:')) network.push(r.url()); });
    await page.goto(url);

    check((await page.locator('[data-kind]').textContent()) === (data.kind === 'code' ? 'code quiz' : 'spec quiz'), `${tag}: the badge names the quiz`);
    check((await page.locator('#part-1').isVisible()) === twoParts, `${tag}: Part 1 ${twoParts ? 'shown' : 'hidden'}`);
    check((await page.locator('#part-2-title').isVisible()) === twoParts, `${tag}: the Part 2 heading ${twoParts ? 'shown' : 'hidden'}`);
    const note = twoParts ? (await page.locator('[data-part1-note]').textContent()) : '';
    const link = await page.locator('[data-part1-note] a[href="#part-2"]').count();
    if (data.part1?.origin === 'carried') {
      check(note.includes('Author: you can skip this part if you took the spec quiz before code was generated.'), `${tag}: the skip note`);
      check(link === 1, `${tag}: a link to Part 2`);
    } else if (data.part1?.origin === 'regenerated') {
      check(note.includes('The spec changed after the spec quiz'), `${tag}: the spec-changed note`);
      check(!note.includes('skip') && link === 0, `${tag}: no skip offer and no jump link`);
    }
    const done = await page.locator('[data-done]').textContent();
    check(done.includes('tick the box') && done.includes('the-loop quiz-taken') === (data.kind === 'code'), `${tag}: the closing lines fit the quiz`);

    check(await page.locator('.feedback').count() === 0, `${tag}: no feedback before a selection`);
    check(await page.locator('[aria-label*="correct" i], .correct, [data-answer]').count() === 0, `${tag}: no answer leaked in markup`);
    check(await page.locator('input[type=radio]').count() === (twoParts ? 18 : 9), `${tag}: every option rendered`);
    await page.locator('input[name="part2-q0"]').nth(0).check();
    await page.locator('input[name="part2-q1"]').nth(1).check();
    check(await page.locator('.feedback').count() === 2, `${tag}: feedback after selecting`);
    check(await page.locator('.feedback.ok').count() === 1 && await page.locator('.feedback.no').count() === 1, `${tag}: one right, one wrong`);
    check((await page.locator('[data-progress="part2"]').textContent()).trim() === '2 of 3 answered', `${tag}: progress line`);
    check(await page.getByText('<script>window.__pwned', { exact: false }).count() >= 3, `${tag}: hostile strings rendered as text`);
    check(await page.locator('img').count() === 0, `${tag}: no element created from a string`);
    check(await page.evaluate(() => window.__pwned !== true), `${tag}: hostile strings never executed`);

    // Keyboard: Tab from the top reaches the Part 2 link (when there is one),
    // then a radio; Space selects it.
    await page.goto(url);
    let reachedLink = false, reachedRadio = false;
    for (let i = 0; i < 6 && !reachedRadio; i += 1) {
      await page.keyboard.press('Tab');
      const what = await page.evaluate(() => {
        const a = document.activeElement;
        return a ? `${a.tagName}:${a.getAttribute('href') || a.getAttribute('type') || ''}` : '';
      });
      if (what === 'A:#part-2') reachedLink = true;
      if (what === 'INPUT:radio') reachedRadio = true;
    }
    check(reachedRadio, `${tag}: Tab reaches an option`);
    if (data.part1?.origin === 'carried') check(reachedLink, `${tag}: Tab reaches the Part 2 link first`);
    await page.keyboard.press('Space');
    check(await page.locator('.feedback').count() === 1, `${tag}: Space answers the focused option`);

    await page.screenshot({ path: join(out, `${name}-${scheme}.png`), fullPage: true });
    await page.addScriptTag({ content: axeSource });
    const axe = await page.evaluate(async () => (await window.axe.run(document)).violations.map(v => ({ id: v.id, impact: v.impact, nodes: v.nodes.length })));
    console.log(`${tag}: axe violations ${JSON.stringify(axe)}`);
    check(!axe.some(v => v.impact === 'serious' || v.impact === 'critical'), `${tag}: no serious/critical axe violations`);
    check(errors.length === 0, `${tag}: no page errors ${JSON.stringify(errors)}`);
    check(network.length === 0, `${tag}: no network requests ${JSON.stringify(network)}`);
    await page.close();
  }
}

// Data the engine does not expect (self-review round 2): it must degrade, not lie.
{
  const odd = await browser.newPage({ viewport: { width: 820, height: 900 } });
  const errors = [];
  odd.on('pageerror', e => errors.push(String(e)));
  // Part 1 with no origin: the author is not offered the skip.
  await odd.goto(fill('odd-origin', { kind: 'code', part1: { questions: three }, part2: { questions: three } }));
  const note = await odd.locator('[data-part1-note]').textContent();
  check(!note.includes('skip') && await odd.locator('[data-part1-note] a').count() === 0, 'odd: a Part 1 without an origin offers no skip');
  // An answer out of range, missing options, a missing question: left out and counted.
  const bad = [question(1), { ...question(2), answer: 7 }, { q: 'no options', answer: 0 }, { options: ['a', 'b'], answer: 0 }];
  await odd.goto(fill('odd-questions', { kind: 'spec', questions: bad }));
  check(await odd.locator('.q').count() === 1, 'odd: only the usable question is shown');
  check((await odd.locator('main').textContent()).includes('3 question(s) could not be loaded'), 'odd: the dropped questions are counted');
  check(!(await odd.locator('main').textContent()).includes('undefined'), 'odd: nothing prints as undefined');
  // Part 1 with an empty Part 2: one part, no "0 of 0", no jump to nowhere.
  await odd.goto(fill('odd-empty-part2', { kind: 'code', part1: { origin: 'carried', questions: three }, part2: { questions: [] } }));
  check(!(await odd.locator('#part-2').isVisible()), 'odd: an empty Part 2 is not shown');
  check(await odd.locator('[data-part1-note] a').count() === 0, 'odd: no link to an empty Part 2');
  check(!(await odd.locator('main').textContent()).includes('0 of 0'), 'odd: no "0 of 0 answered"');
  // No questions at all, and a block that is not an object: the page still loads.
  await odd.goto(fill('odd-none', { kind: 'spec' }));
  await odd.goto(fill('odd-array', []));
  check(errors.length === 0, `odd: no page errors ${JSON.stringify(errors)}`);
  await odd.close();
}

const carried = fill('mobile', forms['code-quiz-carried']);
const mobile = await browser.newPage({ viewport: { width: 375, height: 800 } });
await mobile.goto(carried);
check(!(await mobile.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)), 'mobile: no horizontal scroll at 375 px');
await mobile.screenshot({ path: join(out, 'code-quiz-carried-mobile.png'), fullPage: true });

// The flow, frame by frame, for the GIF (assembled with ffmpeg by the caller):
// open, answer wrong, answer right, jump to Part 2.
const flow = await browser.newPage({ viewport: { width: 820, height: 760 } });
await flow.goto(carried);
const frames = [];
const shot = async () => { const f = join(out, `flow-${frames.length}.png`); await flow.screenshot({ path: f }); frames.push(f); };
await shot();
await flow.locator('input[name="part1-q0"]').nth(1).check(); await shot();
await flow.locator('input[name="part1-q0"]').nth(0).check(); await shot();
await flow.click('[data-part1-note] a[href="#part-2"]'); await flow.waitForTimeout(100); await shot();
console.log('flow frames', frames.length);
await browser.close();
if (failures.length) { console.log(`\n${failures.length} check(s) failed`); process.exit(1); }
console.log('\nall checks passed');
