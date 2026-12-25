# Protocol

Plain HTTP, JSON, one bearer token. Meant to run on a private network (Tailscale); it is not hardened for the public internet.

| Request | What it does |
|---|---|
| `GET /state` | Current state |
| `POST /cmd/<command>` | Applies `next`, `back`, `repeat`, `first`, `next_video` or `prev_video`; returns the new state |
| `GET /events` | Server-Sent Events: a `state` event on connect and after every command; a comment line every 15 s as keepalive |
| `GET /sim` | The simulated lens page (`sim/lens.html`). Static, no token needed, contains no data |

Errors: `401` without the token (every route except `/sim`), `400` for an unknown command, `404` otherwise.

The server sends no CORS headers: a browser page can only use it when the server itself served the page, as `/sim` does.

State:

```json
{
  "client": "demo-restaurant",
  "date": "2027-01-12",
  "video": {"index": 1, "of": 2, "title": "The dish nobody orders"},
  "section": {"index": 2, "of": 5, "kind": "hook", "label": "Hook 2", "text": "…"},
  "repeats": 0,
  "at_end": false
}
```

Moves never wrap: `back` on the first section and `next` on the last one leave the state unchanged. `next` on a video's
last section moves to the next video; `back` on a video's first section moves to the previous video's last section.

A shoot file is one client, one day: see `core/sample-shoot.json`.
