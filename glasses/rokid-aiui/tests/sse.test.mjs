import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createSseParser } from '../lib/sse.js';

function collect() {
  const events = [];
  const comments = [];
  const retries = [];
  const parser = createSseParser({
    onEvent: (e) => events.push(e),
    onComment: (c) => comments.push(c),
    onRetry: (ms) => retries.push(ms),
  });
  return { parser, events, comments, retries };
}

test('parses the exact frames server.py writes', () => {
  const { parser, events, comments } = collect();
  parser.feed('event: state\ndata: {"a": 1}\n\n: keepalive\n\nevent: state\ndata: {"a": 2}\n\n');
  assert.deepEqual(events.map((e) => [e.event, e.data]), [['state', '{"a": 1}'], ['state', '{"a": 2}']]);
  assert.deepEqual(comments, ['keepalive']);
});

test('gives the same result however the bytes are chunked', () => {
  const stream = 'event: state\r\ndata: {"text": "día"}\r\n\r\n: keepalive\r\n\r\ndata: one\ndata: two\n\n';
  const whole = collect();
  whole.parser.feed(stream);
  for (let size = 1; size <= 7; size++) {
    const part = collect();
    for (let i = 0; i < stream.length; i += size) part.parser.feed(stream.slice(i, i + size));
    assert.deepEqual(part.events, whole.events, `chunk size ${size}`);
    assert.deepEqual(part.comments, whole.comments, `chunk size ${size}`);
  }
  assert.equal(whole.events.length, 2);
  assert.equal(whole.events[1].data, 'one\ntwo');
  assert.equal(whole.events[1].event, 'message');
});

test('does not dispatch an event until its blank line arrives', () => {
  const { parser, events } = collect();
  parser.feed('event: state\ndata: {"a": 1}\n');
  assert.equal(events.length, 0);
  parser.feed('\n');
  assert.equal(events.length, 1);
});

test('a block without data dispatches nothing and does not leak its event name', () => {
  const { parser, events } = collect();
  parser.feed('event: state\n\ndata: x\n\n');
  assert.deepEqual(events, [{ event: 'message', data: 'x', id: '' }]);
});

test('field rules: one leading space stripped, id kept across events, retry numeric only, BOM ignored', () => {
  const { parser, events, retries } = collect();
  parser.feed('\uFEFFid: 7\ndata:  two spaces\n\ndata:none\nretry: 2500\nretry: soon\nunknown: x\n\n');
  assert.deepEqual(events, [
    { event: 'message', data: ' two spaces', id: '7' },
    { event: 'message', data: 'none', id: '7' },
  ]);
  assert.deepEqual(retries, [2500]);
});

test('reset() drops a half-received event', () => {
  const { parser, events } = collect();
  parser.feed('event: state\ndata: {"half"');
  parser.reset();
  parser.feed('data: whole\n\n');
  assert.deepEqual(events, [{ event: 'message', data: 'whole', id: '' }]);
});
