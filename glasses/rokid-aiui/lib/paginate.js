// Splits a section's text into lines and pages for a small monochrome display.
// No platform APIs: runs the same on the glasses and in Node.
//
// Since the protocol carries a `page` object, the SERVER cuts the pages (core/prompter.py, same
// rules and same character tables as this file) so that the watch's "next" and the glasses agree
// on what a page is. This file is the reference the Python port is checked against
// (tests/live-server.test.mjs) and gives the page its grid (`metrics`) to warn when the server's
// page is larger than the display.
//
// Text is drawn as fixed lines, one <text> per line, instead of letting the renderer wrap and
// scroll, because the only device-tested AIUI project reports that scroll positions set from
// code are ignored on the glasses:
// https://github.com/flaibot/rokid-glasses-bots/blob/main/claude-bot/lib/ui.js (MIT; idea only, no code copied)

// Display profiles. Sizes are layout pixels.
export const PROFILES = {
  // AIUI monochrome ("Green") spec: canvas width 480, content height capped at 352.
  // https://github.com/yodaos-project/AIUI/blob/main/documentation/6-design/visual/monochrome.en-US.md
  'aiui-green': { width: 480, height: 352, insetTop: 0, insetBottom: 0 },
  // Native APK on Rokid Glasses: 480x640 app area, content kept inside y 80..560.
  // Source: Rokid bare-metal guide 1.0.0, from my own notes on it (not re-read here; to be verified).
  // https://custom.rokid.com/prod/rokid_web/ff28c865a9634876be98cbc293588460/pc/us/index.html
  'rokid-480x640': { width: 480, height: 640, insetTop: 80, insetBottom: 80 },
};

// Text style of the prompter page (must match the <style> block in pages/index/index.ink).
export const STYLE = {
  fontSize: 26,
  lineHeight: 34,
  paddingX: 16,
  paddingY: 10,
  headerHeight: 26, // section label row
  footerHeight: 20, // page / connection row
  // Average glyph advance as a fraction of the font size.
  // TODO(unverified): depends on the font the glasses really use. 0.6 is the usual monospace
  // advance; flaibot's device-tuned value for 17px sans-serif works out to ~0.62
  // (24 full-width units per row, ASCII = 0.55 unit, 456px usable). Calibrate on a device.
  charWidthRatio: 0.6,
};

/**
 * How many characters per line and lines per page fit.
 * @returns {{cols: number, rows: number}}
 */
export function metrics(profile = PROFILES['aiui-green'], style = STYLE) {
  const usableWidth = profile.width - 2 * style.paddingX;
  const usableHeight =
    profile.height - profile.insetTop - profile.insetBottom
    - 2 * style.paddingY - style.headerHeight - style.footerHeight;
  return {
    cols: Math.max(8, Math.floor(usableWidth / (style.fontSize * style.charWidthRatio))),
    rows: Math.max(1, Math.floor(usableHeight / style.lineHeight)),
  };
}

// East Asian wide and fullwidth characters take two columns. Combining marks, variation selectors
// and the zero-width joiner take none, so they are never cut off from the character before them.
// Plain ranges, not \p{…}: it is not known whether the glasses' runtime has Unicode property escapes.
function charCols(ch) {
  const c = ch.codePointAt(0);
  const zero =
    (c >= 0x0300 && c <= 0x036f) || (c >= 0x1ab0 && c <= 0x1aff) || (c >= 0x1dc0 && c <= 0x1dff) ||
    c === 0x200d || (c >= 0x20d0 && c <= 0x20ff) || (c >= 0xfe00 && c <= 0xfe0f) || (c >= 0xfe20 && c <= 0xfe2f);
  if (zero) return 0;
  const wide =
    (c >= 0x1100 && c <= 0x115f) || (c >= 0x2e80 && c <= 0xa4cf) || (c >= 0xac00 && c <= 0xd7a3) ||
    (c >= 0xf900 && c <= 0xfaff) || (c >= 0xfe30 && c <= 0xfe4f) || (c >= 0xff00 && c <= 0xff60) ||
    (c >= 0xffe0 && c <= 0xffe6) || (c >= 0x1f300 && c <= 0x1faff);
  return wide ? 2 : 1;
}

export function textCols(text) {
  let n = 0;
  for (const ch of text) n += charCols(ch);
  return n;
}

// Cuts a word longer than a whole line into line-sized pieces.
function splitLongWord(word, cols) {
  const parts = [];
  let part = '';
  let width = 0;
  for (const ch of word) {
    const w = charCols(ch);
    if (width + w > cols && part) {
      parts.push(part);
      part = '';
      width = 0;
    }
    part += ch;
    width += w;
  }
  if (part) parts.push(part);
  return parts;
}

/**
 * Word-wraps text to `cols` columns. Explicit newlines are kept (a blank line stays blank);
 * runs of spaces collapse; no line starts or ends with a space; no word is dropped.
 * @returns {string[]}
 */
export function wrapText(text, cols) {
  const lines = [];
  for (const paragraph of String(text ?? '').replace(/\r\n?/g, '\n').split('\n')) {
    const words = paragraph.split(/[ \t]+/).filter(Boolean);
    if (!words.length) {
      lines.push('');
      continue;
    }
    let line = '';
    let width = 0;
    for (const word of words) {
      for (const piece of textCols(word) > cols ? splitLongWord(word, cols) : [word]) {
        const w = textCols(piece);
        if (line && width + 1 + w <= cols) {
          line += ' ' + piece;
          width += 1 + w;
        } else {
          if (line) lines.push(line);
          line = piece;
          width = w;
        }
      }
    }
    lines.push(line);
  }
  // Leading and trailing blank lines would only waste rows.
  while (lines.length > 1 && lines[0] === '') lines.shift();
  while (lines.length > 1 && lines[lines.length - 1] === '') lines.pop();
  return lines;
}

/**
 * Splits text into pages of at most `rows` lines of at most `cols` columns.
 * A page never starts with a blank line. Always returns at least one page.
 * @returns {string[][]}
 */
export function paginate(text, { cols, rows }) {
  const lines = wrapText(text, cols);
  const pages = [];
  let page = [];
  for (const line of lines) {
    if (line === '' && page.length === 0) continue;
    page.push(line);
    if (page.length === rows) {
      pages.push(page);
      page = [];
    }
  }
  if (page.length) {
    while (page.length > 1 && page[page.length - 1] === '') page.pop();
    pages.push(page);
  }
  return pages.length ? pages : [['']];
}
