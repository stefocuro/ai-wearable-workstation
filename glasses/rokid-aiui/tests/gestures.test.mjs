import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createGestureReader, resolveGesture, SWIPE_DEBOUNCE_MS, TAP_DEBOUNCE_MS } from '../lib/gestures.js';

function reader(options = {}) {
  let t = 1000;
  const r = createGestureReader({ ...options, now: () => t });
  return { r, wait: (ms) => { t += ms; } };
}

test('documented key codes map to forward / back / tap', () => {
  const { r, wait } = reader();
  assert.equal(r.read('ArrowDown'), 'forward');
  wait(SWIPE_DEBOUNCE_MS);
  assert.equal(r.read('ArrowUp'), 'back');
  assert.equal(r.read('Enter'), 'tap');
});

test('Backspace and GlobalHook are left to the system', () => {
  const { r } = reader();
  for (const code of ['Backspace', 'GlobalHook', '', undefined]) {
    assert.equal(r.read(code), null);
    assert.equal(r.owns(code), false);
  }
  for (const code of ['ArrowDown', 'ArrowUp', 'Enter']) assert.equal(r.owns(code), true);
});

test('one swipe that arrives as GlobalHook plus two arrow keys moves once', () => {
  const { r, wait } = reader();
  const got = [];
  for (const code of ['GlobalHook', 'ArrowDown', 'ArrowDown']) {
    got.push(r.read(code));
    wait(40);
  }
  assert.deepEqual(got, [null, 'forward', null]);
  wait(SWIPE_DEBOUNCE_MS);
  assert.equal(r.read('ArrowDown'), 'forward');
});

test('a repeated Enter inside the guard window is one tap', () => {
  const { r, wait } = reader();
  assert.equal(r.read('Enter'), 'tap');
  wait(TAP_DEBOUNCE_MS - 1);
  assert.equal(r.read('Enter'), null);
  wait(1);
  assert.equal(r.read('Enter'), 'tap');
});

test('swapSwipe reverses the two directions only', () => {
  const { r, wait } = reader({ swapSwipe: true });
  assert.equal(r.read('ArrowDown'), 'back');
  wait(SWIPE_DEBOUNCE_MS);
  assert.equal(r.read('ArrowUp'), 'forward');
  assert.equal(r.read('Enter'), 'tap');
});

test('a fast reverse swipe is preserved and a duplicate key is ignored', () => {
  const { r, wait } = reader();
  assert.equal(r.read('ArrowDown'), 'forward');
  wait(40);
  assert.equal(r.read('ArrowDown'), null); // second key of the same swipe
  wait(160);
  assert.equal(r.read('ArrowUp'), 'back'); // 200 ms later, the other way: a new gesture
  wait(40);
  assert.equal(r.read('ArrowUp'), null);
  wait(100);
  assert.equal(r.read('ArrowDown'), 'forward');
});

test('resolveGesture: every gesture is a server command; the server owns the page cursor', () => {
  assert.equal(resolveGesture('forward'), 'next');
  assert.equal(resolveGesture('back'), 'back');
  assert.equal(resolveGesture('tap'), 'repeat');
  assert.equal(resolveGesture(null), null);
});
