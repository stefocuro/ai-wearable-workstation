# Rokid Glasses client (native APK) — plan only

Status: **no code.** This is the plan for a standalone Android app on the glasses, to be built only if the
AIUI agent in [`../rokid-aiui`](../rokid-aiui) cannot do the one thing it probably cannot: keep the script
on the display **while the camera records**.

Nothing here has been tried on glasses. Each claim says where it comes from.

## Why an APK at all

| Need | AIUI agent | APK |
|---|---|---|
| Text on the display from `/events` | Yes (written) | Yes |
| Record video with sound while the text is showing | Unknown; nobody shows it | Plausible: one app owns both the screen and the camera |
| Keep the display on during a take | No documented way found | `FLAG_KEEP_SCREEN_ON` (used by rode and Rokid-Live-Studio) |
| Survive the display turning off | Agent Workers are `instant` or `foreground` only | Foreground service |
| Install without a cable | Yes (Hi Rokid) | From the phone with the CXR-L SDK, or ADB with the development cable |
| Reach a tailnet address | Through the phone, glasses' Wi-Fi off | Not directly: the glasses have no Tailscale client |

The last row is the price: with an APK on the glasses' own Wi-Fi, the server needs an address the glasses
can reach (same LAN, or a public HTTPS endpoint), not a tailnet-only one.

## Platform facts

From Rokid's "bare-metal" guide 1.0.0 (5 Jun 2026), taken from my own notes on it. The page
is rendered by script and could not be re-read while writing this, so treat these as second-hand until checked:
<https://custom.rokid.com/prod/rokid_web/ff28c865a9634876be98cbc293588460/pc/us/index.html>

- YodaOS-Sprite is Android 12 (API 31), Go edition. `minSdk 31` in the official sample.
- App area 480 × 640 px; keep content between y = 80 and y = 560. One green channel; black is transparent.
- CameraX `VideoCapture` can record MP4 **without a preview**. The official sample records video only;
  sound is captured separately with `AudioRecord` (8 channels at 16 kHz: 2 processed, 4 raw microphones,
  2 echo reference).
- ADB needs the development cable (the charging cable carries no data) and the switch in the phone app.

From community code read for this plan (commit dates in the table below):

- Touchpad key codes in a native app: tap = `KEYCODE_ENTER`, double tap = `KEYCODE_BACK`, swipes =
  `KEYCODE_DPAD_LEFT/RIGHT` followed by `DPAD_UP/DOWN`; long press and the temple button are taken by
  the system and never reach the app (Rokid_Claude `Gestures.kt`, "tested on a real device"; rode `MainActivity.kt`).
- The glasses' Wi-Fi turns off when idle and an ordinary app cannot turn it back on (rode README).
- The system has no Android text-to-speech service (rode manifest comment).

## Plan

One activity, one foreground service, no phone app.

1. **Display.** A single `Activity`, portrait, black background, `FLAG_KEEP_SCREEN_ON`. Draw the label and
   `page.lines` from the server ([protocol](../../docs/protocol.md)), with the server started for this
   display's grid (profile `rokid-480x640` in `../rokid-aiui/lib/paginate.js`: 28 columns × 12 rows at 26 px,
   to be measured). No wrapping code on the glasses.
2. **Connection.** OkHttp with `readTimeout(0)` on `GET /events`, bearer token, same reconnect rules as
   `../rokid-aiui/lib/client.js` (backoff 1-2-4-8-10 s, 40 s watchdog, stop on 401). `POST /cmd/<command>` for
   the touchpad; draw only what the stream delivers, never the answer to a command.
3. **Recording.** CameraX `VideoCapture` bound without a `Preview` use case; start when the first section of a
   video shows, stop on its `cta` or on `next_video` / `prev_video`. File name from client, date, video title and take number.
   Sound: first try `Recorder` with audio enabled; if the glasses refuse, record `AudioRecord` to a
   separate track and mux afterwards (the official sample's route).
4. **Foreground service** of type `camera|microphone`, started from the activity while it is visible
   (Android 12 forbids starting a camera or microphone foreground service from the background). It owns the
   recording and the connection so a display timeout does not end the take.
5. **Controls.** Tap = `repeat`, swipes = `next` / `back` (the server turns pages first), double tap = stop the take and exit.
6. **Settings.** Server address and token entered once; not compiled into the APK. rode injects them over
   ADB with a broadcast; Rokid_Claude scans a QR code. Either works; neither is chosen yet.

### Permissions

| Permission | Why |
|---|---|
| `INTERNET`, `ACCESS_NETWORK_STATE` | Server connection |
| `CAMERA` | Recording |
| `RECORD_AUDIO` | Sound |
| `FOREGROUND_SERVICE` | Service that outlives a display timeout (the `FOREGROUND_SERVICE_CAMERA` / `_MICROPHONE` permissions only exist from API 34; needed if `targetSdk` ≥ 34) |
| `WAKE_LOCK` | Keep the CPU up during a take |
| `android:usesCleartextTraffic="true"` (or a network security config for one host) | Only if the server stays on plain `http://` |

No storage permission: record into the app's own directory or through `MediaStore`. The official sample uses
`MANAGE_EXTERNAL_STORAGE`; avoid it.

## Community code to learn from

Read on 25 Dec 2026. "Reuse" means copying or adapting code; reading for ideas is always fine.

| Repository | Commit read | Licence | Useful for | Reuse |
|---|---|---|---|---|
| [Noah0025/rode](https://github.com/Noah0025/rode) | `701eca8` (14 Aug 2026) | Apache-2.0 | SSE over OkHttp, key handling, `FLAG_KEEP_SCREEN_ON`, partial wake lock, settings over ADB | Yes, keeping its notices and marking changes |
| [williamlzz/Rokid_Claude](https://github.com/williamlzz/Rokid_Claude) | `7506064` (8 Aug 2026) | MIT | Gesture mapping from a real device, blanking the display, QR setup, Compose HUD | Yes, keeping the copyright notice |
| [Anezium/Rokid-Live-Studio](https://github.com/Anezium/Rokid-Live-Studio) (`glasses-helper/`) | `2af9dde` (4 Oct 2026) | Apache-2.0, with `NOTICE` | Camera2 → H.264 at 1280 × 720, 24 fps; `AudioRecord` trying `CAMCORDER` then `MIC`; rotate-and-crop handling | Yes, carrying its `NOTICE` |
| [Warlock94/WarlockCamera](https://github.com/Warlock94/WarlockCamera) | `9a23eac` (27 Sep 2026) | **None declared** | `MediaRecorder` with `VideoSource.SURFACE` + `AudioSource.MIC` (H.264 30 fps + AAC); a `camera` foreground service; camera-button broadcasts | **No.** Without a licence it cannot be copied or adapted. Its own README says the APK was not tested on a physical RV101 |
| [flaibot/rokid-glasses-bots](https://github.com/flaibot/rokid-glasses-bots) | `0773b51` (5 Oct 2026) | MIT | AIUI, not Android: paging instead of scrolling, the Tailscale-through-the-phone route | Ideas already used in `../rokid-aiui` |
| [yodaos-project/AIUI](https://github.com/yodaos-project/AIUI) | `d776e67` (24 Dec 2026) | README says Apache 2.0; no `LICENSE` file in the repository | AIUI documentation and samples | Documentation only |
| [yodaos-project/aiui-mcpkit](https://github.com/yodaos-project/aiui-mcpkit) | `fddc475` (29 Oct 2026) | No `LICENSE` file | Not needed here: it turns AIUI pages into MCP Apps for desktop agents | No |
| [Anezium/awesome-rokid](https://github.com/Anezium/awesome-rokid) | README of 25 Dec 2026 | CC-BY-4.0 | Index of everything else. Still lists no open teleprompter; lists [InkLab](https://github.com/1977744311/inklab), a local workbench for the AIUI engine (not tried) | Link to it |

Nothing from these repositories is in this one.

## Questions only a pair of glasses can answer

1. Does the display keep showing text while CameraX records? With sound?
2. Is there a clip length limit for a third-party app (the system camera stops at about 10 minutes, per a secondary source)?
3. Heat and battery over a 20-minute shoot with display, camera and Wi-Fi on (210 mAh battery).
4. Does the green text show in the recording, or in the lens from the outside, enough to matter?
5. What happens to the connection and the recording when the display times out or the glasses are taken off?
6. Does a foreground service keep Wi-Fi alive, given that an app cannot switch it back on?
7. Which microphone source gives usable voice: `MIC`, `CAMCORDER`, or the 8-channel raw capture?
