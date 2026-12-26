// The client and the page logic against the real server (server/server.py), started here on a
// free local port with a token generated for this run. Needs python3; skipped without it.
// Only the server process this file starts is stopped.
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { createServer } from 'node:net';
import { mkdtempSync, readFileSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { createPrompterClient } from '../lib/client.js';
import { STORAGE_KEY } from '../lib/config.js';
import { paginate } from '../lib/paginate.js';

const REPO = fileURLToPath(new URL('../../../', import.meta.url));
const hasPython = spawnSync('python3', ['--version']).status === 0;
const skip = hasPython ? false : 'python3 not found';

const token = randomBytes(24).toString('hex'); // lives only in this process
const auth = { Authorization: `Bearer ${token}` };
let port = 0;
let base = '';
let server = null;
let scratch = '';

function freePort() {
  return new Promise((resolve, reject) => {
    const probe = createServer();
    probe.once('error', reject);
    probe.listen(0, '127.0.0.1', () => {
      const { port: p } = probe.address();
      probe.close(() => resolve(p));
    });
  });
}

async function startServer({ shoot = join(REPO, 'core/sample-shoot.json'), env = {} } = {}) {
  const child = spawn('python3', [join(REPO, 'server/server.py'), shoot], {
    // PYTHONDONTWRITEBYTECODE: leave no __pycache__ behind in core/.
    env: { ...process.env, PROMPTER_TOKEN: token, PROMPTER_PORT: String(port), PROMPTER_HOST: '127.0.0.1', PYTHONDONTWRITEBYTECODE: '1', ...env },
    stdio: 'ignore',
  });
  for (let i = 0; i < 100; i++) {
    try {
      if ((await fetch(`${base}/state`, { headers: auth })).ok) return child;
    } catch {}
    await sleep(50);
  }
  child.kill();
  throw new Error('server did not start');
}

function stopServer(child) {
  return new Promise((resolve) => {
    if (!child || child.exitCode !== null) return resolve();
    child.once('exit', resolve);
    child.kill('SIGTERM');
  });
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function until(check, what, ms = 5000) {
  const deadline = Date.now() + ms;
  while (Date.now() < deadline) {
    if (check()) return;
    await sleep(20);
  }
  assert.fail(`timed out waiting for: ${what}`);
}

const command = (name) => fetch(`${base}/cmd/${name}`, { method: 'POST', headers: auth });
// Back to the first section of the first video (`first` alone only rewinds the current video).
async function rewind() {
  await command('prev_video');
  await command('prev_video');
  await command('first');
}

function listen(extra = {}) {
  const labels = [];
  const statuses = [];
  const client = createPrompterClient({
    baseUrl: base, token,
    onState: (s) => labels.push(`${s.video.index}:${s.section.label}:r${s.repeats}`),
    onStatus: (s) => statuses.push(s),
    ...extra,
  });
  return { client, labels, statuses };
}

before(async () => {
  if (skip) return;
  port = await freePort();
  base = `http://127.0.0.1:${port}`;
  server = await startServer();
  scratch = mkdtempSync(join(tmpdir(), 'prompter-page-'));
});

after(async () => {
  await stopServer(server);
  if (scratch) rmSync(scratch, { recursive: true, force: true });
});

test('fetch transport: gets the state on connect and after every command', { skip }, async (t) => {
  await rewind();
  const { client, labels, statuses } = listen();
  t.after(() => client.stop());
  client.start();
  await until(() => labels.length === 1, 'first state');
  assert.deepEqual(labels, ['1:Hook 1:r0']);
  await command('next'); // as the watch would
  await until(() => labels.length === 2, 'state after next');
  await client.send('repeat'); // as a tap on the glasses would
  await until(() => labels.includes('1:Hook 2:r1'), 'state after repeat');
  assert.deepEqual(statuses, ['connecting', 'live']);
  client.stop();
});

test('a wrong token is reported and not retried', { skip }, async () => {
  const { client, labels, statuses } = listen({ token: 'w'.repeat(32), backoffMs: [50] });
  client.start();
  await until(() => statuses.includes('unauthorized'), 'unauthorized');
  await sleep(200);
  assert.deepEqual(statuses, ['connecting', 'unauthorized']);
  assert.deepEqual(labels, []);
  await assert.rejects(client.send('next'), (e) => e.status === 401);
});

test('poll transport: sees a change made by another client', { skip }, async (t) => {
  await rewind();
  const { client, labels } = listen({ transport: 'poll', pollMs: 50 });
  t.after(() => client.stop());
  client.start();
  await until(() => labels.length === 1, 'first state');
  await sleep(200);
  assert.deepEqual(labels, ['1:Hook 1:r0']); // unchanged state is not delivered again
  await command('next_video');
  await until(() => labels.length === 2, 'state after next_video');
  assert.equal(labels[1], '2:Hook 1:r0');
  client.stop();
});

test('page logic: launch parameters -> text on screen -> gestures move the prompter', { skip }, async (t) => {
  await rewind();
  // The page's <script setup>, with the two things Node lacks swapped in: the `wx` module and
  // the relative import paths. Nothing else is changed.
  const ink = readFileSync(new URL('../pages/index/index.ink', import.meta.url), 'utf8');
  const script = ink.match(/<script setup>([\s\S]*?)<\/script>/)[1]
    .replace("import wx from 'wx';", 'const wx = globalThis.wx;')
    .replaceAll("'../../lib/", `'${pathToFileURL(join(REPO, 'glasses/rokid-aiui/lib')).href}/`);
  const file = join(scratch, 'page.mjs');
  writeFileSync(file, script);

  const stored = new Map();
  globalThis.wx = { createEventSource() { throw new Error('not used by the fetch transport'); } };
  globalThis.window = { innerWidth: 480, innerHeight: 352 };
  globalThis.localStorage = { getItem: (k) => stored.get(k) ?? null, setItem: (k, v) => stored.set(k, v) };

  const definition = (await import(pathToFileURL(file).href)).default;
  const page = { ...definition, data: { ...definition.data }, setData(patch) { Object.assign(this.data, patch); } };
  t.after(() => page.onUnload());
  const key = (code) => {
    let prevented = false;
    page.onKeyDown({ code });
    page.onKeyUp({ code, preventDefault() { prevented = true; } });
    return prevented;
  };
  const text = () => page.data.lines.map((l) => l.t).join(' ');

  page.onLoad({ url: `${base}/`, token });
  assert.equal(page.data.view, 'setup');
  page.onShow();
  await until(() => page.data.view === 'prompt', 'first render');
  assert.equal(page.data.label, 'Hook 1');
  assert.equal(page.data.position, '1/5 · video 1/2');
  assert.equal(text(), 'This is the dish nobody orders, and it is the best one we make.');
  assert.ok(page.data.lines.length <= 8 && page.data.lines.every((l) => l.t.length <= 28));
  assert.equal(page.data.pageInfo, '');
  assert.equal(page.data.status, '');
  assert.equal(JSON.parse(stored.get(STORAGE_KEY)).url, base); // remembered for the next launch

  assert.equal(key('ArrowDown'), true); // swipe: system scroll cancelled, next section requested
  await until(() => page.data.label === 'Hook 2', 'Hook 2');
  await sleep(350); // past the swipe debounce
  key('ArrowUp');
  await until(() => page.data.label === 'Hook 1', 'back to Hook 1');
  key('Enter');
  const state = async () => (await fetch(`${base}/state`, { headers: auth })).json();
  await until(() => page.sectionKey === '1/1/1', 'repeat counted');
  assert.equal((await state()).repeats, 1);
  assert.equal(key('Backspace'), false); // left to the system: closes the agent

  // A change made elsewhere (the watch) shows up without any input on the glasses.
  await command('next_video');
  await until(() => page.data.position === '1/3 · video 2/2', 'other video');

  await command('next'); // Body of video 2
  await until(() => page.data.label === 'Body', 'Body');

  page.onHide();
  await rewind();
  await sleep(150);
  assert.equal(page.data.label, 'Body'); // hidden page is not listening
  page.onShow();
  await until(() => page.data.label === 'Hook 1', 'state after coming back');
});

test('page logic: without settings it asks for them and opens no connection', { skip }, async () => {
  const ink = readFileSync(new URL('../pages/index/index.ink', import.meta.url), 'utf8');
  const script = ink.match(/<script setup>([\s\S]*?)<\/script>/)[1]
    .replace("import wx from 'wx';", 'const wx = globalThis.wx;')
    .replaceAll("'../../lib/", `'${pathToFileURL(join(REPO, 'glasses/rokid-aiui/lib')).href}/`);
  const file = join(scratch, 'page-empty.mjs');
  writeFileSync(file, script);
  globalThis.localStorage = { getItem: () => null, setItem: () => {} };
  globalThis.window = {};
  const definition = (await import(pathToFileURL(file).href)).default;
  const page = { ...definition, data: { ...definition.data }, setData(patch) { Object.assign(this.data, patch); } };
  page.onLoad({});
  page.onShow();
  page.onKeyDown({ code: 'Enter' });
  page.onHide();
  assert.equal(page.data.view, 'setup');
  assert.match(page.data.message, /Not set up/);
  assert.equal(page.client, null);
  assert.deepEqual({ cols: page.grid.cols, rows: page.grid.rows, measured: page.grid.measured }, { cols: 28, rows: 8, measured: false });
});

test('reconnects by itself after the server goes away and comes back', { skip }, async (t) => {
  await rewind();
  const { client, labels, statuses } = listen({ backoffMs: [100, 200] });
  t.after(() => client.stop());
  client.start();
  await until(() => labels.length === 1, 'first state');
  await stopServer(server);
  await until(() => statuses.includes('retrying'), 'retrying');
  await sleep(400); // a few failed attempts while it is down
  server = await startServer();
  await until(() => labels.length === 2, 'state after restart', 8000);
  assert.equal(statuses.at(-1), 'live');
  assert.equal(labels[1], '1:Hook 1:r0'); // a fresh server starts at the first section
  client.stop();
});

test('the server heartbeat (every 15 s) keeps an idle connection open and is not drawn twice', { skip }, async (t) => {
  const { client, labels, statuses } = listen({ watchdogMs: 17000 });
  t.after(() => client.stop());
  client.start();
  await until(() => labels.length === 1, 'first state');
  await sleep(19000); // longer than the watchdog: only a heartbeat can have re-armed it
  assert.deepEqual(statuses, ['connecting', 'live']);
  assert.equal(labels.length, 1); // the repeated state did not reach onState
  await command('next');
  await until(() => labels.length === 2, 'state after 19 s idle');
  client.stop();
});

// ---- pages: the server cuts them, the watch and the glasses walk the same ones ----------------

const TRICKY = {
  client: 'demo', date: '2027-01-12',
  videos: [
    { title: 'Pages', sections: [
      { kind: 'hook', label: 'Hook', text: 'Short.' },
      { kind: 'body', label: 'Body', text: 'Uno.\nDos.\nTres.\nCuatro.\nCinco.' },
      { kind: 'cta', label: 'CTA', text: '\u00bfQu\u00e9 pas\u00f3 aqu\u00ed? Se\u00f1or, cafe\u0301 cafe\u0301 \u4f60\u597d\u4e16\u754c supercalifragilistic\n\nend  of   it' },
    ] },
    { title: 'Last', sections: [{ kind: 'hook', label: 'Hook', text: 'The end.' }] },
  ],
};
const GRID = { cols: 12, rows: 2 };

test('pages: watch and glasses walk the same pages, and a reconnect lands on the same one', { skip }, async (t) => {
  await stopServer(server);
  const shoot = join(scratch, 'tricky-shoot.json');
  writeFileSync(shoot, JSON.stringify(TRICKY));
  server = await startServer({ shoot, env: { PROMPTER_PAGE_COLS: String(GRID.cols), PROMPTER_PAGE_ROWS: String(GRID.rows) } });
  const state = async () => (await fetch(`${base}/state`, { headers: auth })).json();
  const post = async (name) => (await command(name)).json();
  const at = (s) => `${s.video.index}:${s.section.label}:${s.page.index}/${s.page.of}`;

  // The whole script, page by page, as the watch's Next button would walk it.
  const walked = [];
  let s = await state();
  for (let i = 0; i < 50; i++) {
    walked.push(s);
    if (s.at_end) break;
    s = await post('next');
  }
  assert.equal(walked.at(-1).at_end, true);
  assert.equal(walked.filter((w) => w.at_end).length, 1); // only the very last page
  assert.deepEqual(walked.slice(0, 5).map(at), ['1:Hook:1/1', '1:Body:1/3', '1:Body:2/3', '1:Body:3/3', '1:CTA:1/4']);
  assert.equal(at(await post('next')), at(walked.at(-1))); // no wrap

  // The Python pager cuts exactly what the JavaScript reference cuts, accents and CJK included.
  for (const w of walked) {
    const reference = paginate(w.section.text, GRID);
    assert.equal(w.page.of, reference.length, w.section.label);
    assert.deepEqual(w.page.lines, reference[w.page.index - 1], at(w));
  }

  // `back` enters a section on its last page; `repeat`, `first` and a video change on its first.
  await post('prev_video'); await post('first');
  for (let i = 0; i < 4; i++) await post('next'); // CTA 1/4
  assert.equal(at(await post('back')), '1:Body:3/3');
  assert.equal(at(await post('repeat')), '1:Body:1/3');
  await post('next');
  assert.equal(at(await post('next_video')), '2:Hook:1/1');
  assert.equal(at(await post('back')), '1:CTA:4/4');
  assert.equal(at(await post('first')), '1:Hook:1/1');

  // The glasses draw the server's page; a temple swipe and the watch move the same cursor.
  const seen = [];
  const { client } = listen({ onState: (st) => seen.push(`${at(st)}|${st.page.lines.join('/')}`), backoffMs: [100] });
  t.after(() => client.stop());
  client.start();
  await until(() => seen.length === 1, 'first page');
  await client.send('next'); // swipe on the glasses
  await command('next'); // Next on the watch
  await until(() => seen.length === 3, 'two page turns');
  assert.deepEqual(seen, ['1:Hook:1/1|Short.', '1:Body:1/3|Uno./Dos.', '1:Body:2/3|Tres./Cuatro.']);

  // The link drops mid-section (page hidden, display asleep): coming back shows the exact page.
  client.stop();
  client.start();
  await until(() => seen.length === 4, 'state after reconnect');
  assert.equal(seen[3], '1:Body:2/3|Tres./Cuatro.');
  client.stop();
});
