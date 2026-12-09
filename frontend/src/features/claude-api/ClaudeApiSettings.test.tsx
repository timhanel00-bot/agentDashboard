import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DashboardSettings } from '../dashboard-settings';

const status = (keySet: boolean) => ({ key_set: keySet });

function stubFetch() {
  const fetch = vi.fn(async (req: Request) => {
    const path = new URL(req.url).pathname;
    if (path === '/api/providers') return Response.json([
      { id: 'claude', name: 'Claude Code' },
      { id: 'claude-api', name: 'Claude API' },
      { id: 'codex', name: 'Codex' },
    ]);
    if (path !== '/api/runtimes/claude-api/settings') return new Response('{}', { status: 404 });
    return new Response(JSON.stringify(status(req.method === 'PUT')), { status: 200 });
  });
  vi.stubGlobal('fetch', fetch);
  return fetch;
}

describe('ClaudeApiSettings', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('saves a key without ever showing it back', async () => {
    const fetch = stubFetch();
    await act(async () => {
      render(<DashboardSettings />);
    });
    expect(screen.queryByLabelText('API key')).toBeNull();
    const provider = screen.getByLabelText('Provider');
    fireEvent.change(provider, { target: { value: 'claude-api' } });
    expect(await screen.findByText(/No key set/)).toBeTruthy();
    const input = screen.getByLabelText('API key') as HTMLInputElement;
    expect(screen.queryByLabelText('Key delivery')).toBeNull();
    expect(input.type).toBe('password');
    fireEvent.change(input, { target: { value: 'sk-ant-secret' } });
    await act(async () => {
      fireEvent.click(screen.getByText('Save key'));
    });
    const put = fetch.mock.calls.map((c) => c[0] as Request).find((r) => r.method === 'PUT')!;
    expect(await put.json()).toEqual({ api_key: 'sk-ant-secret' });
    expect(await screen.findByText(/Key set\./)).toBeTruthy();
    expect(input.value).toBe('');
    expect(screen.getByText('Remove key')).toBeTruthy();
    fireEvent.change(provider, { target: { value: 'claude' } });
    expect(screen.queryByLabelText('API key')).toBeNull();
  });
});
