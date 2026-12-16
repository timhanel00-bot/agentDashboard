import { act, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { GeneralSettings } from './GeneralSettings';
import { NO_OVERRIDES, OverrideFields, type Settings } from './SettingsFields';

const general: Settings = {
  autocompact_tokens: 200000,
  unrestricted: false,
  agent_cli: 'claude',
  model: 'sonnet',
  thinking: null,
  guidance: '',
};

function Harness({ onValue }: { onValue: (v: unknown) => void }) {
  const [value, setValue] = useState(NO_OVERRIDES);
  return (
    <OverrideFields
      value={value}
      general={general}
      onChange={(next) => {
        setValue(next);
        onValue(next);
      }}
    />
  );
}

describe('settings', () => {
  let puts: unknown[];
  beforeEach(() => {
    puts = [];
    vi.stubGlobal('fetch', vi.fn(async (req: Request) => {
      if (new URL(req.url).pathname !== '/api/settings') return new Response('{}', { status: 404 });
      if (req.method === 'PUT') puts.push(await req.clone().json());
      return Response.json(general);
    }));
  });
  afterEach(() => vi.unstubAllGlobals());

  it('overrides a value and goes back to the inherited one', async () => {
    const onValue = vi.fn();
    await act(async () => {
      render(<Harness onValue={onValue} />);
    });
    const tokens = screen.getByLabelText('Auto-compact at (tokens)');
    expect(tokens).toHaveProperty('placeholder', '200000');
    fireEvent.change(tokens, { target: { value: '80000' } });
    fireEvent.blur(tokens);
    expect(onValue).toHaveBeenLastCalledWith({ ...NO_OVERRIDES, autocompact_tokens: 80000 });
    fireEvent.change(tokens, { target: { value: '' } });
    fireEvent.blur(tokens);
    expect(onValue).toHaveBeenLastCalledWith(NO_OVERRIDES);

    // Provider and thinking level each inherit until the project picks its own.
    const provider = screen.getByLabelText('Provider') as HTMLSelectElement;
    expect(provider.value).toBe('__inherit__');
    expect(provider.options[0].textContent).toBe('Inherited: claude · sonnet (dashboard)');
    fireEvent.change(provider, { target: { value: 'codex' } });
    expect(onValue).toHaveBeenLastCalledWith({ ...NO_OVERRIDES, agent_cli: 'codex', model: null });
    fireEvent.change(screen.getByLabelText('Provider'), { target: { value: '__inherit__' } });
    expect(onValue).toHaveBeenLastCalledWith(NO_OVERRIDES);
    fireEvent.change(screen.getByLabelText('Thinking level'), { target: { value: 'high' } });
    expect(onValue).toHaveBeenLastCalledWith({ ...NO_OVERRIDES, thinking: 'high' });
  });

  it('saves the general limit and refuses one that is too small', async () => {
    await act(async () => {
      render(<GeneralSettings />);
    });
    const tokens = screen.getByLabelText('Auto-compact at (tokens)');
    fireEvent.change(tokens, { target: { value: '500' } });
    await act(async () => {
      fireEvent.blur(tokens);
    });
    expect(screen.getByText(/at least 10000 tokens\.$/)).toBeTruthy();
    expect(puts).toEqual([]);
    fireEvent.change(tokens, { target: { value: '150000' } });
    await act(async () => {
      fireEvent.blur(tokens);
    });
    expect(puts).toEqual([{ ...general, autocompact_tokens: 150000 }]);
  });
});
