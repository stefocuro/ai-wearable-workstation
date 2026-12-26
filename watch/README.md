# Apple Watch controller

Status: **source only, not built yet.** Two Swift files written against the server's HTTP contract. No Xcode project, never run on a watch.

- `PrompterClient.swift`: the HTTP client (`/state`, `/cmd/<command>`, bearer token).
- `ContentView.swift`: one screen. Next (also Double Tap), Back, Repeat, and the Digital Crown to change video.
  Next and Back turn the pages of a long section before they change section; the server keeps that cursor
  ([protocol](../docs/protocol.md)). Requests are sent one at a time, so a slow answer cannot undo a later tap.

Open questions this controller has to answer on real hardware:

1. Can the watch reach the server directly over the tailnet, or does it have to relay through the iPhone (WatchConnectivity)?
2. How long does watchOS keep the app responsive with the wrist down during a shoot?
3. Is Double Tap reliable while the same hand holds a light?
