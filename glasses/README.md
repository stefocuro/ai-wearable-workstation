# Glasses client

Status: **first client written; nothing has run on glasses.** No glasses on hand yet.

The client only has to do one thing: listen to `GET /events` and draw `section.label` and `page.lines`.

| Client | Folder | State |
|---|---|---|
| Rokid Glasses, AIUI agent (JavaScript, installed through the phone app, no APK) | [`rokid-aiui/`](rokid-aiui) | Written. Logic tested in Node, connection tested against the real server on a computer. Not run on glasses, not checked with Rokid's `aix` tools |
| Rokid Glasses, native APK (Android 12) | [`rokid-apk/`](rokid-apk) | Plan only, no code. To be built if the agent cannot keep text on screen while the camera records |
| RayNeo X3 Pro, Android APK | — | Not started |

## What is written (`rokid-aiui/`)

- Connects to `/events` with the bearer token and redraws on every `state` event. Nothing else draws: the
  answer to its own command is not shown, so a late answer cannot put an older state back on screen.
- Draws the page the server cut (28 characters × 8 lines by default, from the documented 480 × 352 area; not
  calibrated on a device) with the label, the position and the page number, and says so on screen if the
  page is larger than the display it measured.
- Reconnects when the link drops (1, 2, 4, 8, then 10 seconds), drops a silent connection after 40 seconds,
  stops on a wrong token, and keeps the last text on screen meanwhile.
- Maps the temple touchpad: swipe = `next` / `back` (the server turns the page first, then the section);
  tap = `repeat`.
- Forgets the stored token when it is pointed at a different server without a new one.
- Three ways to get the state (stream with `fetch`, `wx.createEventSource`, or polling `/state`), chosen
  with a launch parameter, because it is not known which one survives the glasses → phone → tailnet path.

Every call to a Rokid API has a comment with the documentation page it comes from; the list is in
[`rokid-aiui/README.md`](rokid-aiui/README.md).

## What is tested, and where

On a Mac, with `node --test` in `rokid-aiui/` (51 tests, 26 Dec 2026, all passing):

- SSE parsing, text wrapping and paging, gesture mapping, settings.
- The connection against `server/server.py` started locally: state on connect and after each command,
  wrong token, reconnect after the server is stopped and started, the 15-second heartbeat, polling, and
  a long section walked page by page from two clients at once.
- The page's logic with stand-ins for the glasses' globals, fed by the real server.

## What is not tested

Everything that needs glasses or Rokid's tools:

- Whether the page file loads at all (`aix check` and the browser simulator have not been run).
- How the text looks: real viewport size, font width, legibility of 26 px green text outdoors.
- Which key code each temple gesture really sends.
- Whether a long-lived stream works over Bluetooth through the phone, and plain `http://` to a tailnet address.
- What happens when the display sleeps or the glasses are taken off mid-take.
- The original unknowns, still open: whether text can stay on the display while the camera records with
  sound, clip length and heat limits.

The code marks each assumption with `TODO(unverified)`.

## First session with glasses

1. `aix check` and `aix preview` on `rokid-aiui/`; fix whatever the page file gets wrong.
2. Install, launch with `debug: true`, and write down the viewport size and the key codes it shows.
3. Try the three transports with the glasses' Wi-Fi off and Tailscale on the phone.
4. Start the system camera recording and see whether the agent's text stays on. If not, build `rokid-apk/`.
