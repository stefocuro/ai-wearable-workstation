// Connection logic with fake network and fake timers (no server needed).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createPrompterClient, BACKOFF_MS, WATCHDOG_MS } from '../lib/client.js';

const TOKEN = 'x'.repeat(16); // placeholder, not a real token
const STATE = (label) => ({
  client: 'demo', date: '2027-01-12', repeats: 0, at_end: false,
  video: { index: 1, of: 1, title: 't' },
  section: { index: 1, of: 2, kind: 'hook', label, text: 'Some text.' },
  page: { index: 1, of: 1, lines: ['Some text.'] },
});
const frame = (state) => new TextEncoder().encode(`event: state\ndata: ${JSON.stringify(state)}\n\n`);
const tick = () => new Promise((resolve) => setImmediate(resolve));

function fakeTimers() {
  let id = 0;
  const pending = new Map();
  return {
    setTimeout: (fn, ms) => { pending.set(++id, { fn, ms }); return id; },
    clearTimeout: (handle) => { pending.delete(handle); },
    delays: () => [...pending.values()].map((t) => t.ms),
    /** Runs the pending timer with this delay. */
    fire(ms) {
      for (const [handle, t] of pending) {
        if (t.ms === ms) { pending.delete(handle); t.fn(); return; }
      }
      throw new Error(`no timer of ${ms} ms; pending: ${this.delays()}`);
    },
  };
}

// A fetch whose streams the test feeds by hand.
function fakeNet() {
  const calls = [];
  const streams = [];
  const fetch = async (url, init = {}) => {
    calls.push({ url, init });
    const script = fetch.next.shift() || { status: 200 };
    if (script.error) throw new Error(script.error);
    if (script.status !== 200) return { status: script.status, ok: false, body: null, json: async () => ({}) };
    const queue = [];
    let wake = null;
    const stream = {
      push(bytes) { queue.push({ value: bytes, done: false }); wake?.(); },
      end() { queue.push({ value: undefined, done: true }); wake?.(); },
      aborted: false,
    };
    init.signal?.addEventListener('abort', () => { stream.aborted = true; queue.push({ abort: true }); wake?.(); });
    streams.push(stream);
    return {
      status: 200, ok: true,
      body: { getReader: () => ({
        async read() {
          while (!queue.length) await new Promise((resolve) => { wake = resolve; });
          const item = queue.shift();
          if (item.abort) throw new Error('aborted');
          return item;
        },
      }) },
    };
  };
  fetch.next = [];
  return { fetch, calls, streams };
}

function harness(extra = {}) {
  const timers = fakeTimers();
  const net = fakeNet();
  const states = [];
  const statuses = [];
  const client = createPrompterClient({
    baseUrl: 'http://prompter.test:8765', token: TOKEN,
    onState: (s) => states.push(s.section.label),
    onStatus: (s) => statuses.push(s),
    deps: { fetch: net.fetch, setTimeout: timers.setTimeout, clearTimeout: timers.clearTimeout },
    ...extra,
  });
  return { client, timers, net, states, statuses };
}

test('fetch transport: sends the bearer token to /events and delivers states in order', async () => {
  const { client, net, states, statuses } = harness();
  client.start();
  await tick();
  assert.equal(net.calls[0].url, 'http://prompter.test:8765/events');
  assert.equal(net.calls[0].init.headers.Authorization, `Bearer ${TOKEN}`);
  const bytes = frame(STATE('Hook 1'));
  net.streams[0].push(bytes.slice(0, 20)); // an event split across two reads
  await tick();
  assert.deepEqual(states, []);
  net.streams[0].push(bytes.slice(20));
  net.streams[0].push(frame(STATE('Hook 2')));
  await tick(); await tick();
  assert.deepEqual(states, ['Hook 1', 'Hook 2']);
  assert.deepEqual(statuses, ['connecting', 'live']);
  client.stop();
  assert.equal(net.streams[0].aborted, true);
});

test('fetch transport: retries with growing delays and starts over after a state arrives', async () => {
  const { client, timers, net, states, statuses } = harness();
  net.fetch.next = [{ error: 'offline' }, { status: 503 }, { status: 200 }];
  client.start();
  await tick();
  assert.deepEqual(timers.delays().filter((ms) => ms !== WATCHDOG_MS), [BACKOFF_MS[0]]);
  timers.fire(BACKOFF_MS[0]);
  await tick();
  assert.deepEqual(timers.delays().filter((ms) => ms !== WATCHDOG_MS), [BACKOFF_MS[1]]);
  timers.fire(BACKOFF_MS[1]);
  await tick();
  net.streams[0].push(frame(STATE('Body')));
  await tick();
  assert.deepEqual(states, ['Body']);
  net.streams[0].end(); // server went away
  await tick();
  assert.deepEqual(timers.delays().filter((ms) => ms !== WATCHDOG_MS), [BACKOFF_MS[0]]);
  assert.deepEqual(statuses, ['connecting', 'retrying', 'connecting', 'retrying', 'connecting', 'live', 'retrying']);
  client.stop();
  assert.deepEqual(timers.delays(), []);
});

test('fetch transport: the delay stops growing at the last step', async () => {
  const { client, timers, net } = harness();
  net.fetch.next = Array.from({ length: BACKOFF_MS.length + 3 }, () => ({ error: 'offline' }));
  client.start();
  const seen = [];
  for (let i = 0; i < BACKOFF_MS.length + 2; i++) {
    await tick();
    const [delay] = timers.delays().filter((ms) => ms !== WATCHDOG_MS);
    seen.push(delay);
    timers.fire(delay);
  }
  assert.deepEqual(seen, [...BACKOFF_MS, BACKOFF_MS.at(-1), BACKOFF_MS.at(-1)]);
  client.stop();
});

test('fetch transport: 401 stops for good instead of retrying', async () => {
  const { client, timers, net, statuses } = harness();
  net.fetch.next = [{ status: 401 }];
  client.start();
  await tick();
  assert.deepEqual(statuses, ['connecting', 'unauthorized']);
  assert.deepEqual(timers.delays(), []);
  assert.equal(client.running, false);
  assert.equal(net.calls.length, 1);
});

test('fetch transport: a silent connection is dropped by the watchdog exactly once', async () => {
  const { client, timers, net, states, statuses } = harness();
  client.start();
  await tick();
  net.streams[0].push(frame(STATE('Hook 1')));
  net.streams[0].push(frame(STATE('Hook 1'))); // the server's heartbeat: the same state again
  await tick(); await tick();
  assert.deepEqual(states, ['Hook 1']); // shown once
  assert.deepEqual(timers.delays(), [WATCHDOG_MS]); // re-armed by the heartbeat, still one timer
  timers.fire(WATCHDOG_MS);
  await tick();
  assert.equal(net.streams[0].aborted, true);
  assert.deepEqual(timers.delays(), [BACKOFF_MS[0]]); // one retry, not two (abort + read error)
  assert.deepEqual(statuses, ['connecting', 'live', 'retrying']);
  client.stop();
});

test('nothing is delivered after stop(), and a late stream cannot revive the client', async () => {
  const { client, net, states, statuses } = harness();
  client.start();
  await tick();
  const stream = net.streams[0];
  client.stop();
  stream.push(frame(STATE('Late')));
  await tick();
  assert.deepEqual(states, []);
  assert.equal(statuses.at(-1), 'stopped');
});

test('ignores events that are not a prompter state', async () => {
  const { client, net, states } = harness();
  client.start();
  await tick();
  const enc = new TextEncoder();
  net.streams[0].push(enc.encode('event: other\ndata: {"section":{"label":"X","text":"y"},"video":{}}\n\n'));
  net.streams[0].push(enc.encode('event: state\ndata: not json\n\n'));
  net.streams[0].push(enc.encode('event: state\ndata: {"section": {"label": 5}}\n\n'));
  const { page, ...old } = STATE('No page'); // a state from before the protocol had `page`
  net.streams[0].push(frame(old));
  net.streams[0].push(frame(STATE('Real')));
  await tick(); await tick();
  assert.deepEqual(states, ['Real']);
  client.stop();
});

test('wx transport: passes the header, delivers messages, reconnects on error', async () => {
  const timers = fakeTimers();
  const tasks = [];
  const states = [];
  const statuses = [];
  const client = createPrompterClient({
    baseUrl: 'http://prompter.test:8765', token: TOKEN, transport: 'wx',
    onState: (s) => states.push(s.section.label),
    onStatus: (s) => statuses.push(s),
    deps: {
      setTimeout: timers.setTimeout, clearTimeout: timers.clearTimeout,
      fetch: async () => ({ ok: true, status: 200, json: async () => STATE('probe') }), // the 401 probe
      createEventSource(options) {
        const task = { options, closed: false, onOpen(f) { this.open = f; }, onMessage(f) { this.message = f; }, onError(f) { this.error = f; }, close() { this.closed = true; } };
        tasks.push(task);
        return task;
      },
    },
  });
  client.start();
  assert.deepEqual(tasks[0].options, {
    url: 'http://prompter.test:8765/events', method: 'GET',
    header: { Authorization: `Bearer ${TOKEN}`, Accept: 'text/event-stream' },
  });
  tasks[0].open();
  tasks[0].message({ data: JSON.stringify(STATE('Hook 1')), event: 'state', id: '' });
  tasks[0].error({ errMsg: 'reset' });
  tasks[0].error({ errMsg: 'reset again' }); // a second report from the same task is ignored
  assert.equal(tasks[0].closed, true);
  assert.deepEqual(timers.delays(), [BACKOFF_MS[0]]);
  timers.fire(BACKOFF_MS[0]);
  await tick();
  assert.equal(tasks.length, 2);
  tasks[0].message({ data: JSON.stringify(STATE('Stale')), event: 'state' }); // from the dead task
  tasks[1].message({ data: JSON.stringify(STATE('Hook 2')), event: 'state' });
  assert.deepEqual(states, ['Hook 1', 'Hook 2']);
  assert.deepEqual(statuses, ['connecting', 'live', 'retrying', 'connecting']);
  client.stop();
  assert.equal(tasks[1].closed, true);
});

test('send() rejects a command the protocol does not have, without touching the network', async () => {
  const { client, net } = harness();
  await assert.rejects(client.send('explode'), /unknown command/);
  assert.equal(net.calls.length, 0);
});

function wxHarness(fetch) {
  const timers = fakeTimers();
  const tasks = [];
  const states = [];
  const statuses = [];
  const client = createPrompterClient({
    baseUrl: 'http://prompter.test:8765', token: TOKEN, transport: 'wx',
    onState: (s) => states.push(s.section.label),
    onStatus: (s) => statuses.push(s),
    deps: {
      setTimeout: timers.setTimeout, clearTimeout: timers.clearTimeout, fetch,
      createEventSource() {
        const task = { closed: false, onOpen(f) { this.open = f; }, onMessage(f) { this.message = f; }, onError(f) { this.error = f; }, close() { this.closed = true; } };
        tasks.push(task);
        return task;
      },
    },
  });
  return { client, timers, tasks, states, statuses };
}

test('wx transport: a silent disconnect is recovered by the watchdog, and a 401 stops the retries', async () => {
  const probes = [];
  const answers = [{ ok: true, status: 200 }, { ok: false, status: 401 }];
  const fetch = async (url) => {
    probes.push(url);
    const answer = answers.shift();
    return { ...answer, json: async () => (answer.ok ? STATE('probe') : { error: 'unauthorized' }) };
  };
  const { client, timers, tasks, states, statuses } = wxHarness(fetch);
  client.start();
  assert.deepEqual(timers.delays(), [WATCHDOG_MS]); // armed before the stream even opens
  tasks[0].open();
  tasks[0].message({ data: JSON.stringify(STATE('Hook 1')), event: 'state' });
  assert.deepEqual(timers.delays(), [WATCHDOG_MS]);

  // The link dies without an error callback: nothing arrives, not even the heartbeat.
  timers.fire(WATCHDOG_MS);
  assert.equal(tasks[0].closed, true);
  assert.deepEqual(statuses, ['connecting', 'live', 'retrying']);
  timers.fire(BACKOFF_MS[0]);
  assert.equal(tasks.length, 2);

  // An error with a reachable server and a good token: keep retrying.
  tasks[1].error({ errMsg: 'reset' });
  await tick(); await tick();
  assert.equal(client.running, true);
  timers.fire(BACKOFF_MS[1]);
  assert.equal(tasks.length, 3);

  // An error and the server says 401: stop for good.
  tasks[2].error({ errMsg: 'failed' });
  await tick(); await tick();
  assert.equal(client.running, false);
  assert.equal(statuses.at(-1), 'unauthorized');
  assert.deepEqual(timers.delays(), []);
  assert.deepEqual(probes, ['http://prompter.test:8765/state', 'http://prompter.test:8765/state']);
  assert.deepEqual(states, ['Hook 1']);
});

test('a late POST answer cannot overwrite a newer state from the stream', async () => {
  // 1 -> 2 -> 3 -> 2: the stream shows state 3, then the slow answer to the command that
  // produced state 2 arrives. Only the stream draws, so the screen stays on 3.
  const timers = fakeTimers();
  const net = fakeNet();
  let answerPost;
  const fetch = (url, init = {}) => {
    if (init.method === 'POST') return new Promise((resolve) => { answerPost = resolve; });
    return net.fetch(url, init);
  };
  const states = [];
  const client = createPrompterClient({
    baseUrl: 'http://prompter.test:8765', token: TOKEN,
    onState: (s) => states.push(s.section.label),
    deps: { fetch, setTimeout: timers.setTimeout, clearTimeout: timers.clearTimeout },
  });
  client.start();
  await tick();
  net.streams[0].push(frame(STATE('1')));
  await tick();
  const sent = client.send('next');
  net.streams[0].push(frame(STATE('2')));
  net.streams[0].push(frame(STATE('3'))); // someone else (the watch) moved on meanwhile
  await tick(); await tick();
  answerPost({ ok: true, status: 200, json: async () => STATE('2') });
  assert.equal((await sent).section.label, '2'); // the caller still gets the answer
  await tick();
  assert.deepEqual(states, ['1', '2', '3']);
  client.stop();
});

test('poll transport: one request at a time, and a command triggers a poll right away', async () => {
  const timers = fakeTimers();
  const calls = [];
  const waiting = [];
  const fetch = (url, init = {}) => new Promise((resolve) => {
    calls.push(`${init.method} ${new URL(url).pathname}`);
    waiting.push((label) => resolve({ ok: true, status: 200, json: async () => STATE(label) }));
  });
  const states = [];
  const client = createPrompterClient({
    baseUrl: 'http://prompter.test:8765', token: TOKEN, transport: 'poll',
    onState: (s) => states.push(s.section.label),
    deps: { fetch, setTimeout: timers.setTimeout, clearTimeout: timers.clearTimeout },
  });
  client.start();
  await tick();
  waiting.shift()('1');
  await tick(); await tick();
  assert.deepEqual(timers.delays().length, 1); // waiting for the next tick
  const sent = client.send('next');
  await tick();
  waiting.shift()('2'); // the POST answer: not drawn
  await sent;
  await tick();
  assert.deepEqual(calls, ['GET /state', 'POST /cmd/next', 'GET /state']); // polled without waiting
  assert.deepEqual(timers.delays(), []);
  waiting.shift()('2');
  await tick(); await tick();
  assert.deepEqual(states, ['1', '2']);
  client.stop();
});
