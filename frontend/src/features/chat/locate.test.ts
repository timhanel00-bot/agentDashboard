import { describe, expect, it } from 'vitest';
import type { TranscriptEntry } from '../../api/types';
import { itemForSeq, locateMessage } from './locate';
import type { ChatMessage } from './store';
import { buildTranscript } from './transcript';

const entry = (seq: number, ts: string, kind: TranscriptEntry['kind'], data: Record<string, unknown>): TranscriptEntry => ({
  seq,
  agent: 'rcv',
  session_id: 's',
  ts,
  kind,
  data,
});

// Shapes as observed live from WP-C (message event and the nudge prompt it causes).
const items = buildTranscript([
  entry(1, '2026-12-04T12:56:00.000Z', 'user_message', { text: 'hi', source: 'user' }),
  entry(2, '2026-12-04T12:56:01.000Z', 'agent_text', { text: 'sent it' }),
  entry(3, '2026-12-04T12:56:30.000Z', 'user_message', {
    text: '[network] 1 new message(s) on channel A from snd\n\n--- message other from snd on A ---\nfirst',
    source: 'message',
  }),
  entry(4, '2026-12-04T12:56:34.018Z', 'user_message', {
    text: '[network] 1 new message(s) on channel A from snd\n\n--- message yd826rawms from snd on A ---\nhello',
    source: 'message',
  }),
]).items;

const message = (over: Partial<ChatMessage>): ChatMessage => ({
  id: 'yd826rawms',
  channel: 'c',
  sender: 'snd',
  recipients: ['rcv'],
  body: 'hello',
  created_at: '2026-12-04T12:56:34.014Z',
  ...over,
});

describe('locateMessage', () => {
  it('finds the nudge that delivered a received message by its id', () => {
    expect(locateMessage(items, message({}), 'rcv')).toBe(4);
  });
  it('falls back to the first network prompt after it', () => {
    expect(locateMessage(items, message({ id: 'zzz', body: 'unknown', created_at: '2026-12-04T12:56:20.000Z' }), 'rcv')).toBe(3);
  });
  it('places a sent message in the turn that sent it', () => {
    expect(locateMessage(items, message({ sender: 'rcv', recipients: ['snd'], created_at: '2026-12-04T12:56:02.000Z' }), 'rcv')).toBe(2);
  });
  it('returns null when the loaded transcript does not reach it', () => {
    expect(locateMessage(items, message({ sender: 'rcv', created_at: '2026-12-01T00:00:00.000Z' }), 'rcv')).toBeNull();
    expect(itemForSeq(items, 0)).toBeNull();
    expect(itemForSeq(items, 2)?.seq).toBe(2);
  });
});
