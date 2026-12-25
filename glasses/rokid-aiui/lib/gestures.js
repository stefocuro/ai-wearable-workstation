// Temple touchpad -> teleprompter action. No platform APIs: runs the same on the glasses and in Node.
//
// What is documented: on Rokid Glasses a page receives key events whose `event.code` is one of
// `Backspace` (back), `ArrowUp`, `ArrowDown`, `Enter` (confirm) and the device-specific `GlobalHook`
// ("a touch event from the button on the glasses temple"):
// https://github.com/yodaos-project/AIUI/blob/main/documentation/1-framework/open-agent-format/page-events.en-US.md#rokid-glasses
// The design guide names the physical gestures (slide, tap) but not which code each one sends:
// https://github.com/yodaos-project/AIUI/blob/main/documentation/6-design/interaction.en-US.md
//
// What comes from another developer's device (RV101), not from Rokid: a tap arrives as `Enter`,
// a swipe as `GlobalHook` followed by two arrow keys, a double tap as `Backspace`:
// https://github.com/flaibot/rokid-glasses-bots/blob/main/claude-bot/pages/index/index.ink (MIT; observation only, no code copied)

export const DEFAULT_KEYMAP = {
  // TODO(unverified): which swipe direction sends ArrowDown in AIUI. In a native app, one
  // developer's device log has the forward swipe as DPAD_DOWN and the backward one as DPAD_UP
  // (https://github.com/Noah0025/rode/blob/main/glasses-app/app/src/main/java/com/helm/rode/MainActivity.kt),
  // which is why forward = ArrowDown here. If it is backwards on the glasses, launch with
  // `swapSwipe: true` (lib/config.js) instead of editing this.
  forward: ['ArrowDown'],
  back: ['ArrowUp'],
  tap: ['Enter'],
  // TODO(unverified): `GlobalHook` is not mapped. The doc does not say whether it accompanies
  // or replaces `Enter` for a tap; mapping it blind could fire `repeat` on every swipe.
};

// One swipe may arrive as two arrow keys (see above), so a second one inside this window is dropped.
export const SWIPE_DEBOUNCE_MS = 300;
export const TAP_DEBOUNCE_MS = 400;

/**
 * Turns key-down codes into at most one gesture per physical gesture.
 * @returns {{ read: (code: string) => 'forward'|'back'|'tap'|null, owns: (code: string) => boolean }}
 */
export function createGestureReader({ keymap = DEFAULT_KEYMAP, swapSwipe = false, now = Date.now } = {}) {
  const forward = swapSwipe ? keymap.back : keymap.forward;
  const back = swapSwipe ? keymap.forward : keymap.back;
  let lastSwipe = -Infinity;
  let lastTap = -Infinity;

  return {
    read(code) {
      const t = now();
      if (forward.includes(code) || back.includes(code)) {
        if (t - lastSwipe < SWIPE_DEBOUNCE_MS) return null;
        lastSwipe = t;
        return forward.includes(code) ? 'forward' : 'back';
      }
      if (keymap.tap.includes(code)) {
        if (t - lastTap < TAP_DEBOUNCE_MS) return null;
        lastTap = t;
        return 'tap';
      }
      return null;
    },
    /** True for keys this app handles, so the page cancels the system default for them. */
    owns(code) {
      return forward.includes(code) || back.includes(code) || keymap.tap.includes(code);
    },
  };
}

/**
 * What a gesture does, given where the reader is inside the current section.
 * Swipes turn pages first; at the edge of a section they move the whole prompter.
 * @returns {{type: 'page', page: number} | {type: 'command', command: 'next'|'back'|'repeat'} | null}
 */
export function resolveGesture(gesture, { page, pages }) {
  if (gesture === 'forward') {
    return page < pages - 1 ? { type: 'page', page: page + 1 } : { type: 'command', command: 'next' };
  }
  if (gesture === 'back') {
    return page > 0 ? { type: 'page', page: page - 1 } : { type: 'command', command: 'back' };
  }
  if (gesture === 'tap') return { type: 'command', command: 'repeat' };
  return null;
}
