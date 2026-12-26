// Connection to the teleprompter server (server/server.py, docs/protocol.md):
// listens for `state` events, reconnects when the link drops, and sends commands.
//
// Every platform API is injected through `deps`, so this file runs unchanged in Node
// (tests/client.test.mjs runs it against the real server) and on the glasses.
//
// Three transports, because nobody has run this on a device yet and it is not known
// which one survives the glasses -> phone -> tailnet path:
//   'fetch'  fetch() + response.body.getReader(), parsed by lib/sse.js   (default)
//   'wx'     wx.createEventSource() with a header
//   'poll'   GET /state every second (what the one device-tested project does:
//            https://github.com/flaibot/rokid-glasses-bots/blob/main/claude-bot/pages/index/index.ink, RUN_POLL_MS)

import { createSseParser } from './sse.js';

export const BACKOFF_MS = [1000, 2000, 4000, 8000, 10000];
// The server sends the current state again every 15 s; two missed ones mean the link is dead.
export const WATCHDOG_MS = 40000;
export const POLL_MS = 1000;
export const COMMAND_TIMEOUT_MS = 5000;

export const COMMANDS = ['next', 'back', 'repeat', 'first', 'next_video', 'prev_video'];

function isState(value) {
  return Boolean(
    value && typeof value === 'object' && value.section && value.video &&
    typeof value.section.label === 'string' && typeof value.section.text === 'string' &&
    value.page && Array.isArray(value.page.lines),
  );
}

/**
 * @param {object} options
 * @param {string} options.baseUrl   e.g. "http://100.x.y.z:8765" (no trailing slash)
 * @param {string} options.token     PROMPTER_TOKEN of the server
 * @param {'fetch'|'wx'|'poll'} [options.transport]
 * @param {(state: object) => void} options.onState
 * @param {(status: 'connecting'|'live'|'retrying'|'unauthorized'|'stopped', detail?: string) => void} [options.onStatus]
 * @param {object} [options.deps]    { fetch, setTimeout, clearTimeout, createEventSource, TextDecoder, AbortController }
 */
export function createPrompterClient(options) {
  const { baseUrl, token, onState } = options;
  const transport = options.transport || 'fetch';
  const onStatus = options.onStatus || (() => {});
  const deps = {
    fetch: globalThis.fetch,
    setTimeout: globalThis.setTimeout,
    clearTimeout: globalThis.clearTimeout,
    TextDecoder: globalThis.TextDecoder,
    AbortController: globalThis.AbortController,
    createEventSource: null,
    ...(options.deps || {}),
  };
  const backoff = options.backoffMs || BACKOFF_MS;
  const watchdogMs = options.watchdogMs || WATCHDOG_MS;
  const pollMs = options.pollMs || POLL_MS;
  const authHeader = `Bearer ${token}`;

  let running = false;
  let generation = 0; // bumped on every (re)connect and on stop; stale callbacks compare and bail out
  let attempt = 0;
  let closeCurrent = null;
  let retryTimer = null;
  let watchdogTimer = null;
  let lastDelivered = ''; // the server repeats the state as a heartbeat; only changes reach onState
  let epoch = 0; // bumped by start() and stop(): tells a late answer that the user has moved on
  let pollNow = null;

  // The glasses' runtime throws on clearTimeout(null) (reported by flaibot/rokid-glasses-bots, README "Developing").
  function clear(timer) {
    if (timer) deps.clearTimeout(timer);
  }

  function deliver(raw, gen) {
    if (gen !== generation) return;
    let state = raw;
    if (typeof raw === 'string') {
      try {
        state = JSON.parse(raw);
      } catch {
        return;
      }
    }
    if (!isState(state)) return;
    attempt = 0; // a real state arrived: the next drop starts the backoff from the beginning
    const text = JSON.stringify(state);
    if (text === lastDelivered) return;
    lastDelivered = text;
    onState(state);
  }

  function dropped(gen, detail) {
    if (gen !== generation || !running) return;
    generation += 1; // this connection is over: a second failure report from it is ignored
    clear(watchdogTimer);
    watchdogTimer = null;
    try {
      closeCurrent?.();
    } catch {}
    closeCurrent = null;
    const delay = backoff[Math.min(attempt, backoff.length - 1)];
    attempt += 1;
    onStatus('retrying', detail);
    retryTimer = deps.setTimeout(() => {
      retryTimer = null;
      connect();
    }, delay);
  }

  function unauthorized(gen) {
    if (gen !== generation) return;
    // A wrong token will not fix itself: stop instead of hammering the server.
    stop('unauthorized');
  }

  function armWatchdog(gen, abort) {
    clear(watchdogTimer);
    watchdogTimer = deps.setTimeout(() => {
      watchdogTimer = null;
      abort();
      dropped(gen, 'no data from server');
    }, watchdogMs);
  }

  // --- transport: fetch + stream -------------------------------------------------------
  // fetch(url, { headers, signal }) and response.body.getReader() with TextDecoder:
  // https://github.com/yodaos-project/AIUI/blob/main/documentation/3-api/network/https.en-US.md
  // AbortController: https://github.com/yodaos-project/AIUI/blob/main/documentation/3-api/network/abort.en-US.md
  async function runFetch(gen) {
    const controller = new deps.AbortController();
    closeCurrent = () => controller.abort();
    armWatchdog(gen, () => controller.abort());
    let response;
    try {
      response = await deps.fetch(`${baseUrl}/events`, {
        method: 'GET',
        headers: { Authorization: authHeader, Accept: 'text/event-stream' },
        signal: controller.signal,
      });
    } catch (error) {
      return dropped(gen, String(error?.message || error));
    }
    if (gen !== generation) return controller.abort();
    if (response.status === 401) return unauthorized(gen);
    if (!response.ok || !response.body) return dropped(gen, `HTTP ${response.status}`);
    onStatus('live');

    const parser = createSseParser({
      onEvent: (event) => {
        if (event.event === 'state') deliver(event.data, gen);
      },
    });
    const decoder = new deps.TextDecoder('utf-8');
    const reader = response.body.getReader();
    try {
      for (;;) {
        const { value, done } = await reader.read();
        if (gen !== generation) return;
        if (done) return dropped(gen, 'stream ended');
        armWatchdog(gen, () => controller.abort()); // any bytes: the heartbeat is the state again
        parser.feed(decoder.decode(value, { stream: true }));
      }
    } catch (error) {
      return dropped(gen, String(error?.message || error));
    }
  }

  // --- transport: wx.createEventSource -------------------------------------------------
  // wx.createEventSource({ url, method, header }) -> EventSourceTask { onOpen, onMessage, onError, close };
  // onMessage receives { data, event, id }; reconnection is left to the application:
  // https://github.com/yodaos-project/AIUI/blob/main/documentation/3-api/network/event-source.en-US.md
  // Official sample: https://github.com/yodaos-project/AIUI/blob/main/samples/capabilities/pages/network_sse/index.ink
  function runWx(gen) {
    if (!deps.createEventSource) return stop('stopped', 'wx transport needs deps.createEventSource');
    const task = deps.createEventSource({
      url: `${baseUrl}/events`,
      method: 'GET',
      header: { Authorization: authHeader, Accept: 'text/event-stream' },
    });
    const close = () => task.close();
    closeCurrent = close;
    // The server's heartbeat is an ordinary `state` event, so silence here means a dead link on
    // this transport too. TODO(unverified): that named events reach onMessage at all; if they do
    // not, this transport shows nothing and reconnects every WATCHDOG_MS: use 'fetch' or 'poll'.
    armWatchdog(gen, close);
    task.onOpen(() => {
      if (gen !== generation) return;
      onStatus('live');
      armWatchdog(gen, close);
    });
    task.onMessage((message) => {
      if (gen !== generation) return;
      armWatchdog(gen, close);
      // TODO(unverified): the doc does not say whether `event` is "state" for a named event.
      // Accept anything that parses as a state.
      if (!message || (message.event && message.event !== 'state' && message.event !== 'message')) return;
      deliver(message.data, gen);
    });
    task.onError((error) => {
      if (gen !== generation) return;
      dropped(gen, String(error?.errMsg || 'stream error'));
      // TODO(unverified): how an HTTP 401 looks here is not documented ({ errMsg } only). Ask the
      // server over plain fetch instead: a wrong token stops the client, anything else keeps retrying.
      const mine = epoch;
      request('GET', '/state').catch((probe) => {
        if (probe?.status === 401 && mine === epoch && running) stop('unauthorized');
      });
    });
  }

  // --- transport: polling --------------------------------------------------------------
  // fetch(): https://github.com/yodaos-project/AIUI/blob/main/documentation/3-api/network/https.en-US.md
  async function runPoll(gen) {
    let stopped = false;
    let timer = null;
    let busy = false;
    let again = false;
    closeCurrent = () => {
      stopped = true;
      clear(timer);
      timer = null;
    };
    // One request at a time, so answers cannot arrive out of order.
    const tick = async () => {
      if (stopped || gen !== generation) return;
      busy = true;
      again = false;
      try {
        const body = await request('GET', '/state');
        if (stopped || gen !== generation) return;
        onStatus('live');
        deliver(body, gen);
      } catch (error) {
        if (error.status === 401) return unauthorized(gen);
        return dropped(gen, String(error?.message || error));
      } finally {
        busy = false;
      }
      if (again) return tick();
      timer = deps.setTimeout(tick, pollMs);
    };
    // After a command: do not wait for the next tick to show its effect.
    pollNow = () => {
      if (stopped || gen !== generation) return;
      if (busy) {
        again = true;
        return;
      }
      clear(timer);
      timer = null;
      tick();
    };
    tick();
  }

  function connect() {
    if (!running) return;
    generation += 1;
    lastDelivered = ''; // the first state of a new connection is always shown
    pollNow = null;
    onStatus('connecting');
    if (transport === 'wx') runWx(generation);
    else if (transport === 'poll') runPoll(generation);
    else runFetch(generation);
  }

  function teardown() {
    generation += 1;
    clear(retryTimer);
    clear(watchdogTimer);
    retryTimer = null;
    watchdogTimer = null;
    try {
      closeCurrent?.();
    } catch {}
    closeCurrent = null;
  }

  function stop(status = 'stopped', detail) {
    const wasRunning = running;
    running = false;
    epoch += 1;
    teardown();
    if (wasRunning || status !== 'stopped') onStatus(status, detail);
  }

  // AbortSignal.timeout(): https://github.com/yodaos-project/AIUI/blob/main/documentation/3-api/network/abort.en-US.md
  async function request(method, path) {
    const response = await deps.fetch(`${baseUrl}${path}`, {
      method,
      headers: { Authorization: authHeader },
      signal: AbortSignal.timeout(COMMAND_TIMEOUT_MS),
    });
    let body = null;
    try {
      body = await response.json();
    } catch {}
    if (!response.ok) {
      const error = new Error(body?.error || `HTTP ${response.status}`);
      error.status = response.status;
      throw error;
    }
    return body;
  }

  function start() {
    teardown();
    epoch += 1;
    running = true;
    attempt = 0;
    connect();
  }

  return {
    /** Open the stream. Calling it again restarts the connection (network came back, user asked to retry). */
    start,
    /** Close the stream and cancel any pending retry. */
    stop() {
      stop('stopped');
    },
    /**
     * POST /cmd/<command>. Resolves with the state the server answered with, but does NOT draw it:
     * the stream (or the poll) is the only thing that feeds onState. An answer that arrives late
     * could otherwise overwrite a newer state the stream has already shown.
     */
    async send(command) {
      if (!COMMANDS.includes(command)) throw new Error(`unknown command: ${command}`);
      const state = await request('POST', `/cmd/${command}`);
      pollNow?.();
      return state;
    },
    get running() {
      return running;
    },
  };
}
