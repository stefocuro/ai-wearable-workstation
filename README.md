# AI Wearable Workstation

A self-hosted teleprompter for smart glasses, moved from an Apple Watch, with a demo you can run in a browser today. The goal it is built towards: the same glasses as a voice terminal for **your own AI** — Claude, ChatGPT, Gemini, Grok or a local model — instead of the assistant they ship with. Open source.

What exists: the script model, the server and a browser simulation of the lens work and are tested. So does the server side of the terminal: a question comes in as text and the answer goes out in pages, from canned answers or from Claude with MCP tools. The Claude adapter has only been tested against a local stand-in for the API. Nothing listens to a microphone yet. The Rokid client and the watch controller are written but have never run on a device. See [Status](#status).

![Real server on the left, simulated lens on the right](docs/demo.gif)

*Real server and real `curl` commands; the lens is a browser simulation ([`sim/`](sim/)), not a capture from glasses. I don't have the glasses yet.*

![Architecture](docs/architecture.png)

*The diagram is the target design. The voice input in it is not built yet, and the glasses client only shows the teleprompter.*

## Why

I shoot content for clients on location with a camera in one hand and a light in the other. The script lives on my phone, in my pocket. Every time I need the next line I stop, put something down and take the phone out.

The scripts already exist: each client has a content calendar, and the day's hooks, body and call to action are written the day before. This project puts the current section in front of my eyes and lets me move through it from my wrist.

## Bring your own AI

Glasses with a display ship with one assistant, chosen by the manufacturer. Developers already have their own: an agent with their tools, their files and their accounts behind it. This project is the piece in between.

The glasses and the watch only speak plain HTTP and live events to a small server you run yourself. The assistant sits behind that server as an adapter, so swapping models does not touch the glasses or the watch. The first adapter is Claude with MCP tools, because that is what I run every day; the [interface](assistant/adapter.py) is four methods and is meant for any model with an API, including one running on your own machine. See [assistant/README.md](assistant/README.md).

## Status

Early. Nothing here has run on glasses yet.

| Part | Status |
|---|---|
| `core/` script model, pages and cursor | Works, 15 tests |
| `server/` HTTP + live events | Works, 19 tests |
| `sim/` simulated lens in a browser | Works; a simulation, not glasses |
| `watch/` Apple Watch controller | Source only, not built |
| `glasses/rokid-aiui/` Rokid Glasses client | Written against the official AIUI docs, 51 tests on a laptop, never run on glasses |
| `assistant/` terminal: question in, paged answer out, permission before a tool acts | Works with canned answers, 12 tests |
| `assistant/` Claude + MCP adapter | 20 tests with the real SDKs and a real MCP server, against a local stand-in for the Claude API; never run against the real one |
| Voice input (speech to text), terminal view on the glasses client, other models | Not started |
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

### Try the terminal

Canned answers, nothing to install, no cost:

```bash
PROMPTER_ASSISTANT=simulated python3 server/server.py core/sample-shoot.json
```

Open <http://127.0.0.1:8765/sim/terminal>, paste the token, connect and ask something; a question with the word "task" shows how a tool asks for permission. To connect Claude and your MCP servers, see [assistant/README.md](assistant/README.md).

## Layout

- `core/` — a shoot is one client, one day, several videos; each video is a list of sections (hook, body, cta), and each section is cut into pages that fit the display. `Prompter` moves a cursor through them.
- `server/` — one process, standard library only. Commands in over HTTP, state out over Server-Sent Events, one bearer token. Plain HTTP, meant for a private, encrypted network such as a tailnet.
- `assistant/` — the terminal: one question at a time, the answer cut into pages, and the adapters (canned, Claude + MCP).
- `sim/` — two HTML pages that draw the live state as a simulated lens: the teleprompter at `/sim`, the terminal at `/sim/terminal`.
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

Está empezando: el modelo de guion, el servidor y la lente simulada funcionan y están probados; el mando del reloj es solo código fuente y el cliente para Rokid está escrito y probado en un portátil, pero nunca ha corrido en unas gafas porque aún no hay unidad. La terminal ya funciona por el lado del servidor: recibe la pregunta en texto y devuelve la respuesta por páginas, con respuestas de prueba o con Claude y herramientas MCP (probado contra una imitación local de la API, todavía no contra la real). Falta la entrada por voz y la vista de la terminal en las gafas. Todo lo que se mida en las gafas se publicará aquí, con números y con los fallos.
