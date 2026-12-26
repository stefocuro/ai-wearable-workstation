import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { PROFILES, STYLE, metrics, wrapText, paginate, textCols } from '../lib/paginate.js';

const shoot = JSON.parse(readFileSync(new URL('../../../core/sample-shoot.json', import.meta.url), 'utf8'));
const sampleTexts = shoot.videos.flatMap((v) => v.sections.map((s) => s.text));
const words = (s) => s.split(/\s+/).filter(Boolean);

test('metrics: the two display profiles give the expected grid', () => {
  // 480 - 2*16 = 448 px wide / (26 px * 0.6) = 28 columns.
  // aiui-green: 352 - 20 - 26 - 20 = 286 px / 34 = 8 rows.
  assert.deepEqual(metrics(PROFILES['aiui-green']), { cols: 28, rows: 8 });
  // rokid-480x640: 640 - 160 (insets) - 20 - 26 - 20 = 414 px / 34 = 12 rows.
  assert.deepEqual(metrics(PROFILES['rokid-480x640']), { cols: 28, rows: 12 });
});

test('metrics: a page of text never needs more pixels than the display has', () => {
  for (const profile of Object.values(PROFILES)) {
    const { cols, rows } = metrics(profile);
    const height = rows * STYLE.lineHeight + STYLE.headerHeight + STYLE.footerHeight + 2 * STYLE.paddingY;
    assert.ok(height <= profile.height - profile.insetTop - profile.insetBottom);
    assert.ok(cols * STYLE.fontSize * STYLE.charWidthRatio <= profile.width - 2 * STYLE.paddingX);
  }
});

test('wrapText: no line is wider than the limit and no word is lost or reordered', () => {
  for (const text of sampleTexts) {
    for (const cols of [12, 20, 28, 40]) {
      const lines = wrapText(text, cols);
      for (const line of lines) {
        assert.ok(textCols(line) <= cols, `"${line}" > ${cols}`);
        assert.equal(line, line.trim());
      }
      assert.deepEqual(words(lines.join(' ')), words(text));
    }
  }
});

test('wrapText: fills each line as far as it can (greedy)', () => {
  assert.deepEqual(wrapText('aaa bbb ccc ddd', 7), ['aaa bbb', 'ccc ddd']);
  assert.deepEqual(wrapText('aaa bbb ccc ddd', 8), ['aaa bbb', 'ccc ddd']);
  assert.deepEqual(wrapText('aaa bbb ccc ddd', 11), ['aaa bbb ccc', 'ddd']);
});

test('wrapText: a word longer than a line is cut, not dropped', () => {
  assert.deepEqual(wrapText('go supercalifragilistic now', 10), ['go', 'supercalif', 'ragilistic', 'now']);
});

test('wrapText: keeps explicit line breaks, collapses spaces, trims blank edges', () => {
  assert.deepEqual(wrapText('\n\none  two\r\n\r\nthree\n\n', 20), ['one two', '', 'three']);
  assert.deepEqual(wrapText('', 20), ['']);
  assert.deepEqual(wrapText('   ', 20), ['']);
});

test('wrapText: accented Spanish counts one column per letter, CJK two', () => {
  assert.equal(textCols('¿Qué pasó aquí?'), 15);
  assert.equal(textCols('你好'), 4);
  assert.deepEqual(wrapText('¿Qué pasó aquí? Señor', 15), ['¿Qué pasó aquí?', 'Señor']);
  assert.deepEqual(wrapText('你好世界', 4), ['你好', '世界']);
});

test('pagination preserves combining graphemes', () => {
  const e = 'e\u0301'; // "e" + combining acute accent, as some keyboards and files write "é"
  assert.equal(textCols(e.repeat(6)), 6);
  assert.deepEqual(wrapText(e.repeat(6), 4), [e.repeat(4), e.repeat(2)]); // never an accent alone on a line
  assert.deepEqual(wrapText(`caf${e} caf${e}`, 4), [`caf${e}`, `caf${e}`]);
  for (const page of paginate(`${e.repeat(40)} ${e.repeat(7)}`, { cols: 5, rows: 2 })) {
    for (const line of page) assert.doesNotMatch(line, /^[\u0300-\u036f]/);
  }
});

test('paginate: pages hold at most `rows` lines and together hold every word once', () => {
  const long = sampleTexts.join(' ').repeat(3);
  for (const grid of [metrics(PROFILES['aiui-green']), metrics(PROFILES['rokid-480x640']), { cols: 10, rows: 2 }]) {
    const pages = paginate(long, grid);
    assert.ok(pages.length > 1);
    for (const page of pages) {
      assert.ok(page.length >= 1 && page.length <= grid.rows);
      assert.notEqual(page[0], '');
    }
    assert.deepEqual(words(pages.flat().join(' ')), words(long));
  }
});

test('paginate: every section of the sample shoot fits on one page of the 480x352 profile', () => {
  const grid = metrics(PROFILES['aiui-green']);
  for (const text of sampleTexts) assert.equal(paginate(text, grid).length, 1, text);
});

test('paginate: empty text is one empty page, never zero pages', () => {
  assert.deepEqual(paginate('', { cols: 28, rows: 8 }), [['']]);
  assert.deepEqual(paginate(null, { cols: 28, rows: 8 }), [['']]);
});

test('paginate: a blank line that would open a page is skipped', () => {
  assert.deepEqual(paginate('a\nb\n\nc', { cols: 5, rows: 2 }), [['a', 'b'], ['c']]);
});
