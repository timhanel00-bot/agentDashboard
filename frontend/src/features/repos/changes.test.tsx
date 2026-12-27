import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { OptionActions } from '../attention/OptionActions';
import { useRepos } from './api';
import { ChangeRequestActions } from './Changes';
import { RoleActions, withoutRepo } from './RepoRole';
import type { ChangeRequest } from './types';

const request = (id: string, more: Partial<ChangeRequest>): ChangeRequest => ({
  id, repo_id: 'r1', requested_by: 'a1', action: 'open', forge: 'github', account: 'me', project: 'up/lib',
  host: 'github.com', target_override: false, source_project: 'me/lib', number: null, source: 'fix', target: 'dev', title: 'Fix it', body: 'Because.', draft: false,
  method: null, sha: 'abcdef1234567', before: null, reason: '', status: 'pending', error: null, url: '',
  created_at: '2026-12-10T11:00:00Z', attention: `item-${id}`, decided_at: null, project_fork_of: '', ...more,
});

describe('change requests', () => {
  const calls: { path: string; body: unknown }[] = [];
  beforeEach(() => {
    calls.length = 0;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (req: Request) => {
        calls.push({ path: `${req.method} ${new URL(req.url).pathname}`, body: req.method === 'PATCH' ? await req.json() : null });
        return new Response('[]', { status: 200, headers: { 'content-type': 'application/json' } });
      }),
    );
  });
  afterEach(() => vi.unstubAllGlobals());

  it('warns when the request stays in a fork', () => {
    useRepos.setState({ loaded: true, changes: [request('f', { project: 'me/lib', project_fork_of: 'up/lib' })] });
    render(<ChangeRequestActions itemId="item-f" summary="raw" />);
    expect(screen.getByText('your fork of up/lib, not upstream')).toBeTruthy();
    expect(screen.getByText('me/lib:dev')).toBeTruthy();
  });

  it('shows all that would be sent and approves the request of that very item', async () => {
    useRepos.setState({ loaded: true, changes: [request('x', { title: 'Other' }), request('y', {})] });
    render(<ChangeRequestActions itemId="item-y" summary="raw summary" />);
    expect(screen.getByText('Because.')).toBeTruthy();
    expect(screen.getByText('me/lib:fix')).toBeTruthy();
    expect(screen.getByText('up/lib:dev')).toBeTruthy();
    expect(screen.getByText('not a fork')).toBeTruthy();
    expect(screen.queryByText('raw summary')).toBeNull();
    expect(screen.queryByText('Other')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Open a pull request' }));
    await waitFor(() => expect(calls[0]?.path).toBe('POST /api/repos/changes/y/approve'));
  });

  it('says whose repository it is from the attention item', async () => {
    const summary = 'x wants to push to lib (github.com/me/lib). Whose repository is it? [repo r1]';
    expect(withoutRepo(summary)).toBe('x wants to push to lib (github.com/me/lib). Whose repository is it?');
    render(<RoleActions summary={summary} />);
    fireEvent.click(screen.getByRole('button', { name: 'It is mine' }));
    await waitFor(() => expect(calls[0]).toEqual({ path: 'PATCH /api/repos/r1', body: { role: 'owned' } }));
  });

  it.each([
    ['repos.pr', false, ['repos.manage'], ['repos.manage', 'repos.pr']],
    ['agents.tune', false, [], ['agents.configure', 'agents.tune']],
    ['agents.tune', true, [], ['agents.tune']], // its role holds agents.configure
  ])('switches %s on from the attention item (manager: %s)', async (option, manager, before, after) => {
    const agent = { id: 'a1', kind: 'agent', name: 'x', capabilities: before, options: { manager } } as never;
    render(<OptionActions agent={agent} summary={`x needs an option that is switched off: Open. [option ${option}]`} />);
    fireEvent.click(screen.getByRole('button', { name: `Switch on ${option}` }));
    await waitFor(() => expect(calls[0]).toEqual({ path: 'PATCH /api/nodes/a1', body: { capabilities: after } }));
  });
});
