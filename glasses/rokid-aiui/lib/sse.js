// Server-Sent Events parser. No platform APIs: runs the same on the glasses and in Node.
//
// Needed because the server wants an Authorization header and the standard
// `new EventSource(url)` takes none, so the `fetch` transport reads the stream itself
// (see lib/client.js). Follows the WHATWG "event stream interpretation" rules:
// https://html.spec.whatwg.org/multipage/server-sent-events.html#event-stream-interpretation

/**
 * @param {{ onEvent?: (e: {event: string, data: string, id: string}) => void,
 *           onComment?: (text: string) => void,
 *           onRetry?: (ms: number) => void }} handlers
 * @returns {{ feed: (chunk: string) => void, reset: () => void }}
 */
export function createSseParser(handlers = {}) {
  let buffer = '';
  let dataLines = [];
  let eventName = '';
  let lastId = '';
  let first = true;

  function dispatch() {
    if (dataLines.length) {
      handlers.onEvent?.({ event: eventName || 'message', data: dataLines.join('\n'), id: lastId });
    }
    dataLines = [];
    eventName = '';
  }

  function line(text) {
    if (text === '') return dispatch();
    if (text[0] === ':') return handlers.onComment?.(text.slice(1).trimStart());
    const colon = text.indexOf(':');
    const field = colon < 0 ? text : text.slice(0, colon);
    let value = colon < 0 ? '' : text.slice(colon + 1);
    if (value[0] === ' ') value = value.slice(1);
    if (field === 'data') dataLines.push(value);
    else if (field === 'event') eventName = value;
    else if (field === 'id') {
      if (!value.includes('\0')) lastId = value;
    } else if (field === 'retry') {
      if (/^\d+$/.test(value)) handlers.onRetry?.(Number(value));
    }
  }

  return {
    /** Feed decoded text; chunks may split lines, events and CRLF pairs anywhere. */
    feed(chunk) {
      buffer += chunk;
      if (first && buffer.length) {
        if (buffer[0] === '\uFEFF') buffer = buffer.slice(1);
        first = false;
      }
      let start = 0;
      for (let i = 0; i < buffer.length; i++) {
        const ch = buffer[i];
        if (ch !== '\n' && ch !== '\r') continue;
        // A trailing CR may be the first half of a CRLF split across chunks: wait for more.
        if (ch === '\r' && i === buffer.length - 1) break;
        line(buffer.slice(start, i));
        if (ch === '\r' && buffer[i + 1] === '\n') i++;
        start = i + 1;
      }
      buffer = buffer.slice(start);
    },
    /** Forget any half-received event (call when the connection drops). */
    reset() {
      buffer = '';
      dataLines = [];
      eventName = '';
      first = true;
    },
  };
}
