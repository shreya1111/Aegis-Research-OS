/**
 * Minimal Server-Sent Events parser.
 *
 * `EventSource` cannot send a POST body or an Authorization header, so the query
 * stream is read with `fetch` and parsed here. Only the subset the backend emits
 * is handled: `event:` and `data:` fields, blank-line separators and `:` comments
 * (the keep-alive).
 */

export interface SseMessage {
  event: string;
  data: string;
}

/**
 * Incremental parser: feed it decoded text as it arrives and it returns every
 * message completed so far, keeping any partial message for the next call.
 */
export class SseParser {
  private buffer = '';

  push(text: string): SseMessage[] {
    this.buffer += text.replace(/\r\n?/g, '\n');
    const messages: SseMessage[] = [];

    let boundary = this.buffer.indexOf('\n\n');
    while (boundary !== -1) {
      const block = this.buffer.slice(0, boundary);
      this.buffer = this.buffer.slice(boundary + 2);
      const message = parseBlock(block);
      if (message) messages.push(message);
      boundary = this.buffer.indexOf('\n\n');
    }
    return messages;
  }
}

function parseBlock(block: string): SseMessage | null {
  let event = 'message';
  const data: string[] = [];

  for (const line of block.split('\n')) {
    if (line === '' || line.startsWith(':')) continue;
    const separator = line.indexOf(':');
    const field = separator === -1 ? line : line.slice(0, separator);
    let value = separator === -1 ? '' : line.slice(separator + 1);
    if (value.startsWith(' ')) value = value.slice(1);

    if (field === 'event') event = value;
    else if (field === 'data') data.push(value);
  }

  // A block that held only comments carries no message.
  return data.length === 0 ? null : { event, data: data.join('\n') };
}
