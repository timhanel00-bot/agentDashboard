import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { dispatchEvent, useDashboard } from '../../app/store';
import { AgentMessages } from './AgentMessages';
import { MessageItem } from './MessageList';
import { MessagesView } from './MessagesView';
import { selectMessages, useMessages, type Message } from './store';

function msg(id: string, sender: string, recipients: string[], extra: Partial<Message> = {}): Message {
  return {
    id,
    channel: 'c1',
    sender,
    recipients,
    body: `body ${id}`,
    reply_to: null,
    created_at: `2026-12-04T10:00:0${id.slice(-1)}.000Z`,
    delivery: Object.fromEntries(recipients.map((r) => [r, 'delivered'])),
    ...extra,
  } as Message;
}

const agent = (id: string, name: string) =>
  ({ id, kind: 'agent', name, parent: null, state: 'idle' }) as never;

describe('messages', () => {
  let posted: unknown[] = [];
  beforeEach(() => {
    posted = [];
    useMessages.setState({ byId: {}, rejections: [] });
    useDashboard.setState({
      nodes: { a: agent('a', 'alice'), b: agent('b', 'bob') },
      channels: { c1: { id: 'c1', name: 'A', kind: 'static', open: true, opened_by: null, expires_at: null, project: 'p1', peer_project: null, options: { direction: 'both', files: true, max_file_mb: 20, paused: false } } },
    });
    vi.stubGlobal(
      'fetch',
      vi.fn(async (req: Request) => {
        if (req.method === 'POST') {
          const body = (await req.json()) as { target: string; body: string };
          posted.push(body);
          const sent = msg('m9', 'user', ['a', 'b'], { body: body.body });
          return new Response(JSON.stringify(sent), { status: 201, headers: { 'content-type': 'application/json' } });
        }
        const list = [msg('m1', 'a', ['b']), msg('m2', 'b', ['a'], { channel: null })];
        return new Response(JSON.stringify(list), { status: 200, headers: { 'content-type': 'application/json' } });
      }),
    );
  });
  afterEach(() => vi.unstubAllGlobals());

  it('filters by agent and channel in order', () => {
    const byId = { x: msg('m2', 'b', ['a']), y: msg('m1', 'a', ['b']), z: msg('m3', 'user', ['b'], { channel: null }) };
    expect(selectMessages(byId).map((m) => m.id)).toEqual(['m1', 'm2', 'm3']);
    expect(selectMessages(byId, { agent: 'a' }).map((m) => m.id)).toEqual(['m1', 'm2']);
    expect(selectMessages(byId, { channel: 'c1', agent: 'user' })).toEqual([]);
  });

  it('shows the log, updates live and sends as the user', async () => {
    render(<MessagesView params={{}} />);
    await screen.findByText('body m1');
    expect(screen.getByText('alice → bob')).toBeTruthy();
    act(() => {
      dispatchEvent({ type: 'message', ts: 'now', data: msg('m3', 'a', ['b'], { body: 'live one' }) });
    });
    expect(screen.getByText('live one')).toBeTruthy();
    act(() => {
      dispatchEvent({
        type: 'message.delivery',
        ts: 'now',
        data: msg('m3', 'a', ['b'], { body: 'live one', delivery: { b: 'read' } }),
      });
    });
    expect(screen.getAllByText('read').length).toBe(1);
    fireEvent.change(screen.getByLabelText('Recipient'), { target: { value: 'c1' } });
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'hello team' } });
    fireEvent.click(screen.getByText('Send'));
    await waitFor(() => expect(posted).toEqual([{ target: 'c1', body: 'hello team', reply_to: null, project: null }]));
    await screen.findByText('hello team');
  });

  it('lists one agent’s messages relative to it', async () => {
    render(<AgentMessages agentId="a" />);
    await screen.findByText('to bob');
    expect(screen.getByText('from bob')).toBeTruthy();
  });

  it('shows a broadcast once, with the number of recipients', () => {
    const many = ['b', 'c', 'd', 'e'];
    render(
      <ul>
        <MessageItem message={msg('m7', 'a', many, { broadcast: true, channel: null })} />
        <MessageItem message={msg('m8', 'a', many, { broadcast: true, channel: null })} perspective="b" />
      </ul>,
    );
    expect(screen.getByText('alice → broadcast to 4 agents')).toBeTruthy();
    expect(screen.getByText('from alice (broadcast)')).toBeTruthy();
    expect(screen.getAllByTitle('broadcast')).toHaveLength(2);
  });
});
