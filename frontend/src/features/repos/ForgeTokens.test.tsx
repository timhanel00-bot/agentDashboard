import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ForgeTokens } from './ForgeTokens';

const status = {
  host: 'code.example.org', kind: 'gitlab', repos: ['lib'], token_set: false,
  source: 'environment (GITLAB_TOKEN)', login: null,
  problem: 'the token may not read its own user',
};

afterEach(() => vi.unstubAllGlobals());

describe('ForgeTokens', () => {
  it('shows where the token comes from and saves a new one without showing it again', async () => {
    const calls: { method: string; url: string; body: string }[] = [];
    vi.stubGlobal('fetch', vi.fn(async (input: Request) => {
      const body = input.method === 'PUT' ? await input.text() : '';
      calls.push({ method: input.method, url: input.url, body });
      const answer = input.method === 'PUT' ? { ...status, token_set: true, source: 'dashboard', problem: null, login: 'me' } : [status];
      return new Response(JSON.stringify(answer), { status: 200, headers: { 'Content-Type': 'application/json' } });
    }));
    render(<ForgeTokens />);
    expect(await screen.findByText(/Token from the environment \(GITLAB_TOKEN\)/)).toBeTruthy();
    expect(screen.getByRole('alert').textContent).toContain('may not read its own user');
    fireEvent.change(screen.getByLabelText('Token'), { target: { value: 'glpat-secret' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save token' }));
    await waitFor(() => expect(screen.getByText('Token entered here. Signed in as me.')).toBeTruthy());
    const put = calls.find((c) => c.method === 'PUT');
    expect(put?.url).toContain('/api/forges/code.example.org/token');
    expect(JSON.parse(put?.body ?? '{}')).toEqual({ token: 'glpat-secret' });
    expect((screen.getByLabelText('Token') as HTMLInputElement).value).toBe('');
    expect(screen.getByRole('button', { name: 'Remove token' })).toBeTruthy();
  });
});
