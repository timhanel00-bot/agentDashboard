import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ConfirmHost } from '../../ui';
import { model } from './derive';
import { mandate, topology } from './fixture';
import { actionText, Mandates } from './Mandates';

type Action = ReturnType<typeof mandate>['actions'][number];
const action = (over: Partial<Action>): Action => ({
  at: '2026-12-11T10:00:00Z',
  action: 'open',
  agent: 't1',
  agent_name: 'one',
  unit: 'hal.rocm',
  unit_name: 'ROCm',
  reason: '',
  forced: false,
  own: false,
  error: '',
  ...over,
});

describe('agents that manage the bridges of a machine', () => {
  const calls: string[] = [];
  beforeEach(() => {
    calls.length = 0;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (req: Request) => {
        calls.push(`${req.method} ${new URL(req.url).pathname}`);
        const body = req.url.endsWith('/revoke') ? mandate({ state: 'ended' }) : topology();
        return new Response(JSON.stringify(body), { status: 200, headers: { 'content-type': 'application/json' } });
      }),
    );
  });
  afterEach(() => vi.unstubAllGlobals());

  it('shows the scope, its own access and what it did, and revokes after one question', async () => {
    const x = mandate({
      access: ['hal.cuda'],
      needs_restart: ['hal.cuda'],
      actions: [action({ reason: 'next in line' }), action({ action: 'close', reason: 'idle for 2 h' })],
    });
    const { container } = render(
      <>
        <Mandates mandates={[x]} on="machine" m={model(topology())} />
        <ConfirmHost />
      </>,
    );
    expect(container.textContent).toMatch(/offer to agents in the project P/);
    expect(container.textContent).toMatch(/Own access to look after it: CUDA/);
    expect(container.textContent).toMatch(/before one restart/);
    expect(screen.getByRole('list', { name: 'Activity' }).textContent).toMatch(
      /Opened ROCm for onenext in line.*Closed ROCm for oneidle for 2 h/,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Revoke' }));
    expect(await screen.findByText(/The bridges it opened for other agents stay open/)).toBeTruthy();
    expect(calls).toEqual([]);
    fireEvent.click(screen.getAllByRole('button', { name: 'Revoke' }).at(-1)!);
    await waitFor(() => expect(calls[0]).toBe('POST /api/bridge/mandates/m1/revoke'));
  });

  it('keeps ended approvals with the reason, without a button', () => {
    render(<Mandates mandates={[mandate({ state: 'ended', end_reason: 'It was moved.' })]} on="task" m={model(topology())} />);
    expect(screen.getByText('It was moved.')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Revoke' })).toBeNull();
  });

  it('names what happened', () => {
    expect(actionText(action({ action: 'close', forced: true }))).toBe('Closed, ending running work, ROCm for one');
    expect(actionText(action({ action: 'decline' }))).toBe('Declined ROCm for one');
    expect(actionText(action({ error: 'no route' }))).toBe('Could not open ROCm for one');
    expect(actionText(action({ own: true }))).toBe('Opened ROCm for itself');
  });
});
