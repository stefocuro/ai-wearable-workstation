# Protocol

Plain HTTP, JSON, one bearer token. Meant to run on a private network (Tailscale); it is not hardened for the public internet.

| Request | What it does |
|---|---|
| `GET /state` | Current state |
| `POST /cmd/<command>` | Applies `next`, `back`, `repeat`, `first`, `next_video` or `prev_video`; returns the new state |
| `GET /events` | Server-Sent Events: a `state` event on connect and after every command, and the current state again every 15 s as a heartbeat |
| `GET /sim`, `GET /sim/terminal` | The simulated lens pages. Static, no token needed, contain no data |

The voice terminal adds these; they answer `503` unless the server was started with `PROMPTER_ASSISTANT`:

| Request | What it does |
|---|---|
| `POST /ask` with `{"text": "…"}` | Starts answering (`202`). If another question was being answered, that one is stopped |
| `GET /assistant` | The terminal state plus `answer`, the whole text so far |
| `GET /assistant/events` | Server-Sent Events: an `assistant` event when what is on the lens changes, at most 10 a second, with the same 15 s heartbeat |
| `POST /assistant/cmd/<command>` | `next`, `back`, `first` turn pages; `stop` ends the answer; `new` forgets the conversation; `allow` and `deny` take `{"id": "…"}` |

Errors: `401` without the token (every route except the `/sim` pages), `400` for an unknown command or a bad body, `409` for an `allow`/`deny` whose
`id` is not the one on the lens, `413` for a body over 32 KB, `503` on `/events` when 16
listeners are already connected, `404` otherwise.

The server sends no CORS headers: a browser page can only use it when the server itself served the page, as `/sim` does.

## State

The same object is the answer to `GET /state` and `POST /cmd/…` and the `data` of every `state` event.

```json
{
  "client": "demo-restaurant",
  "date": "2027-01-12",
  "video": {"index": 1, "of": 2, "title": "The dish nobody orders"},
  "section": {"index": 4, "of": 5, "kind": "body", "label": "Body", "text": "It takes four hours to cook. We start it before we open. By two o'clock it is gone."},
  "page": {"index": 1, "of": 1, "lines": ["It takes four hours to cook.", "We start it before we open.", "By two o'clock it is gone."]},
  "repeats": 0,
  "at_end": false
}
```

| Field | Meaning |
|---|---|
| `video` | Which video of the shoot, counted from 1 |
| `section` | Which part of that video's script: `kind` is `hook`, `body` or `cta`; `text` is the whole section |
| `page` | The part of `section.text` that fits on the display at once: `lines` is what to draw, `index` of `of` is where it sits inside the section |
| `repeats` | How many times `repeat` was sent on this section |
| `at_end` | `true` only on the last page of the last section of the last video |

## Pages

A section can be longer than the display. The **server** cuts each section into pages and keeps the cursor, so every
client agrees on what "the next page" is: the watch's Next button and a swipe on the glasses move the same thing, and a
client that reconnects gets the page it was on.

- `next` goes to the next page of the section; on its last page, to the first page of the next section; on a video's
  last section, to the next video.
- `back` goes to the previous page; on a section's first page, to the **last** page of the previous section (or of the
  previous video's last section).
- `repeat`, `first`, `next_video` and `prev_video` land on page 1. A page turn keeps `repeats`; changing section resets it.
- Moves never wrap: `back` on the very first page and `next` on the very last one leave the state unchanged.

Display clients draw `page.lines` as they are and do not wrap text themselves. A client without a display (the watch)
can ignore `lines` and show `page.index`/`page.of`.

Pages are cut for a fixed grid of **28 columns × 8 rows**: greedy word wrap, explicit line breaks kept, a word longer
than a line is cut, East Asian wide characters count two columns and combining marks none. That grid comes from the
documented 480 × 352 monochrome area with 26 px monospace text and **has not been calibrated on a device**. Change it
with `PROMPTER_PAGE_COLS` and `PROMPTER_PAGE_ROWS` when starting the server. The rules live in `core/prompter.py`;
`glasses/rokid-aiui/lib/paginate.js` is the same algorithm in JavaScript and a test checks both give the same pages.

## Terminal state

```json
{
  "assistant": {"name": "claude", "simulated": false},
  "turn": 3,
  "status": "confirm",
  "question": "add a task for client one",
  "activity": "crm: add_task",
  "confirm": {"id": "9f2c11ab", "tool": "crm: add_task", "arguments": {"client": "one", "task": "film hook 2"}},
  "error": null,
  "page": {"index": 1, "of": 1, "lines": ["Allow crm: add_task?", "client: one", "task: film hook 2"]}
}
```

| Field | Meaning |
|---|---|
| `status` | `idle`, `thinking`, `tool` (see `activity`), `answering`, `confirm`, `done`, `stopped` or `error` |
| `page` | What to draw, cut like the script's pages. Text that arrives later never changes a full page, so reading can start at once. During `confirm` it holds the action and everything the tool will receive |
| `confirm` | Waiting for `allow` or `deny`, which must carry this `id`, so a late press cannot approve something else. No answer in 60 s is a no |
| `assistant.simulated` | `true` for canned answers. Clients must show it |

The stream leaves out `answer` so that a long one is not sent again with every piece; read it from `GET /assistant`.

## Rules for clients

- **Draw from one source.** Show what `/events` (or polling `/state`) delivers, not the answer to your own `POST`. The
  answers to two requests can arrive in the other order, and a late one would put an older state back on screen. A
  client with no stream (the watch) sends one request at a time instead.
- **Treat silence as a dead link.** The stream repeats the state every 15 s; after about 40 s with nothing, reconnect.
  The repeat is an ordinary `state` event, identical to the last one: ignore it if nothing changed.
- **A reader that falls behind skips states.** The server keeps only the newest state for each listener and drops a
  listener that does not take its bytes for 10 s. Every state is a full snapshot, so nothing needs replaying.

## Network

It is plain HTTP: the script and the token are readable on any hop that is not itself encrypted. The server binds to
`127.0.0.1` by default; `PROMPTER_HOST` picks another address (for example the machine's Tailscale one), and it refuses
`0.0.0.0` unless `PROMPTER_ALLOW_ALL_INTERFACES=1`. One token both reads and commands, and with an assistant it
can also ask questions and approve tools. TLS and a separate read-only
token are not implemented.

A shoot file is one client, one day: see `core/sample-shoot.json`.
