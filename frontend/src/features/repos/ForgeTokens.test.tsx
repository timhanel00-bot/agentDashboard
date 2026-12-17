import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ForgeAccess } from './ForgeTokens';

const access = (repo_id: string, name: string, token: string | null, source: string, login: string | null) => ({
  repo_id, name, project_id: 'p1', token, source, login,
});
const none = {
  host: 'github.com', kind: 'github', repos: ['app', 'lib'], token_set: false,
  source: 'GitHub CLI', login: 'cli-user', problem: null,
  fallback_source: 'GitHub CLI', fallback_login: 'cli-user', tokens: [],
  access: [access('r1', 'app', null, 'GitHub CLI', 'cli-user'), access('r2', 'lib', null, 'GitHub CLI', 'cli-user')],
};
const bot = { id: 't1', label: 'bot', host: 'github.com', default: true, login: 'the-bot', problem: null };
const mine = { id: 't2', label: 'mine', host: 'github.com', default: false, login: 'me', problem: null };
const withTokens = {
  ...none, token_set: true, source: 'dashboard token bot (host default)', login: 'the-bot', tokens: [bot, mine],
  access: [
    access('r1', 'app', null, 'dashboard token bot (host default)', 'the-bot'),
    access('r2', 'lib', 't2', 'dashboard token mine', 'me'),
    access('r9', 'elsewhere', null, 'dashboard token bot (host default)', 'the-bot'),
  ],
};

afterEach(() => vi.unstubAllGlobals());

describe('forge tokens', () => {
  it('adds a named token for chosen repos and shows what each repo uses, never the secret', async () => {
    const calls: { method: string; url: string; body: unknown }[] = [];
    let added = false;
    vi.stubGlobal('fetch', vi.fn(async (req: Request) => {
      const body = req.method === 'GET' ? null : await req.json();
      calls.push({ method: req.method, url: req.url, body });
      if (req.method === 'POST') added = true;
      // The list is the project's; a change answers with all of the host's repos.
      const listed = { ...withTokens, access: withTokens.access.slice(0, 2) };
      const answer = req.method === 'GET' ? [added ? listed : none] : withTokens;
      return Response.json(answer);
    }));
    render(<ForgeAccess project="p1" />);
    expect(await screen.findByText('Without a dashboard token: GitHub CLI, as cli-user.')).toBeTruthy();
    expect(screen.getByText('No token entered for this host.')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Add token' }));
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'mine' } });
    fireEvent.change(screen.getByLabelText('Secret'), { target: { value: 'ghp-secret-mine' } });
    fireEvent.click(screen.getByLabelText('lib'));
    fireEvent.click(screen.getByRole('button', { name: 'Add token' }));
    await waitFor(() => expect(screen.getByLabelText('Token mine')).toBeTruthy());
    const post = calls.find((c) => c.method === 'POST');
    expect(post?.url).toContain('/api/forges/github.com/tokens');
    // The host's first token is its default unless unticked.
    expect(post?.body).toEqual({ label: 'mine', token: 'ghp-secret-mine', default: true, repos: ['r2'] });
    expect(document.body.textContent).not.toContain('ghp-secret-mine');

    // In a project's view only its own repos are listed, with the token each one uses.
    await waitFor(() => expect(screen.getByText('uses dashboard token mine, as me')).toBeTruthy());
    expect(screen.queryByText('elsewhere')).toBeNull();
    expect((screen.getByLabelText('Token for lib') as HTMLSelectElement).value).toBe('t2');
    fireEvent.click(screen.getByRole('button', { name: 'Make default' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH' && c.url.endsWith('/api/forge-tokens/t2'))).toBe(true));
    expect(screen.queryByText('elsewhere')).toBeNull();
    expect((screen.getByLabelText('Token for app') as HTMLSelectElement).value).toBe('');

    fireEvent.change(screen.getByLabelText('Token for app'), { target: { value: 't2' } });
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH' && c.url.endsWith('/api/repos/r1'))).toBe(true));
    expect(calls.find((c) => c.url.endsWith('/api/repos/r1'))?.body).toEqual({ forge_token: 't2' });
    expect(calls.find((c) => c.method === 'GET')?.url).toContain('project=p1');
  });
});
