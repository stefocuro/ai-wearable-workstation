# Rokid Glasses client (AIUI agent)

Status: **written and tested on a computer; never run on glasses.** There are no glasses on hand yet.
The Rokid-specific parts are written from the AIUI documentation alone, and the AIX tools (`aix check`,
`aix preview`) have not been run on this project either.

It shows the current section of the script on the green display of Rokid Glasses: the section label
(`Hook 2`), the current page of its text, and where you are (`2/5 · video 1/2`, `page 2/3`). The watch moves
the prompter; the temple touchpad is a backup. Both move the same cursor, which lives on the server.

[AIUI](https://github.com/yodaos-project/AIUI) is Rokid's JavaScript agent framework. An agent is
installed through the Hi Rokid phone app or over ADB, with no APK.

## What is here

| File | What it does | Tested |
|---|---|---|
| `lib/sse.js` | Server-Sent Events parser | Node |
| `lib/paginate.js` | The paging rules and the display grid. The server cuts the pages with the same rules (`core/prompter.py`); this file is the reference it is checked against | Node, and against the real server |
| `lib/gestures.js` | Touchpad key codes → `next` / `back` / `repeat` | Node |
| `lib/config.js` | Server address and token: launch parameters, then `localStorage`; a new address needs a new token | Node |
| `lib/client.js` | `/events` listener with reconnect, and `POST /cmd/<command>` | Node, against the real server |
| `pages/index/index.ink` | The page: lifecycle, key events, drawing | Logic only, in Node with stand-ins for `wx`, `window` and `localStorage`. Template and styles: not at all |
| `app.json`, `app.js`, `AGENTS.md` | Agent manifest | Not validated with `aix check` |

## Tests

```bash
cd glasses/rokid-aiui
node --test          # Node 20 or later; python3 for the tests that start the server
```

51 tests, about 25 seconds (one waits for the server's 15-second heartbeat). `tests/live-server.test.mjs` starts
`server/server.py` with `core/sample-shoot.json` on a free local port, with a token generated for the
run, and stops it at the end.

What they show:

- The parser handles the server's exact frames, however the bytes are split.
- No line is wider than the display allows, no page has more lines than fit, no word is lost, and an
  accent written as a combining mark is never cut off from its letter.
- Against the real server: the state arrives on connect and after every command; a wrong token is
  reported and not retried; the client reconnects by itself when the server is stopped and started
  again; the heartbeat keeps an idle connection open and is not drawn twice; polling works as a fallback.
- Pages, against the real server: the pages it cuts are the ones `lib/paginate.js` cuts (accents and CJK
  included); a command from the glasses and one from another client walk the same pages; after a
  reconnect the same page is on screen.
- A late answer to a command cannot overwrite a newer state; a quick swipe the other way is not dropped;
  a new server address without a new token leaves the client unconfigured.
- The page logic, fed by the real server: launch parameters → text on screen → swipes and taps move
  the prompter → a hidden page stops listening and catches up when shown again.

What they do not show: anything about the glasses.

## How it is meant to be installed (untested)

1. Install the AIX command line tool and check the project
   ([CLI guide](https://github.com/yodaos-project/AIUI/blob/main/documentation/7-tools/cli.en-US.md)):

   ```bash
   npm install -g @yodaos-pkg/aix-cli
   aix check glasses/rokid-aiui
   aix preview glasses/rokid-aiui      # browser simulator: layout and keys only
   ```

2. Connect the glasses with the development cable and install
   ([device guide](https://github.com/yodaos-project/AIUI/blob/main/documentation/0-guide/debug/cli_device_debug.en-US.md)):

   ```bash
   aix install glasses/rokid-aiui
   ```

3. Start the server on the Mac, bound to its tailnet address, and launch the page once with the address
   and token. Keep them in a file that is not committed (`*.local.json` is git-ignored here):

   ```bash
   # prompter.local.json: {"url": "http://<tailnet-ip>:8765", "token": "<PROMPTER_TOKEN>"}
   aix launch-page glasses/rokid-aiui --params-file prompter.local.json
   ```

   The page stores them in `localStorage`; later launches need no parameters. Other parameters:
   `transport` (`fetch`, `wx` or `poll`), `swapSwipe` (`true` if swipes go the wrong way) and `debug`
   (`true` shows the measured viewport and the last key codes on screen: use it in the first session).

The cable-free route (pack in [AIUI Studio](https://aiui-global.rokid.com), then **Update glasses resource**
in Hi Rokid) installs the agent but gives no way to pass the address and token yet. Do not write the token
into the source to get around this: the package is uploaded to Rokid.

### Reaching the server

The glasses have no Tailscale client. The one published setup that reaches a Mac on a tailnet from an AIUI
agent ([flaibot/rokid-glasses-bots](https://github.com/flaibot/rokid-glasses-bots)) turns the glasses'
Wi-Fi **off**, so requests go over Bluetooth through Hi Rokid on the phone, and Tailscale on the phone
carries them to the Mac. That project polls; it does not hold a stream open. Whether a long-lived stream
survives that path is the first thing to find out, and the reason there are three transports.

## Controls

| Touchpad | Key code | Does |
|---|---|---|
| Swipe forward | `ArrowDown` | `next`: next page of the section; on its last page, next section |
| Swipe back | `ArrowUp` | `back`: previous page; on the first page, the previous section's last page |
| Tap | `Enter` | `repeat` (back to page 1 of the section) |
| Double tap | `Backspace` | Left to the system: closes the agent |

The page cursor lives on the server ([protocol](../../docs/protocol.md)), so the watch's Next and a swipe
do the same thing and neither skips the rest of a long section. The server cuts pages for one grid
(28 × 8 by default). If the display measures smaller than that, the footer shows `page > display`: start
the server with `PROMPTER_PAGE_COLS` / `PROMPTER_PAGE_ROWS` set to what `debug: true` reports.

## Rokid APIs used, and where each is documented

Read in `yodaos-project/AIUI` at commit `d776e67` (24 Dec 2026); the links point to `main`.

| API | Used for | Source |
|---|---|---|
| `.ink` page: `<script def>`, `<script setup>`, `<page>`, `<style>`; `disableScroll` | Page file | [page-definition](https://github.com/yodaos-project/AIUI/blob/main/documentation/1-framework/open-agent-format/page-definition.en-US.md) |
| `app.json`: `pages`, `window`, `permissions: ["INTERNET"]` | Manifest | [app-json](https://github.com/yodaos-project/AIUI/blob/main/documentation/1-framework/open-agent-format/app-json.en-US.md) |
| `onLoad(query)`, `onShow`, `onHide`, `onUnload` | Open and close the connection | [page-lifecycle](https://github.com/yodaos-project/AIUI/blob/main/documentation/1-framework/open-agent-format/page-lifecycle.en-US.md) |
| `onKeyDown`, `onKeyUp`, `event.code`, `event.preventDefault()` | Touchpad | [page-events](https://github.com/yodaos-project/AIUI/blob/main/documentation/1-framework/open-agent-format/page-events.en-US.md) |
| `onNetworkStatus(event)` | Reconnect when the route changes | [page-events](https://github.com/yodaos-project/AIUI/blob/main/documentation/1-framework/open-agent-format/page-events.en-US.md) |
| `this.setData()` | Draw | [Page API](https://github.com/yodaos-project/AIUI/blob/main/documentation/3-api/framework/page.en-US.md) |
| `fetch()` with `headers` and `signal`; `response.body.getReader()`; `TextDecoder` | Stream and commands | [HTTPS](https://github.com/yodaos-project/AIUI/blob/main/documentation/3-api/network/https.en-US.md) |
| `AbortController`, `AbortSignal.timeout()` | Cancel and time out | [abort](https://github.com/yodaos-project/AIUI/blob/main/documentation/3-api/network/abort.en-US.md) |
| `wx.createEventSource({ url, method, header })` | Alternative stream | [event-source](https://github.com/yodaos-project/AIUI/blob/main/documentation/3-api/network/event-source.en-US.md), [official sample](https://github.com/yodaos-project/AIUI/blob/main/samples/capabilities/pages/network_sse/index.ink) |
| `localStorage` | Remember the settings | [storage](https://github.com/yodaos-project/AIUI/blob/main/documentation/3-api/storage-api.en-US.md) |
| `window.innerWidth`, `window.innerHeight` | Size the text grid | [window](https://github.com/yodaos-project/AIUI/blob/main/documentation/3-api/window.en-US.md) |
| `<view>`, `<text>`, `ink:if`, `ink:for` | Template | [components](https://github.com/yodaos-project/AIUI/tree/main/documentation/2-components), [wxml](https://github.com/yodaos-project/AIUI/tree/main/documentation/1-framework/wxml) |
| Green `#40ff5e`, opacity tiers, 480 × 352 content area | Styles and default grid | [monochrome spec](https://github.com/yodaos-project/AIUI/blob/main/documentation/6-design/visual/monochrome.en-US.md) |

Why not `new EventSource(url)`: the server requires an `Authorization` header and that constructor is
documented with a URL only.

## Not verified (`TODO(unverified)` in the code)

1. **Viewport of a full-screen page on the green display.** AIUI's monochrome spec says 480 × 352;
   Rokid's native guide says 480 × 640 with content between y = 80 and y = 560. The page measures
   `window.innerWidth/innerHeight` and falls back to 480 × 352. (`pages/index/index.ink`)
2. **Glyph width and page size.** The server cuts lines at 28 characters and pages at 8 lines, assuming
   a monospace font 0.6 em wide on the 480 × 352 area. If the device font is wider or the area smaller,
   lines are clipped until the server's page size is changed. (`lib/paginate.js`, `core/prompter.py`)
3. **Which key code each gesture sends.** The documentation lists the codes but not the gestures. The
   mapping follows two other developers' device logs. `GlobalHook` is not mapped. (`lib/gestures.js`)
4. **`wx.createEventSource`**: whether named events (`event: state`) reach `onMessage`, and how a 401 is
   reported. The client does not depend on the second: after an error it asks `GET /state` with plain
   `fetch` and stops if that says 401. It does depend on the first: the 40-second watchdog is fed by the
   server's repeated `state` event, so if named events never arrive this transport shows nothing and
   reconnects every 40 seconds (use `fetch` or `poll`). (`lib/client.js`)
5. **Display sleep.** Whether `onHide` fires when the display turns off mid-take and `onShow` fires when
   it comes back. No documented way to keep the display on from an AIUI agent was found. (`pages/index/index.ink`)
6. **Settings without a cable.** Not written. The token is kept in `localStorage` as readable text, the
   only storage the AIUI documentation describes. (`lib/config.js`)
7. **Plain `http://` to a tailnet address.** The documentation says HTTP and HTTPS; flaibot's agent does
   it. Not tried here. The stretch from the glasses to the phone is not covered by the tailnet's
   encryption; what protects it (the Bluetooth link) has not been checked.
8. **Whether `.ink` accepts this exact file.** No `aix check` has been run.

## Licence and credits

MIT, like the rest of this repository. No third-party code is copied. Two things were learned from
[flaibot/rokid-glasses-bots](https://github.com/flaibot/rokid-glasses-bots) (MIT) and are credited where
used: draw fixed pages instead of scrolling, and the key codes its author saw on an RV101.
