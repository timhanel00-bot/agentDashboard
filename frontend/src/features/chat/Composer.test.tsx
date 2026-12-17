import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Composer } from './Composer';
import { useDrafts } from './drafts';

let calls: { method: string; url: string; body?: unknown }[];

beforeEach(() => {
  calls = [];
  useDrafts.setState({ drafts: {} });
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: Request) => {
      const url = new URL(input.url);
      const body = input.method === 'GET' ? undefined : await input.text();
      calls.push({ method: input.method, url: url.pathname, body: body ? JSON.parse(body) : undefined });
      const answer =
        url.pathname === '/api/agents/a1/commands'
          ? [
              { name: 'compact', description: 'Summarise the conversation', hint: null },
              { name: 'review', description: 'Review the changes', hint: 'branch or commit' },
            ]
          : { id: 'e', agent: 'a1', text: '', source: 'user', created_at: '' };
      return new Response(JSON.stringify(answer), { status: 200, headers: { 'content-type': 'application/json' } });
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

const prompts = () => calls.filter((c) => c.url === '/api/agents/a1/prompt').map((c) => (c.body as { text: string }).text);

describe('slash commands in the prompt', () => {
  it('suggests the CLI commands, completes one and sends it unchanged', async () => {
    render(<Composer agentId="a1" running busy={false} />);
    const input = screen.getByLabelText('prompt') as HTMLTextAreaElement;
    fireEvent.change(input, { target: { value: 'hello' } });
    expect(calls.some((c) => c.url.endsWith('/commands'))).toBe(false); // only once `/` is typed

    fireEvent.change(input, { target: { value: '/' } });
    const list = await screen.findByRole('listbox', { name: 'slash commands' });
    expect(list.textContent).toContain('/compact');
    expect(list.textContent).toContain('branch or commit');

    fireEvent.change(input, { target: { value: '/re' } });
    await waitFor(() => expect(screen.getAllByRole('option')).toHaveLength(1));
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(input.value).toBe('/review ');
    expect(screen.queryByRole('listbox')).toBeNull();
    expect(prompts()).toEqual([]);

    fireEvent.change(input, { target: { value: '/review main' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(prompts()).toEqual(['/review main']));
  });

  it('moves with the arrows, and Escape sends what was typed', async () => {
    render(<Composer agentId="a1" running busy={false} />);
    const input = screen.getByLabelText('prompt') as HTMLTextAreaElement;
    fireEvent.change(input, { target: { value: '/' } });
    await screen.findByRole('listbox');
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(screen.getAllByRole('option')[1].getAttribute('aria-selected')).toBe('true');
    fireEvent.keyDown(input, { key: 'Tab' });
    expect(input.value).toBe('/review ');

    fireEvent.change(input, { target: { value: '/compact' } });
    await screen.findByRole('listbox');
    fireEvent.keyDown(input, { key: 'Escape' });
    expect(screen.queryByRole('listbox')).toBeNull();
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(prompts()).toEqual(['/compact']));
  });
});
