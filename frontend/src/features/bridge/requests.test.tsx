import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useDashboard } from '../../app/store';
import { BridgeRequestActions } from './BridgeRequests';
import { useBridgeRequests, type BridgeRequest } from './requests';

const request = (id: string, more: Partial<BridgeRequest>): BridgeRequest => ({
  id,
  project: 'p1',
  requested_by: 'op',
  for_agent: 'w1',
  action: 'open',
  target: 'hal',
  target_name: 'HAL',
  machine: 'hal',
  machine_name: 'HAL',
  environment: null,
  closes: [],
  slurm_jobs: null,
  scope: '',
  scope_name: '',
  units: [],
  covers: [],
  reason: 'The benchmark needs the GPU for an hour.',
  state: 'pending',
  created_at: '2026-12-11T10:00:00Z',
  decided_at: null,
  result: '',
  error: null,
  attention: `item-${id}`,
  needs_factor: false,
  ...more,
});

describe('bridge requests on attention items', () => {
  const calls: { path: string; body: unknown }[] = [];
  beforeEach(() => {
    calls.length = 0;
    useDashboard.setState({
      projectId: 'p1',
      nodes: {
        op: { id: 'op', kind: 'agent', name: 'Operator' } as never,
        w1: { id: 'w1', kind: 'agent', name: 'Worker' } as never,
      },
    });
    vi.stubGlobal(
      'fetch',
      vi.fn(async (req: Request) => {
        const path = `${req.method} ${new URL(req.url).pathname}`;
        calls.push({ path, body: req.method === 'POST' ? await req.text() : null });
        const body = req.method === 'GET' ? '[]' : JSON.stringify(request('x', { state: 'done' }));
        return new Response(body, { status: 200, headers: { 'content-type': 'application/json' } });
      }),
    );
  });
  afterEach(() => vi.unstubAllGlobals());

  it('shows who asks, for whom, which bridge and the reason, and approves that very request', async () => {
    useBridgeRequests.setState({ loaded: true, requests: [request('a', { target_name: 'Other' }), request('b', {})] });
    render(<BridgeRequestActions itemId="item-b" />);
    expect(screen.getByText('Operator')).toBeTruthy();
    expect(screen.getByText('Worker')).toBeTruthy();
    expect(screen.getByText("Reason, in the agent's words")).toBeTruthy();
    expect(screen.getByText('The benchmark needs the GPU for an hour.')).toBeTruthy();
    expect(screen.getByText(/Second factor: your approval/)).toBeTruthy();
    expect(screen.queryByText('Other')).toBeNull();
    // No login factor needed: no field for one.
    expect(screen.queryByLabelText(/Second factor for/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Approve: Open HAL' }));
    await waitFor(() => expect(calls[0]).toEqual({ path: 'POST /api/bridge/requests/b/approve', body: '{}' }));
  });

  it('says what an approval for a whole machine allows, and what still asks', () => {
    useDashboard.setState({
      nodes: {
        op: { id: 'op', kind: 'agent', name: 'Planner', capabilities: ['bridges.spawn', 'bridges.manage', 'bridges.inspect'] } as never,
        w1: { id: 'w1', kind: 'agent', name: 'Worker' } as never,
      },
    });
    const manage = { action: 'manage', target: 'hal', for_agent: 'op', scope: 'project:p1', scope_name: 'the project Solver', slurm_jobs: 2 } as const;
    useBridgeRequests.setState({ loaded: true, requests: [request('m', { ...manage, units: ['HAL'], covers: ['w1'] })] });
    const { container } = render(<BridgeRequestActions itemId="item-m" />);
    const text = container.textContent ?? '';
    expect(text).toMatch(/Manage the bridges of HAL for the project Solver, approved once/);
    expect(text).toMatch(/without asking you again/);
    expect(text).toMatch(/now or later \(today HAL for Worker\)/);
    expect(text).toMatch(/use them itself/);
    expect(text).toMatch(/up to 2 private jobs/);
    expect(text).toMatch(/new or removed environments ask you every time/);
    expect(text).toMatch(/Revoke it at any time/);
    expect(screen.getByRole('button', { name: 'Approve: Let it manage HAL' })).toBeTruthy();
  });

  it('says what opening a unit in Slurm jobs allows', () => {
    useBridgeRequests.setState({ loaded: true, requests: [request('s', { slurm_jobs: 2 })] });
    render(<BridgeRequestActions itemId="item-s" />);
    expect(screen.getByText(/may submit up to 2 private jobs of its own/)).toBeTruthy();
  });

  it('rejects', async () => {
    useBridgeRequests.setState({ loaded: true, requests: [request('c', {})] });
    render(<BridgeRequestActions itemId="item-c" />);
    fireEvent.click(screen.getByRole('button', { name: 'Reject' }));
    await waitFor(() => expect(calls[0]?.path).toBe('POST /api/bridge/requests/c/reject'));
  });

  it('lists every field of a new environment', () => {
    const env = { name: 'ROCm', image: 'rocm/dev:7', gpus: ['amd' as const], idle_stop: 3600 };
    useBridgeRequests.setState({
      loaded: true,
      requests: [request('d', { action: 'create', target: 'hal.rocm', target_name: 'ROCm', environment: env })],
    });
    render(<BridgeRequestActions itemId="item-d" />);
    expect(screen.getByText('rocm/dev:7')).toBeTruthy();
    expect(screen.getByText('GPUs: amd')).toBeTruthy();
    expect(screen.getByText('Idle stop: after 1 h unused')).toBeTruthy();
    expect(screen.getByText(/offers it to Worker only, and opens it for Worker/)).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Approve: New environment ROCm' })).toBeTruthy();
  });

  it('asks for the login factor only when the machine needs one, and passes it with the approval', async () => {
    useBridgeRequests.setState({ loaded: true, requests: [request('e', { needs_factor: true })] });
    render(<BridgeRequestActions itemId="item-e" />);
    const field = screen.getByLabelText('Second factor for HAL') as HTMLInputElement;
    expect(field.type).toBe('password');
    fireEvent.change(field, { target: { value: '123456' } });
    fireEvent.click(screen.getByRole('button', { name: 'Approve: Open HAL' }));
    await waitFor(() =>
      expect(calls[0]).toEqual({ path: 'POST /api/bridge/requests/e/approve', body: JSON.stringify({ factor: '123456' }) }),
    );
    // Decided: the card goes, and the factor with it.
    await waitFor(() => expect(screen.queryByLabelText('Second factor for HAL')).toBeNull());
  });

  it('shows nothing for an item whose request was decided', () => {
    useBridgeRequests.setState({ loaded: true, requests: [request('f', { state: 'done' })] });
    const { container } = render(<BridgeRequestActions itemId="item-f" />);
    expect(container.textContent).toBe('');
  });
});
