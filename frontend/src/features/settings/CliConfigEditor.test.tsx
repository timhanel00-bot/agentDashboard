import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { CliConfigEditor } from './CliConfigEditor';

const file = (text: string, sha: string) => ({
  cli: 'opencode',
  label: 'OpenCode providers and settings',
  path: '/home/u/.local/share/terok/sandbox-live/mounts/_opencode-config/opencode.json',
  container_path: '/home/dev/.config/opencode/opencode.json',
  exists: true,
  text,
  sha,
});

let saved: unknown;

beforeEach(() => {
  saved = undefined;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: Request) => {
      const body = input.method === 'PUT' ? JSON.parse(await input.text()) : undefined;
      if (body) saved = body;
      const answer = body ? file(body.text, 'new') : file('{\n  "provider": {}\n}\n', 'old');
      return new Response(JSON.stringify(answer), { status: 200, headers: { 'Content-Type': 'application/json' } });
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

describe('CliConfigEditor', () => {
  it('saves valid JSON over the version it read and refuses invalid text', async () => {
    render(<CliConfigEditor cli="opencode" onClose={() => undefined} />);
    const area = await screen.findByLabelText('opencode config');
    expect(screen.getByText('/home/dev/.config/opencode/opencode.json')).toBeTruthy();
    const save = screen.getByText('Save').closest('button')!;
    expect(save.disabled).toBe(true);
    fireEvent.change(area, { target: { value: '{ "provider": ' } });
    expect(screen.getByText(/Not valid JSON/)).toBeTruthy();
    expect(save.disabled).toBe(true);
    fireEvent.change(area, { target: { value: '{ "provider": { "fz": {} } }' } });
    fireEvent.click(save);
    await waitFor(() => expect(saved).toEqual({ text: '{ "provider": { "fz": {} } }', sha: 'old' }));
    expect(await screen.findByRole('status')).toBeTruthy();
  });
});
