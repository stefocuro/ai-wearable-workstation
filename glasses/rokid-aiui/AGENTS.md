# Prompter

Shows the current section of a video script (hook, body or call to action) on the glasses while the wearer films.
The script and the position in it come from the wearer's own teleprompter server; this agent only displays them.

## Description

A teleprompter. Open it when the user asks to open Prompter or to show their script.

## How to work

- Show the section label and its text, split into pages that fit the display.
- Swipe on the temple: next or previous page, then next or previous section. Tap: mark the section for a repeat.
- If the server cannot be reached, keep the last text on screen and keep trying to reconnect.
- Do not generate, rewrite or summarise the script. Do not use the microphone or the camera.

## Dependencies

- Network access to the teleprompter server (address and token are given at first launch and kept on the device).
