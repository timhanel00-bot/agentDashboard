import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentNode } from '../../api/types';
import { BridgeFoldout } from './BridgeFoldout';
import { stateLabel, useBridge, type AgentBridge, type TargetState } from './store';

const node = { id: 'a1', kind: 'agent', name: 'w' } as AgentNode;

function target(over: Partial<TargetState>): TargetState {
  return {
    name: 'hal',
    state: 'Closed',
    observed: 'Closed',
    confirmed_at: null,
    age_s: 1,
    wanted: false,
    enrolled: false,
    route: '',
    login: false,
    prompt: '',
    error: '',
    ...over,
  };
}

function status(over: Partial<AgentBridge>): AgentBridge {
  return {
    agent: 'a1',
    status: 'ok',
    detail: '',
    hint: '',
    project: 'p',
    task_id: 't',
    container: 'p-cli-t',
    targets: [target({ name: 'hal' }), target({ name: 'rosi' })],
    checked_at: null,
    restart_note: 'Restart to see new servers.',
    project_id: 'proj',
    can_set_up: false,
    project_bridge: false,
    ...over,
  };
}

function json(body: unknown, code = 200) {
  return new Response(JSON.stringify(body), { status: code, headers: { 'content-type': 'application/json' } });
}

describe('stateLabel', () => {
  it('shows the age only when the state is held back or old', () => {
    expect(stateLabel(target({ state: 'Open', observed: 'Open', age_s: 3 }))).toBe('Open');
    expect(stateLabel(target({ state: 'Open', observed: 'Unavailable', age_s: 12 }))).toBe('Open · 12 s ago');
    expect(stateLabel(target({ state: 'Closed', observed: 'Closed', age_s: 600 }))).toBe('Closed · 10 min ago');
  });
});

describe('BridgeFoldout', () => {
  beforeEach(() => useBridge.setState({ byAgent: {}, targets: null }));
  afterEach(() => vi.unstubAllGlobals());

  it('explains why it cannot work and disables the checkboxes', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        json(status({ status: 'not_terok', detail: "The bridge connects terok tasks only; this agent runs on 'fake'." })),
      ),
    );
    render(<BridgeFoldout node={node} />);
    await screen.findByText(/terok tasks only/);
    expect((screen.getByLabelText('hal') as HTMLInputElement).disabled).toBe(true);
  });

  it('shows what to add to an adopted project', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        json(status({ status: 'not_provisioned', detail: 'No computeMCP client mount.', hint: "shield:\n  allow: ['localhost:2222']" })),
      ),
    );
    render(<BridgeFoldout node={node} />);
    await screen.findByText(/localhost:2222/);
    expect((screen.getByLabelText('hal') as HTMLInputElement).disabled).toBe(false);
  });

  it('opens a target when ticked', async () => {
    const calls: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (req: Request) => {
        calls.push(`${req.method} ${new URL(req.url).pathname}`);
        if (req.url.includes('/open')) {
          return json(status({ targets: [target({ name: 'hal', wanted: true, state: 'Open', observed: 'Open' })] }));
        }
        return json(status({}));
      }),
    );
    render(<BridgeFoldout node={node} />);
    fireEvent.click(await screen.findByLabelText('hal'));
    await waitFor(() => expect(calls).toContain('POST /api/agents/a1/bridge/hal/open'));
    await screen.findByText('Open');
    expect(screen.getByText('Restart to see new servers.')).toBeTruthy();
  });

  it('asks for the second factor and sends it once', async () => {
    const bodies: unknown[] = [];
    const waiting = target({ name: 'rosi', wanted: true, enrolled: true, state: 'Unavailable', login: true, prompt: 'rosi needs your second factor' });
    vi.stubGlobal(
      'fetch',
      vi.fn(async (req: Request) => {
        if (req.url.includes('/factor')) {
          bodies.push(await req.json());
          return json(status({ targets: [target({ name: 'rosi', wanted: true, enrolled: true, state: 'Open', observed: 'Open' })] }));
        }
        return json(status({ targets: [waiting] }));
      }),
    );
    render(<BridgeFoldout node={node} />);
    const input = (await screen.findByLabelText('Second factor for rosi')) as HTMLInputElement;
    expect(input.type).toBe('password');
    fireEvent.change(input, { target: { value: '123456' } });
    fireEvent.click(screen.getByText('Log in'));
    await screen.findByText('Open');
    expect(bodies).toEqual([{ factor: '123456' }]);
    expect(screen.queryByLabelText('Second factor for rosi')).toBeNull();
  });

  it('closes a target when unticked', async () => {
    const calls: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (req: Request) => {
        calls.push(`${req.method} ${new URL(req.url).pathname}${new URL(req.url).search}`);
        if (req.url.includes('/close')) return json(status({}));
        return json(status({ targets: [target({ name: 'hal', wanted: true, state: 'Open', observed: 'Open' })] }));
      }),
    );
    render(<BridgeFoldout node={node} />);
    fireEvent.click(await screen.findByLabelText('hal'));
    await waitFor(() => expect(calls).toContain('POST /api/agents/a1/bridge/hal/close'));
  });
});
