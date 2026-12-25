# Glasses client

Status: **not started.** No glasses on hand yet.

The client only has to do one thing: listen to `GET /events` and draw `section.label` and `section.text`.
Planned order:

1. Rokid Glasses, as an AIUI agent (JavaScript, supports SSE) — no APK needed for a first version.
2. Rokid Glasses, as a standalone APK (Android 12), if the agent cannot stay on screen while the camera records.
3. RayNeo X3 Pro, as a standard Android APK.

What is unknown and will be measured, not assumed: whether text can stay on the display while the camera
records with audio, clip length and heat limits, and what happens to the connection when the display sleeps.
