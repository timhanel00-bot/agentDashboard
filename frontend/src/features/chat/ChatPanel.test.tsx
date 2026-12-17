import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentNode, QueueEntry, TranscriptEntry } from '../../api/types';
import { dispatchEvent, useDashboard } from '../../app/store';
import { ChatPanel } from './ChatPanel';
import { QueueList } from './Composer';
import { useChat, wireChatEvents } from './store';

const agent: AgentNode = {
  id: 'a1',
  kind: 'agent',
  name: 'worker',
  parent: null,
  position: { x: 0, y: 0 },
  preset: null,
  project: 'p1',
  preset_applied: true,
  role_instructions: '',
  runtime: 'fake',
  runtime_options: {},
  runtime_ref: null,
  agent_cli: 'claude',
  model: null,
  thinking: null,
  effort: null,
  model_inherited: false,
  thinking_inherited: false,
  unrestricted: false,
  options: { wake_interval_s: 0, wake_prompt: '', wake_for_bridges: false, autocompact: { enabled: true, threshold: 0.5 }, coordinator: false, manager: false, cross_project: false, rank: null, spawns: null, plan_mode: false },
  capabilities: [],
  skills: [],
  bridge_targets: [],
  state: 'working',
  session_id: 's',
  session_cli: null,
  error: null,
};

const q = (id: string, text: string, source: QueueEntry['source'] = 'user'): QueueEntry => ({
  id,
  agent: 'a1',
  text,
  source,
  created_at: '2026-01-01T00:00:00Z',
});

const entry = (seq: number, kind: TranscriptEntry['kind'], data: Record<string, unknown>): TranscriptEntry => ({
  seq,
  agent: 'a1',
  session_id: 's',
  ts: '2026-01-01T00:00:00Z',
  kind,
  data,
});

type Handler = (url: URL, init: Request) => unknown;
let routes: Record<string, Handler>;
let calls: { method: string; url: string; body?: unknown }[];

function json(body: unknown, status = 200) {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

beforeEach(() => {
  calls = [];
  routes = {
    'GET /api/agents/a1/history': () => ({
      entries: [
        entry(1, 'user_message', { text: 'build it', source: 'user' }),
        entry(2, 'agent_thought', { text: 'secret plan' }),
        entry(3, 'tool_call', { id: 't', title: 'make', status: 'pending' }),
        entry(4, 'permission_request', { id: 'p1', title: 'run make install', options: [{ id: 'allow', label: 'Allow', kind: 'allow_once' }, { id: 'reject', label: 'Reject', kind: 'reject_once' }] }),
      ],
      has_more: false,
    }),
    'GET /api/agents/a1/status': () => ({ queue: [q('e1', 'next please'), q('e2', '[network] 1 new message', 'message')], current: q('c', 'build it') }),
    'GET /api/agents/a1/context': () => ({ agent: 'a1', used: 120000, size: 200000, ratio: 0.6, estimated: false, enabled: true, threshold: 0.5, last_compaction: null, scheduled: false }),
    'GET /api/messages': () => [{ id: 'm1', channel: 'c1', sender: 'b2', recipients: ['a1'], body: 'please review', created_at: '2026-01-01T00:00:00Z' }],
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: Request | string) => {
      const req = typeof input === 'string' ? new Request(new URL(input, 'http://127.0.0.1')) : input;
      const url = new URL(req.url);
      const key = `${req.method} ${url.pathname}`;
      const body = req.method === 'GET' ? undefined : await req.text();
      calls.push({ method: req.method, url: url.pathname, body: body ? JSON.parse(body) : undefined });
      const handler = routes[key];
      if (!handler) return json(req.method === 'GET' ? { detail: 'not found' } : undefined, req.method === 'GET' ? 404 : 204);
      return json(handler(url, req));
    }),
  );
  useDashboard.setState({ nodes: { a1: agent, b2: { ...agent, id: 'b2', name: 'reviewer' } }, channels: { c1: { id: 'c1', name: 'A', kind: 'static', open: true, opened_by: null, project: 'p1', peer_project: null } } as never });
  useChat.setState({ chats: {}, open: {} });
  wireChatEvents();
});
afterEach(() => vi.unstubAllGlobals());

describe('QueueList', () => {
  it('shows the running prompt and queued entries with their source, and removes one', async () => {
    render(<QueueList agentId="a1" queue={[q('e1', 'first'), q('e2', 'nudge', 'message'), q('e3', 'tick', 'wake')]} current={q('c', 'running now')} />);
    const rows = screen.getAllByTestId('queued');
    expect(rows.map((r) => r.textContent)).toEqual(['#1Youfirst', '#2Network messagenudge', '#3Wake timertick']);
    expect(screen.getByText('running now')).toBeTruthy();
    fireEvent.click(within(rows[1]).getByLabelText('Remove from queue'));
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.url === '/api/agents/a1/queue/e2')).toBe(true));
  });

  it('renders nothing for an empty queue', () => {
    const { container } = render(<QueueList agentId="a1" queue={[]} current={null} />);
    expect(container.textContent).toBe('');
  });
});

describe('ChatPanel', () => {
  it('renders transcript, queue, context, pending permission and messages', async () => {
    render(<ChatPanel agentId="a1" />);
    await screen.findByText('build it', { selector: '.ad-chat-prompt__text' });
    // Thoughts are collapsed by default.
    expect(screen.queryByText('secret plan', { selector: '.ad-chat-thought__text' })).toBeNull();
    expect(screen.getByText('Thinking')).toBeTruthy();
    expect(screen.getByText('make')).toBeTruthy();
    expect(await screen.findByText(/120k \/ 200k/)).toBeTruthy();
    expect(screen.getAllByTestId('queued')).toHaveLength(2);
    expect(await screen.findByText('please review')).toBeTruthy();
    expect(screen.getByText('reviewer')).toBeTruthy();
    // The permission is in the transcript and in the banner above the composer.
    const banner = screen.getByRole('alert');
    fireEvent.click(within(banner).getByText('Allow'));
    await waitFor(() =>
      expect(calls.find((c) => c.url === '/api/agents/a1/permission')?.body).toEqual({ request_id: 'p1', choice: 'allow' }),
    );
  });

  it('applies live events, updates tool rows in place and queues while busy', async () => {
    render(<ChatPanel agentId="a1" />);
    await screen.findByText('make');
    act(() => {
      dispatchEvent({ type: 'session.event', ts: '', data: entry(5, 'tool_update', { id: 't', status: 'completed', output: 'built' }) });
      dispatchEvent({ type: 'session.event', ts: '', data: entry(6, 'agent_text', { text: 'All **done**' }) });
      // A replay of an entry already seen changes nothing.
      dispatchEvent({ type: 'session.event', ts: '', data: entry(6, 'agent_text', { text: 'All **done**' }) });
      dispatchEvent({ type: 'session.queue', ts: '', data: { agent: 'a1', queue: [q('e1', 'next please')] } });
    });
    expect(screen.getAllByText('make')).toHaveLength(1);
    expect(screen.getByText('completed')).toBeTruthy();
    expect(screen.getByText('done').tagName).toBe('STRONG');
    expect(screen.getAllByTestId('queued')).toHaveLength(1);
    const input = screen.getByLabelText('prompt');
    fireEvent.change(input, { target: { value: 'one more' } });
    fireEvent.keyDown(input, { key: 'Enter', shiftKey: true });
    expect(calls.some((c) => c.url === '/api/agents/a1/prompt')).toBe(false);
    expect(screen.getByText('Queue')).toBeTruthy();
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() =>
      expect(calls.find((c) => c.url === '/api/agents/a1/prompt')?.body).toEqual({ text: 'one more', source: 'user', mode: 'queue' }),
    );
    // Queue is the primary (default) button; Command is the quiet one beside it.
    expect(screen.getByText('Queue').closest('button')?.className).toContain('primary');
    expect(screen.getByText('Command').closest('button')?.className).not.toContain('primary');
    await waitFor(() => expect((input as HTMLTextAreaElement).value).toBe(''));
    fireEvent.change(input, { target: { value: 'stop, do this' } });
    fireEvent.keyDown(input, { key: 'Enter', ctrlKey: true });
    await waitFor(() =>
      expect(calls.filter((c) => c.url === '/api/agents/a1/prompt').at(-1)?.body).toEqual({ text: 'stop, do this', source: 'user', mode: 'command' }),
    );
    fireEvent.click(screen.getByText('Cancel'));
    await waitFor(() => expect(calls.some((c) => c.url === '/api/agents/a1/cancel')).toBe(true));
  });

  it('shows an empty message list when the messages endpoint is missing', async () => {
    delete routes['GET /api/messages'];
    render(<ChatPanel agentId="a1" />);
    expect(await screen.findByText('Messaging is not available yet.')).toBeTruthy();
  });

  it('loads older history on demand', async () => {
    routes['GET /api/agents/a1/history'] = (url) =>
      url.searchParams.get('before')
        ? { entries: [entry(1, 'user_message', { text: 'ancient', source: 'wake' })], has_more: false }
        : { entries: [entry(9, 'user_message', { text: 'recent', source: 'user' })], has_more: true };
    render(<ChatPanel agentId="a1" />);
    fireEvent.click(await screen.findByText('Load earlier messages'));
    expect(await screen.findByText('ancient')).toBeTruthy();
    expect(screen.getByText('Wake timer')).toBeTruthy();
    expect(screen.queryByText('Load earlier messages')).toBeNull();
    const history = calls.filter((c) => c.url === '/api/agents/a1/history');
    expect(history).toHaveLength(2);
  });
});
