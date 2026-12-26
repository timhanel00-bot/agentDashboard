import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useDashboard } from '../../app/store';
import { accountBody, accountOptions, forgeHost, NEW, reloadAccounts } from './accounts';
import { ForgeAccounts } from './ForgeAccounts';
import { RepoAccount } from './RepoAccount';
import type { Repo } from './types';

const stored = { id: 't1', label: 'work', host: 'github.com', default: true, login: 'me', problem: null };
const found = { host: 'github.com', tokens: [stored], accounts: ['me', 'the-bot'], default_account: null, default_login: 'me' };
const repo = { id: 'r1', name: 'app', url: 'https://github.com/me/app.git', forge_token: null, forge_account: null } as Repo;
const access = (repo_id: string, name: string, account: string | null = null) => ({
  repo_id, name, project_id: 'p1', token: null, account, source: 'dashboard token work (host default)', login: account ?? 'me',
});
const status = {
  host: 'github.com', kind: 'github', repos: ['app', 'lib'], token_set: true, tokens: [stored], accounts: ['me', 'the-bot'],
  default_account: null, access: [access('r1', 'app'), access('r2', 'lib', 'the-bot')],
  fallback_source: 'GitHub CLI', fallback_login: 'me', source: 'dashboard token work (host default)', login: 'me', problem: null,
};

const calls: { what: string; body: unknown }[] = [];
let current: unknown = status;
beforeEach(() => {
  calls.length = 0;
  current = status;
  vi.stubGlobal('fetch', vi.fn(async (req: Request) => {
    const path = new URL(req.url).pathname;
    calls.push({ what: `${req.method} ${path}`, body: req.method === 'GET' || req.method === 'DELETE' ? null : await req.json() });
    if (path === '/api/forges') return Response.json([current]);
    return Response.json(path.endsWith('/accounts') ? found : current);
  }));
  reloadAccounts();
});
afterEach(() => vi.unstubAllGlobals());
const change = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const labels = (label: string) => [...(screen.getByLabelText(label) as HTMLSelectElement).options].map((o) => o.text);

describe('forge accounts', () => {
  it('reads the forge host of every URL form a repo takes', () => {
    expect(forgeHost('git@github.com:org/cfg.git')).toBe('github.com');
    expect(forgeHost('ssh://git@GitHub.com/org/cfg')).toBe('github.com');
    expect(forgeHost('https://code.example.org/g/p.git')).toBe('code.example.org');
    expect(forgeHost('/srv/git/local.git')).toBeNull();
    expect(forgeHost('file:///srv/git/local.git')).toBeNull();
  });

  it('gives a repo exactly one of the default, a token, an account or a new token', () => {
    const draft = { name: '', secret: '' };
    expect(accountBody({ ...draft, value: '' })).toEqual({ forge_token: null, forge_account: null });
    expect(accountBody({ ...draft, value: 'token:t1' })).toEqual({ forge_token: 't1', forge_account: null });
    expect(accountBody({ ...draft, value: 'account:the-bot' })).toEqual({ forge_token: null, forge_account: 'the-bot' });
    expect(accountBody({ value: NEW, name: 'x', secret: '' })).toBeNull();
    expect(accountBody({ value: NEW, name: ' x ', secret: ' ghp-x ' })).toEqual({
      forge_account: null, new_token: { label: 'x', token: 'ghp-x' },
    });
  });

  it('keeps showing a choice this machine no longer has', () => {
    const extra = (value: string) => accountOptions(found, value).slice(3).map((o) => o.label);
    expect(extra('account:gone')).toEqual(['gone (no login here)']);
    expect(extra('token:gone')).toEqual(['A removed token']);
    expect(extra('account:The-Bot')).toEqual([]);
  });

  it('offers a GitHub CLI login for a repo without asking for a token', async () => {
    const save = vi.fn(async () => true);
    render(<RepoAccount repo={repo} busy={false} save={save} />);
    await waitFor(() => expect(labels('Account of app')).toEqual([
      'Default: me', 'me (token “work”)', 'me (GitHub CLI)', 'the-bot (GitHub CLI)', 'Another account (enter a token)…',
    ]));
    change('Account of app', 'account:the-bot');
    expect(save).toHaveBeenCalledWith({ forge_token: null, forge_account: 'the-bot' });
  });

  it('leads from a repo to the default account in the settings', async () => {
    const openView = vi.fn();
    useDashboard.setState({ openView });
    render(<RepoAccount repo={repo} busy={false} save={async () => true} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Change default…' }));
    expect(openView).toHaveBeenCalledWith('dashboard-settings', { section: 'forge-accounts' });
  });

  it('changes the default account of a host in one step', async () => {
    render(<ForgeAccounts open />);
    expect(await screen.findByText('github.com: me')).toBeTruthy(); // seen without unfolding
    expect((screen.getByLabelText('Default account for github.com') as HTMLSelectElement).value).toBe('token:t1');
    current = { ...status, default_account: 'the-bot', login: 'the-bot', tokens: [{ ...stored, default: false }] };
    change('Default account for github.com', 'account:the-bot');
    await waitFor(() => expect(screen.getByText('github.com: the-bot')).toBeTruthy());
    expect(calls.find((c) => c.what === 'PUT /api/forges/github.com/default')?.body).toEqual({ token: null, account: 'the-bot' });
    expect((screen.getByLabelText('Default account for github.com') as HTMLSelectElement).value).toBe('account:the-bot');
  });

  it('adds a token without taking over the default, and never shows it', async () => {
    render(<ForgeAccounts open />);
    fireEvent.click(await screen.findByRole('button', { name: 'Add account with a token' }));
    change('Name', 'other');
    change('Secret', 'ghp-secret-other');
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    await waitFor(() => expect(screen.queryByLabelText('Secret')).toBeNull());
    expect(calls.find((c) => c.what.startsWith('POST'))?.body).toEqual({ label: 'other', token: 'ghp-secret-other', default: false });
    expect(document.body.innerHTML).not.toContain('ghp-secret-other');
  });

  it('sets the account of a repo in the settings too', async () => {
    render(<ForgeAccounts open />);
    expect(await screen.findByText('1 with an account of their own')).toBeTruthy();
    await waitFor(() => expect((screen.getByLabelText('Account of lib') as HTMLSelectElement).value).toBe('account:the-bot'));
    change('Account of app', 'account:the-bot');
    await waitFor(() => expect(calls.find((c) => c.what === 'PATCH /api/repos/r1')?.body).toEqual({
      forge_token: null, forge_account: 'the-bot',
    }));
  });
});

describe('ssh urls', () => {
  it('tells SSH URLs, which log in with a key, from https and local ones', async () => {
    const { isSshUrl } = await import('./SshKeyPicker');
    expect(isSshUrl('ssh://git@github.com/org/agent-config')).toBe(true);
    expect(isSshUrl('git@github.com:org/cfg.git')).toBe(true);
    expect(isSshUrl('https://github.com/org/cfg.git')).toBe(false);
    expect(isSshUrl('/srv/git/x.git')).toBe(false);
    expect(isSshUrl('file:///srv/git/x.git')).toBe(false);
  });
});
