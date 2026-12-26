# AI Wearable Workstation

A self-hosted teleprompter for smart glasses, moved from an Apple Watch, with a demo you can run in a browser today. The goal it is built towards: the same glasses as a voice terminal for **your own AI** — Claude, ChatGPT, Gemini, Grok or a local model — instead of the assistant they ship with. Open source.

What exists: the script model, the server and a browser simulation of the lens work and are tested. The Rokid client and the watch controller are written but have never run on a device. The voice terminal and the AI adapters are not started. See [Status](#status).

![Real server on the left, simulated lens on the right](docs/demo.gif)

*Real server and real `curl` commands; the lens is a browser simulation ([`sim/`](sim/)), not a capture from glasses. I don't have the glasses yet.*

![Architecture](docs/architecture.png)

*The diagram is the target design. The voice and assistant paths in it are not built yet.*

## Why

I shoot content for clients on location with a camera in one hand and a light in the other. The script lives on my phone, in my pocket. Every time I need the next line I stop, put something down and take the phone out.

The scripts already exist: each client has a content calendar, and the day's hooks, body and call to action are written the day before. This project puts the current section in front of my eyes and lets me move through it from my wrist.

## Bring your own AI

Glasses with a display ship with one assistant, chosen by the manufacturer. Developers already have their own: an agent with their tools, their files and their accounts behind it. This project is the piece in between.

This part is the plan, not code yet. The glasses and the watch only speak plain HTTP and live events to a small server you run yourself. The assistant will sit behind that server as an adapter, so swapping models does not touch the glasses or the watch. The first adapter will be Claude with MCP tools, because that is what I run every day; the interface is meant for any model with an API, including one running on your own machine.

## Status

Early. Nothing here has run on glasses yet.

| Part | Status |
|---|---|
| `core/` script model, pages and cursor | Works, 15 tests |
| `server/` HTTP + live events | Works, 13 tests |
| `sim/` simulated lens in a browser | Works; a simulation, not glasses |
| `watch/` Apple Watch controller | Source only, not built |
| `glasses/rokid-aiui/` Rokid Glasses client | Written against the official AIUI docs, 51 tests on a laptop, never run on glasses |
| Voice terminal, assistant adapters (Claude + MCP first) | Not started |
| POV camera filing | Not started |

Target hardware: Rokid Glasses first, RayNeo X3 Pro second.

## Try the part that works

Python 3.10+, no dependencies.

```bash
python3 -m unittest discover -s core
python3 -m unittest discover -s server
```

```bash
export PROMPTER_TOKEN=$(python3 -c "import secrets; print(secrets.token_hex(16))")
python3 server/server.py core/sample-shoot.json
```

In another terminal, with the same token:

```bash
curl -N -H "Authorization: Bearer $PROMPTER_TOKEN" http://127.0.0.1:8765/events
```

```bash
curl -X POST -H "Authorization: Bearer $PROMPTER_TOKEN" http://127.0.0.1:8765/cmd/next
```

The terminal running `curl -N` prints the new state each time a command arrives (and the same state again every 15 s, as a heartbeat); the terminal running the server only prints its start-up line. That stream is what the glasses will draw: each state carries the section and the `page` of it that fits on the display. Details in [docs/protocol.md](docs/protocol.md).

The sample script is short, so every section is one page. To watch `next` turn pages before it changes section, start the server with a smaller page: `PROMPTER_PAGE_ROWS=2 python3 server/server.py core/sample-shoot.json`.

To see it drawn, open <http://127.0.0.1:8765/sim>, paste the token and press Connect. It is a browser simulation of a 480×640 green display, labelled as such on the page; arrow keys and `R` send `next`, `back` and `repeat`. See [sim/README.md](sim/README.md).

## Layout

- `core/` — a shoot is one client, one day, several videos; each video is a list of sections (hook, body, cta), and each section is cut into pages that fit the display. `Prompter` moves a cursor through them.
- `server/` — one process, standard library only. Commands in over HTTP, state out over Server-Sent Events, one bearer token. Plain HTTP, meant for a private, encrypted network such as a tailnet.
- `sim/` — one HTML page that draws the live state as a simulated lens, served by the server at `/sim`.
- `watch/` — SwiftUI controller: Next (also Double Tap), Back, Repeat, crown to change video. Source only.
- `glasses/` — the Rokid client (written, not run on glasses) and what is still to be found out on a device.
- `docs/` — architecture diagram and protocol.

## What will be measured on real hardware

These are open, and the answers will be published here with numbers:

- Can text stay on the display while the camera records with audio?
- Clip length and heat limits while recording.
- What happens to the connection when the display sleeps.
- Whether the watch can reach the server directly or has to relay through the phone.
- Battery life in "terminal" use: display, microphone and Wi-Fi on, camera off.
- How many characters and lines really fit: the page size (28 × 8) is derived from documentation, not measured.

## License

MIT. See [LICENSE](LICENSE).

---

## En español

Un teleprompter para gafas con pantalla, en tu propio servidor y manejado desde un Apple Watch, con una demo que hoy corre en el navegador. La meta: usar esas mismas gafas como terminal de voz de **tu propia IA** (Claude, ChatGPT, Gemini, Grok o un modelo local) en vez del asistente que traen de fábrica. Código abierto.

Está empezando: el modelo de guion, el servidor y la lente simulada funcionan y están probados; el mando del reloj es solo código fuente y el cliente para Rokid está escrito y probado en un portátil, pero nunca ha corrido en unas gafas porque aún no hay unidad. La terminal de voz y los adaptadores de IA no están empezados. Todo lo que se mida en las gafas se publicará aquí, con números y con los fallos.
