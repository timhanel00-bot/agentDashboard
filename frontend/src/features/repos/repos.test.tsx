import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useDashboard } from '../../app/store';
import { defaultTarget, useRepos } from './api';
import { ReposView } from './ReposView';
import { PublishDetails, PublishRequestActions } from './Requests';
import type { PublishRequest, Repo } from './types';

const json = (body: unknown) =>
  new Response(JSON.stringify(body), { status: 200, headers: { 'content-type': 'application/json' } });

const repo: Repo = {
  id: 'r1', project_id: 'p1', name: 'webapp', url: 'git@github.com:me/webapp.git', default_branch: 'main',
  level: null, protected: ['main'], status: 'ready', error: null, last_fetch_at: '2026-12-04T10:00:00Z',
  local_path: null,
  role: 'fork', mirror_name: null, push_project: 'me/webapp', routes: [],
  ci_project: null, change_project: null,
  forge_account: null,
  forge_token: null, ssh_key: null,
  shares: [
    {
      id: 's1', repo_id: 'r1', level: { kind: 'project', id: 'p1' }, form: 'checkout', ref: 'main', name: 'webapp',
      created_by: null, path: '/agentdash/links/project/webapp', sha: 'abc',
    },
  ],
};
const pending: PublishRequest = {
  id: 'q1', repo_id: 'r1', requested_by: 'a1', source: 'agents/coder/fix-login', target: 'fix-login', force: false,
  commits: [{ sha: 'abcdef1234', subject: 'Fix the login form' }], status: 'pending', error: null, output: '',
  created_at: '2026-12-04T11:00:00Z',
  sha: 'abcdef1234', reason: '', attention: 'att1', decided_at: null,
  scope: 'once', delete: false, forge_host: 'github.com', role: 'fork', expected_sha: '', destination_key: 'key',
  push: 'new', overwrites: [], forge_project: 'acme/webapp', account: '',
};

describe('repos view', () => {
  const calls: string[] = [];
  const scopes: string[] = [];
  beforeEach(() => {
    calls.length = 0;
    scopes.length = 0;
    useDashboard.setState({ projectId: 'p1' });
    vi.stubGlobal(
      'fetch',
      vi.fn(async (req: Request) => {
        const url = new URL(req.url);
        if (url.pathname.endsWith('/approve')) scopes.push(url.searchParams.get('scope') ?? '');
        calls.push(`${req.method} ${url.pathname}`);
        if (url.pathname === '/api/repos') return json([repo]);
        if (url.pathname === '/api/repos/requests') return json([pending]);
        if (url.pathname === '/api/repos/changes') return json([]);
        if (url.pathname === '/api/repos/forge-requests') return json([]);
        if (url.pathname === '/api/repos/shares/s1') return new Response(null, { status: 204 });
        if (url.pathname === '/api/repos/requests/q1/approve') return json({ ...pending, status: 'published' });
        return new Response('{}', { status: 404 });
      }),
    );
  });
  afterEach(() => vi.unstubAllGlobals());

  it('lists a repo and a pending request, and Approve calls the approve endpoint', async () => {
    render(<ReposView params={{}} close={() => {}} />);
    expect(await screen.findByTestId('repo-webapp')).toBeTruthy();
    expect(await screen.findByText('Fix the login form')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Approve once' }));
    await waitFor(() => expect(calls).toContain('POST /api/repos/requests/q1/approve'));
    expect(scopes).toEqual(['once']);
  });

  it('only enables reusable approval through an explicit route decision', async () => {
    render(<ReposView params={{}} close={() => {}} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Approve this route' }));
    await waitFor(() => expect(scopes).toEqual(['route']));
  });

  it('names the account a push is made as', () => {
    const { rerender } = render(<PublishDetails request={{ ...pending, account: 'the-bot' }} />);
    expect(screen.getByText('As').nextElementSibling?.textContent).toBe('the-bot');
    rerender(<PublishDetails request={pending} />);
    expect(screen.queryByText('As')).toBeNull(); // an SSH key decides
  });

  it.each(['upstream', 'unclassified', 'owned', 'fork'] as const)(
    'shows a one-time deletion decision in Attention for a %s entry',
    (role) => {
      const previous = useRepos.getState();
      const request = { ...pending, role, delete: true, expected_sha: pending.sha };
      useRepos.setState({ loaded: true, repos: [{ ...repo, role }], requests: [request] });
      try {
        render(<PublishRequestActions itemId="att1" summary="fallback" />);
        expect(screen.getByText('github.com/acme/webapp:fix-login')).toBeTruthy();
        expect(screen.getByRole('button', { name: 'Delete branch once' })).toBeTruthy();
        expect(screen.queryByRole('button', { name: 'Approve this route' })).toBeNull();
        if (role === 'upstream' || role === 'unclassified') {
          const warning = screen.getByRole('alert').textContent ?? '';
          expect(warning.toLowerCase()).toContain(role);
          expect(warning).toContain('for everyone');
        } else {
          expect(screen.queryByRole('alert')).toBeNull();
        }
      } finally {
        useRepos.setState(previous);
      }
    },
  );

  it('distinguishes deleting a remote branch from publishing', () => {
    render(<PublishDetails request={{ ...pending, delete: true, expected_sha: pending.sha }} />);
    expect(screen.getByText('DELETE forge branch')).toBeTruthy();
    expect(screen.getByText(/github.com\/acme\/webapp/)).toBeTruthy();
  });

  it('names repo, source, target and the kind of push of a request', async () => {
    render(<ReposView params={{}} close={() => {}} />);
    const card = await screen.findByTestId('publish-q1');
    expect(card.textContent).toContain('acme/webapp');
    expect(card.textContent).toContain('Dashboard mirror · github.com/acme/webapp:agents/coder/fix-login');
    expect(card.textContent).toContain('Forge · github.com/acme/webapp:fix-login');
    expect(card.textContent).toContain('New branch on the forge');
    expect(card.textContent).toContain('No pull request is opened');
  });

  it('keeps both repository names on historical pushes even when the host was not recorded', () => {
    render(<PublishDetails request={{
      ...pending, status: 'published', forge_project: 'TimHanel00/alpaka', forge_host: '',
      source: 'refs/heads/agents/worker-large/feature/randChunkSize', target: 'feature/randEngineChunk-lib',
    }} />);
    const card = screen.getByTestId('publish-q1');
    expect(card.textContent).toContain('Dashboard mirror · TimHanel00/alpaka:agents/worker-large/feature/randChunkSize');
    expect(card.textContent).toContain('Forge · TimHanel00/alpaka:feature/randEngineChunk-lib');
  });

  it('marks a force push and lists the commits it removes', async () => {
    render(
      <PublishDetails
        request={{ ...pending, force: true, push: 'force', overwrites: [{ sha: '99887766aa', subject: 'Lost work' }] }}
      />,
    );
    expect(screen.getByText('FORCE PUSH: overwrites 1 commit')).toBeTruthy();
    expect(screen.getByText('Lost work')).toBeTruthy();
  });

  it('shows the repositories above the requests and names the waiting ones on top', async () => {
    render(<ReposView params={{}} close={() => {}} />);
    const repoCard = await screen.findByTestId('repo-webapp');
    const requests = screen.getByRole('heading', { name: 'Publish requests' });
    expect(repoCard.compareDocumentPosition(requests) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(await screen.findByText('1 publish request waits')).toBeTruthy();
  });

  it('lists a share and Remove calls the delete endpoint', async () => {
    vi.stubGlobal('confirm', () => true);
    render(<ReposView params={{}} close={() => {}} />);
    expect(await screen.findByText('files of main')).toBeTruthy();
    expect(screen.getByText('/agentdash/links/project/webapp')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Remove share webapp' }));
    await waitFor(() => expect(calls).toContain('DELETE /api/repos/shares/s1'));
  });

  it('strips the agent prefix for the default target', () => {
    expect(defaultTarget('agents/coder/fix-login')).toBe('fix-login');
    expect(defaultTarget('feature/x')).toBe('feature/x');
  });
});
