import { test } from 'node:test';
import assert from 'node:assert/strict';
import { resolveSettings, isConfigured, STORAGE_KEY, DEFAULTS } from '../lib/config.js';

function storage(initial) {
  const map = new Map(initial ? [[STORAGE_KEY, JSON.stringify(initial)]] : []);
  return {
    writes: 0,
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem(k, v) { this.writes += 1; map.set(k, v); },
  };
}
const TOKEN = 'x'.repeat(16); // placeholder, not a real token

test('nothing stored and no parameters: defaults, not configured', () => {
  const s = resolveSettings({}, storage());
  assert.deepEqual(s, DEFAULTS);
  assert.equal(isConfigured(s), false);
});

test('launch parameters are cleaned, used and remembered', () => {
  const store = storage();
  const s = resolveSettings({ url: ' http://100.64.0.1:8765/ ', token: ` ${TOKEN} `, debug: 'true' }, store);
  assert.equal(s.url, 'http://100.64.0.1:8765');
  assert.equal(s.token, TOKEN);
  assert.equal(s.debug, true);
  assert.equal(isConfigured(s), true);
  assert.equal(store.writes, 1);
  // Next launch by voice, without parameters.
  assert.deepEqual(resolveSettings({}, store), s);
  assert.equal(store.writes, 1);
});

test('invalid parameters never replace good stored settings', () => {
  const good = { ...DEFAULTS, url: 'http://100.64.0.1:8765', token: TOKEN };
  const store = storage(good);
  const s = resolveSettings({ url: 'ftp://x', token: 'short', transport: 'carrier-pigeon', swapSwipe: 'maybe' }, store);
  assert.deepEqual(s, good);
  assert.equal(store.writes, 0);
});

test('transport and swapSwipe can be changed on their own', () => {
  const store = storage({ ...DEFAULTS, url: 'http://100.64.0.1:8765', token: TOKEN });
  const s = resolveSettings({ transport: 'poll', swapSwipe: '1' }, store);
  assert.equal(s.transport, 'poll');
  assert.equal(s.swapSwipe, true);
  assert.equal(s.token, TOKEN);
});

test('a change of server requires a new token', () => {
  const store = storage({ ...DEFAULTS, url: 'http://100.64.0.1:8765', token: TOKEN });
  // Only the address changes: the stored token belongs to the old server and must not travel.
  const moved = resolveSettings({ url: 'http://100.64.0.9:8765' }, store);
  assert.equal(moved.url, 'http://100.64.0.9:8765');
  assert.equal(moved.token, '');
  assert.equal(isConfigured(moved), false);
  assert.equal(resolveSettings({}, store).token, ''); // and it is forgotten, not just skipped once
  // Address and token together: accepted.
  const other = 'y'.repeat(16);
  const paired = resolveSettings({ url: 'http://100.64.0.9:8765', token: other }, store);
  assert.equal(paired.token, other);
  assert.equal(isConfigured(paired), true);
  // The same server written differently is not a change.
  const same = resolveSettings({ url: 'HTTP://100.64.0.9:8765/' }, store);
  assert.equal(same.token, other);
  // An invalid token with a new address does not keep the old one either.
  assert.equal(resolveSettings({ url: 'http://100.64.0.7:8765', token: 'short' }, store).token, '');
});

test('corrupt or missing storage does not throw', () => {
  const broken = { getItem: () => '{not json', setItem: () => { throw new Error('full'); } };
  assert.deepEqual(resolveSettings({}, broken), DEFAULTS);
  assert.equal(resolveSettings({ url: 'https://example.test', token: TOKEN }, broken).url, 'https://example.test');
  assert.deepEqual(resolveSettings(undefined, undefined), DEFAULTS);
});
