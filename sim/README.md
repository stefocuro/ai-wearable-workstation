# Simulated lens

Two pages: `lens.html` (the teleprompter, described below) and `terminal.html`, served at `/sim/terminal`, which does
the same for the [voice terminal](../assistant/README.md). The second has a text box instead of a microphone.

`lens.html` is one self-contained page (no dependencies, no build) that listens to the real server and draws the
current page of the current section the way a monochrome green 480×640 display would: label, the page's lines,
section N/M, page N/M and video N/M. It draws the lines exactly as the server cut them (`page.lines` in
[the protocol](../docs/protocol.md)); it does not wrap or trim text itself.

**It is a simulation.** It is a browser canvas, not a capture from glasses, and it says so on the page, outside the
lens rectangle, so the notice is in every screenshot:

> SIMULATION — browser render at 480×640. Not captured from glasses.

It exists so the server and the protocol can be seen and tested before any hardware arrives. Fonts, brightness,
field of view and line breaks on a real waveguide will differ.

## Run

```bash
export PROMPTER_TOKEN=$(python3 -c "import secrets; print(secrets.token_hex(16))")
python3 server/server.py core/sample-shoot.json
echo $PROMPTER_TOKEN
```

Open <http://127.0.0.1:8765/sim>, paste the token and press Connect. Then send commands from anywhere:

```bash
curl -X POST -H "Authorization: Bearer $PROMPTER_TOKEN" http://127.0.0.1:8765/cmd/next
```

or use the keyboard on the page, which sends the same `POST /cmd/…` requests:

| Key | Command |
|---|---|
| `→` / `↓` | `next` |
| `←` / `↑` | `back` |
| `R` | `repeat` |
| `]` / `[` | `next_video` / `prev_video` |
| `Home` | `first` |

## How it works

- The server serves this file at `GET /sim`. That one route needs no token: the page is static and contains no data.
  Everything it then asks for (`/events`, `/cmd/…`) needs the token as usual. The server sends no CORS headers; the
  page works because it is same-origin.
- `EventSource` cannot send an `Authorization` header, so the page reads `/events` with `fetch` and a stream reader.
- The token lives in a JavaScript variable only. It is never put in the URL, in storage or in a cookie, and the
  field is cleared as soon as it is read. Reloading the page forgets it.
- If the stream drops, or nothing arrives for 40 s (the server repeats the state every 15 s), the page dims the last
  state, marks it `OFFLINE` and reconnects with a back-off of 0.5 s up to 8 s. The 40 s also cover a server that
  accepts the connection and never answers. A wrong token stops it instead.
- The page is served with a Content-Security-Policy that allows only its own inline script and style (by hash) and
  forbids putting it in a frame.

Tests for the route are in `server/test_server.py`.
