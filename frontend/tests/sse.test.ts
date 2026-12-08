import { describe, expect, it } from 'vitest';

import { SseParser } from '@/lib/api/sse';

describe('SseParser', () => {
  it('parses a complete event', () => {
    const parser = new SseParser();

    expect(parser.push('event: status\ndata: {"stage":"retrieving"}\n\n')).toEqual([
      { event: 'status', data: '{"stage":"retrieving"}' },
    ]);
  });

  it('holds a partial event until the rest arrives, even mid-line', () => {
    const parser = new SseParser();

    expect(parser.push('event: sou')).toEqual([]);
    expect(parser.push('rces\ndata: {"count"')).toEqual([]);
    expect(parser.push(':2}\n\n')).toEqual([{ event: 'sources', data: '{"count":2}' }]);
  });

  it('returns several events delivered together, in order', () => {
    const parser = new SseParser();

    const messages = parser.push('event: a\ndata: 1\n\nevent: b\ndata: 2\n\n');

    expect(messages.map((message) => message.event)).toEqual(['a', 'b']);
  });

  it('ignores keep-alive comments', () => {
    const parser = new SseParser();

    expect(parser.push(': keep-alive\n\n')).toEqual([]);
    expect(parser.push(': keep-alive\n\nevent: a\ndata: 1\n\n')).toEqual([
      { event: 'a', data: '1' },
    ]);
  });

  it('accepts CRLF line endings', () => {
    const parser = new SseParser();

    expect(parser.push('event: a\r\ndata: 1\r\n\r\n')).toEqual([{ event: 'a', data: '1' }]);
  });

  it('joins multi-line data with newlines and defaults the event name', () => {
    const parser = new SseParser();

    expect(parser.push('data: one\ndata: two\n\n')).toEqual([
      { event: 'message', data: 'one\ntwo' },
    ]);
  });
});
