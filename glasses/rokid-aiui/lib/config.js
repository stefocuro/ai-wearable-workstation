// Settings of the glasses client. No platform APIs here: the page passes in the launch
// parameters and a storage object, so this runs the same on the glasses and in Node.
//
// The server address and token are NOT written in this repository. They reach the glasses as
// launch parameters and are then remembered in localStorage:
//
//   aix launch-page ./glasses/rokid-aiui --params-file ./prompter.local.json
//
// with prompter.local.json (git-ignored) = {"url": "http://<tailnet-ip>:8765", "token": "<PROMPTER_TOKEN>"}.
// `aix launch-page --params/--params-file`: https://github.com/yodaos-project/AIUI/blob/main/documentation/7-tools/cli.en-US.md
// Parameters arrive in the page's onLoad(query): https://github.com/yodaos-project/AIUI/blob/main/documentation/1-framework/open-agent-format/page-lifecycle.en-US.md
//
// The token belongs to one server. Launch parameters that point at a different server without a new
// token forget the stored one, so a token is never sent to an address it was not given for.
// TODO(unverified): localStorage is the only storage the AIUI docs describe; the token sits there
// as readable JSON. Whether the device offers anything better is not known.
//
// TODO(unverified): launch-page needs the ADB development cable. A cable-free way to enter the
// settings (for example scanning a QR code, as flaibot/rokid-glasses-bots does) is not written.

export const STORAGE_KEY = 'prompter.settings';
export const TRANSPORTS = ['fetch', 'wx', 'poll'];
export const MIN_TOKEN_LENGTH = 16; // same rule as server/server.py

export const DEFAULTS = {
  url: '',
  token: '',
  transport: 'fetch',
  swapSwipe: false, // true if a forward swipe goes back on your glasses
  debug: false, // true shows the last key codes and the measured viewport on screen
};

function asBool(value, fallback) {
  if (value === true || value === 'true' || value === '1' || value === 1) return true;
  if (value === false || value === 'false' || value === '0' || value === 0) return false;
  return fallback;
}

function clean(raw, base) {
  const out = { ...base };
  if (!raw || typeof raw !== 'object') return out;
  if (typeof raw.url === 'string' && /^https?:\/\/[^\s/]+/.test(raw.url.trim())) {
    out.url = raw.url.trim().replace(/\/+$/, '');
  }
  if (typeof raw.token === 'string' && raw.token.trim().length >= MIN_TOKEN_LENGTH) {
    out.token = raw.token.trim();
  }
  if (TRANSPORTS.includes(raw.transport)) out.transport = raw.transport;
  out.swapSwipe = asBool(raw.swapSwipe, out.swapSwipe);
  out.debug = asBool(raw.debug, out.debug);
  return out;
}

/**
 * Stored settings, overridden by valid launch parameters. Launch parameters that change
 * anything are saved back, so the next voice launch ("open ...") needs no parameters.
 * @param {object} query    onLoad(query)
 * @param {{getItem: Function, setItem: Function}} storage  localStorage
 */
export function resolveSettings(query, storage) {
  let stored = null;
  try {
    stored = JSON.parse(storage?.getItem(STORAGE_KEY) || 'null');
  } catch {}
  const before = clean(stored, DEFAULTS);
  const settings = clean(query, before);
  const asked = clean(query, DEFAULTS);
  if (settings.url.toLowerCase() !== before.url.toLowerCase() && !asked.token) settings.token = '';
  if (JSON.stringify(settings) !== JSON.stringify(before)) {
    try {
      storage?.setItem(STORAGE_KEY, JSON.stringify(settings));
    } catch {}
  }
  return settings;
}

export function isConfigured(settings) {
  return Boolean(settings.url && settings.token);
}
