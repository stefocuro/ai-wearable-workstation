<script type="application/json" def>
{
  "navigationBarTitleText": "Prompter",
  "disableScroll": true
}
</script>

<script setup>
// Teleprompter page for Rokid Glasses (monochrome green display), as an AIUI agent.
// NEVER RUN ON GLASSES: written against the AIUI documentation only. Every Rokid/AIUI call
// below carries the page it comes from; anything the documentation does not settle is marked
// TODO(unverified). The logic with no platform calls lives in lib/ and is tested in Node.
//
// Single-file page format (<script def>, <script setup>, <page>, <style>) and `disableScroll`:
// https://github.com/yodaos-project/AIUI/blob/main/documentation/1-framework/open-agent-format/page-definition.en-US.md

// `import wx from 'wx'` as in the official SSE sample:
// https://github.com/yodaos-project/AIUI/blob/main/samples/capabilities/pages/network_sse/index.ink
import wx from 'wx';
// Relative ES module imports with the .js extension:
// https://github.com/yodaos-project/AIUI/blob/main/documentation/1-framework/open-agent-format/module.en-US.md
import { resolveSettings, isConfigured } from '../../lib/config.js';
import { createPrompterClient } from '../../lib/client.js';
import { createGestureReader, resolveGesture } from '../../lib/gestures.js';
import { PROFILES, metrics, textCols } from '../../lib/paginate.js';

const STATUS_TEXT = {
  connecting: 'connecting…',
  retrying: 'reconnecting…',
  unauthorized: 'wrong token · tap to retry',
  stopped: '',
  live: '',
};

export default {
  data: {
    view: 'setup', // 'setup' | 'prompt'
    message: 'Starting…',
    label: '',
    position: '',
    lines: [],
    pageInfo: '',
    status: '',
    debugLine: '',
  },

  // Lifecycle order onLoad -> onShow -> onReady, later onHide/onShow, finally onUnload:
  // https://github.com/yodaos-project/AIUI/blob/main/documentation/1-framework/open-agent-format/page-lifecycle.en-US.md
  onLoad(query) {
    // localStorage (Web Storage API):
    // https://github.com/yodaos-project/AIUI/blob/main/documentation/3-api/storage-api.en-US.md
    this.settings = resolveSettings(query || {}, localStorage);
    this.gestures = createGestureReader({ swapSwipe: this.settings.swapSwipe });
    this.state = null;
    this.sectionKey = '';
    this.link = 'stopped';
    this.keyLog = [];
    this.grid = this.measure();
    if (this.settings.debug) this.renderDebug();

    if (!isConfigured(this.settings)) {
      this.client = null;
      this.setData({
        view: 'setup',
        message: 'Not set up. Launch once with url and token (see README).',
      });
      return;
    }

    this.client = createPrompterClient({
      baseUrl: this.settings.url,
      token: this.settings.token,
      transport: this.settings.transport,
      onState: (state) => this.applyState(state),
      onStatus: (status) => this.applyStatus(status),
      deps: {
        // wx.createEventSource({ url, method, header }):
        // https://github.com/yodaos-project/AIUI/blob/main/documentation/3-api/network/event-source.en-US.md
        createEventSource: (options) => wx.createEventSource(options),
      },
    });
    this.setData({ view: 'setup', message: 'Connecting…' });
  },

  onShow() {
    this.client?.start();
  },

  // "Use it to pause timers, animations, polling, and other work needed only while the page is visible":
  // https://github.com/yodaos-project/AIUI/blob/main/documentation/3-api/framework/page.en-US.md
  // The server sends the current state (section and page) on every connect, so nothing is lost by closing here.
  // TODO(unverified): whether onHide fires when the display sleeps during a shoot, and whether the
  // page gets onShow again by itself afterwards.
  onHide() {
    this.client?.stop();
  },

  onUnload() {
    this.client?.stop();
  },

  // onNetworkStatus(event) with event.online; the doc says a route change can break open streams
  // and to recreate them when the network recovers:
  // https://github.com/yodaos-project/AIUI/blob/main/documentation/1-framework/open-agent-format/page-events.en-US.md
  // A stream that still reads as 'live' may be the broken one, so it is recreated too. Only a
  // client that was stopped on purpose (hidden page, wrong token) is left alone.
  onNetworkStatus(event) {
    if (event && event.online && this.client && this.link !== 'unauthorized' && this.link !== 'stopped') {
      this.client.start();
    }
  },

  // ------------------------------------------------------------------ input

  // onKeyDown / onKeyUp with event.code = Backspace | ArrowUp | ArrowDown | Enter | GlobalHook:
  // https://github.com/yodaos-project/AIUI/blob/main/documentation/1-framework/open-agent-format/page-events.en-US.md#rokid-glasses
  onKeyDown(event) {
    this.noteKey('d', event);
    const gesture = this.gestures.read(event.code);
    if (!gesture) return;
    if (!this.client) return;

    if (this.link === 'unauthorized' || this.link === 'stopped') {
      if (gesture === 'tap') this.client.start();
      return;
    }
    // The page cursor lives on the server: a swipe is `next` / `back` and the new page comes
    // back on the stream, the same one the watch moves.
    const command = resolveGesture(gesture);
    if (!command) return;
    this.client.send(command).catch(() => {
      this.setData({ status: 'not sent · no connection' });
    });
  },

  // The system's default for ArrowUp/ArrowDown (scroll the root view) and Enter (navigation mode)
  // runs on key-up unless the page calls event.preventDefault() there (same doc page, "Interception Mechanism").
  // Backspace is left alone on purpose: its default closes the agent, which is the way out.
  onKeyUp(event) {
    this.noteKey('u', event);
    if (this.gestures.owns(event.code)) event.preventDefault();
  },

  noteKey(phase, event) {
    if (!this.settings.debug) return;
    this.keyLog = this.keyLog.concat(`${phase}:${event.code || '?'}`).slice(-4);
    this.renderDebug();
  },

  // ------------------------------------------------------------------ drawing
  //
  // The template below uses <view>, <text>, {{ }} binding, ink:if / ink:else and ink:for + ink:key:
  // https://github.com/yodaos-project/AIUI/blob/main/documentation/2-components/view.en-US.md
  // https://github.com/yodaos-project/AIUI/blob/main/documentation/2-components/text.en-US.md
  // https://github.com/yodaos-project/AIUI/blob/main/documentation/1-framework/wxml/conditional-rendering.en-US.md
  // https://github.com/yodaos-project/AIUI/blob/main/documentation/1-framework/wxml/list-rendering.en-US.md

  measure() {
    // window.innerWidth / window.innerHeight, "the current viewport dimensions in pixels":
    // https://github.com/yodaos-project/AIUI/blob/main/documentation/3-api/window.en-US.md
    // TODO(unverified): what these return for a full-screen page on the green display. The
    // monochrome spec caps content at 480x352; Rokid's native guide gives 480x640 with content
    // in y 80..560. If the numbers are missing, the 480x352 spec is used.
    const width = Number(window.innerWidth);
    const height = Number(window.innerHeight);
    const measured = width > 0 && height > 0;
    const profile = measured
      ? { width, height, insetTop: 0, insetBottom: 0 }
      : PROFILES['aiui-green'];
    return { ...metrics(profile), width: profile.width, height: profile.height, measured };
  },

  // The only way anything reaches the screen: states from the stream (or the poll), in order.
  applyState(state) {
    this.sectionKey = `${state.video.index}/${state.section.index}/${state.repeats}`;
    this.state = state;
    this.render();
  },

  applyStatus(status) {
    this.link = status;
    if (this.state) {
      // Keep the script on screen while the link is down: the reader is mid-take.
      this.setData({ status: STATUS_TEXT[status] || '' });
    } else {
      this.setData({ view: 'setup', message: STATUS_TEXT[status] || 'Connecting…' });
    }
  },

  render() {
    const { section, video, page, at_end: atEnd } = this.state;
    const parts = [];
    if (page.of > 1) parts.push(`page ${page.index}/${page.of}`);
    if (atEnd) parts.push('end');
    // The server cuts pages for a fixed grid (PROMPTER_PAGE_COLS x PROMPTER_PAGE_ROWS). If this
    // display holds less, the overflow is clipped: say so instead of hiding it.
    const tooBig = page.lines.length > this.grid.rows || page.lines.some((t) => textCols(t) > this.grid.cols);
    if (tooBig) parts.push('page > display');
    // this.setData(patch): https://github.com/yodaos-project/AIUI/blob/main/documentation/3-api/framework/page.en-US.md
    this.setData({
      view: 'prompt',
      label: section.label,
      position: `${section.index}/${section.of} · video ${video.index}/${video.of}`,
      lines: page.lines.map((t, i) => ({ id: `${this.sectionKey}-${page.index}-${i}`, t: t || ' ' })),
      pageInfo: parts.join(' · '),
      status: STATUS_TEXT[this.link] || '',
    });
  },

  renderDebug() {
    const g = this.grid;
    this.setData({
      debugLine: `${g.width}x${g.height}${g.measured ? '' : '?'} ${g.cols}c ${g.rows}r ${this.keyLog.join(' ')}`,
    });
  },
};
</script>

<page>
  <view class="screen">
    <view class="setup" ink:if="{{view === 'setup'}}">
      <text class="setup-title">Prompter</text>
      <text class="setup-text">{{message}}</text>
    </view>

    <view class="prompt" ink:else>
      <view class="header">
        <text class="label">{{label}}</text>
        <text class="position">{{position}}</text>
      </view>
      <view class="body">
        <text class="line" ink:for="{{lines}}" ink:key="id">{{item.t}}</text>
      </view>
      <view class="footer">
        <text class="page-info">{{pageInfo}}</text>
        <text class="status">{{status}}</text>
      </view>
    </view>

    <text class="debug" ink:if="{{debugLine}}">{{debugLine}}</text>
  </view>
</page>

<style>
/* One green channel over black (black is transparent on the lens); hierarchy by opacity, not hue.
   Tokens (#40ff5e, its 60% and 40% tiers, monospace) from the monochrome spec:
   https://github.com/yodaos-project/AIUI/blob/main/documentation/6-design/visual/monochrome.en-US.md
   Sizes here must match STYLE in lib/paginate.js. */
.screen {
  width: 100%;
  height: 100%;
  box-sizing: border-box;
  padding: 10px 16px;
  display: flex;
  flex-direction: column;
  background: #000000;
  color: #40ff5e;
  font-family: monospace;
}

.setup {
  display: flex;
  flex-direction: column;
}

.setup-title {
  font-size: 24px;
  line-height: 32px;
  font-weight: 700;
}

.setup-text {
  font-size: 18px;
  line-height: 26px;
  color: rgba(64, 255, 94, 0.6);
}

.prompt {
  display: flex;
  flex-direction: column;
  flex: 1;
}

.header {
  height: 26px;
  display: flex;
  flex-direction: row;
  justify-content: space-between;
}

.label {
  font-size: 18px;
  line-height: 26px;
  font-weight: 700;
  color: rgba(64, 255, 94, 0.6);
}

.position {
  font-size: 13px;
  line-height: 26px;
  color: rgba(64, 255, 94, 0.6);
}

.body {
  flex: 1;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.line {
  height: 34px;
  font-size: 26px;
  line-height: 34px;
  white-space: nowrap;
  overflow: hidden;
  color: #40ff5e;
}

.footer {
  height: 20px;
  display: flex;
  flex-direction: row;
  justify-content: space-between;
}

.page-info,
.status {
  font-size: 13px;
  line-height: 20px;
  color: rgba(64, 255, 94, 0.6);
}

.debug {
  font-size: 11px;
  line-height: 14px;
  color: rgba(64, 255, 94, 0.4);
}
</style>
