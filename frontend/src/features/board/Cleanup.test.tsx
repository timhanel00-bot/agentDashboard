import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AttentionRow } from '../attention/AttentionView';
import { useAttention, type AttentionItem } from '../attention/store';
import { useBoard, type TaskView } from './store';

const ask: AttentionItem = {
  id: 'att1',
  agent: 'lead',
  kind: 'cleanup',
  summary: "'Port the solver' is finished. Remove its team? This deletes the group Team with the 2 agents inside it, with their channels.",
  created_at: '2026-12-11T10:00:00Z',
  resolved_at: null,
  project: 'p1',
};

const plan = { group: 'g1', group_agents: ['lead', 'w'], group_groups: 0, agents: [], kept: [] };
const task = { id: 't1', title: 'Port the solver', state: 'review', cleanup: { attention: 'att1', agent: 'lead', plan } } as unknown as TaskView;

let calls: { path: string; body: unknown }[] = [];
let conflict = false;

beforeEach(() => {
  calls = [];
  conflict = false;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (req: Request) => {
      const path = new URL(req.url).pathname;
      const body = await req.clone().json().catch(() => null);
      calls.push({ path, body });
      if (path.endsWith('/cleanup') && conflict && !(body as { confirm: boolean }).confirm) {
        const detail = { message: 'Its team changed since you were asked. This deletes …', needs_confirm: true };
        return new Response(JSON.stringify({ detail }), { status: 409, headers: { 'content-type': 'application/json' } });
      }
      const answer = path.endsWith('/cleanup') ? { task: { ...task, state: 'done', cleanup: null }, removed: ['g1'] } : { ...ask, resolved_at: 'now' };
      return new Response(JSON.stringify(answer), { status: 200, headers: { 'content-type': 'application/json' } });
    }),
  );
  useBoard.setState({ tasks: { t1: task } });
  useAttention.setState({ items: { att1: ask }, loaded: true, available: true });
});
afterEach(() => vi.unstubAllGlobals());

describe('cleanup attention item', () => {
  it('Remove team closes the task and removes its team through the board', async () => {
    render(<AttentionRow item={ask} agentName="Lead" />);
    fireEvent.click(screen.getByRole('button', { name: 'Remove team' }));
    await waitFor(() => expect(useBoard.getState().tasks.t1.state).toBe('done'));
    expect(calls).toEqual([{ path: '/api/board/tasks/t1/cleanup', body: { confirm: false } }]);
  });

  it('asks again when the team changed since the question', async () => {
    conflict = true;
    const confirm = vi.fn(() => true);
    vi.stubGlobal('confirm', confirm);
    render(<AttentionRow item={ask} agentName="Lead" />);
    fireEvent.click(screen.getByRole('button', { name: 'Remove team' }));
    await waitFor(() => expect(calls.map((c) => c.body)).toEqual([{ confirm: false }, { confirm: true }]));
    expect(String(confirm.mock.calls[0])).toContain('Its team changed');
  });

  it('Keep only answers the question', async () => {
    render(<AttentionRow item={ask} agentName="Lead" />);
    fireEvent.click(screen.getByRole('button', { name: 'Keep' }));
    await waitFor(() => expect(useAttention.getState().items.att1.resolved_at).toBeTruthy());
    expect(calls.map((c) => c.path)).toEqual(['/api/attention/att1/resolve']);
    expect(useBoard.getState().tasks.t1.state).toBe('review');
  });
});
