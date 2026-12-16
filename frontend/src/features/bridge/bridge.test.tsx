import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentNode } from '../../api/types';
import { ConfirmHost } from '../../ui';
import { moveNode } from '../canvas/actions';
import { BridgeFoldout } from './BridgeFoldout';
import { BridgesView } from './BridgesView';
import { ScopeBridges } from './ScopeBridges';
import { stateLabel, useBridge, type AgentBridge, type TargetState } from './store';

const node = { id: 'a1', kind: 'agent', name: 'w' } as AgentNode;

function target(over: Partial<TargetState>): TargetState {
  return {
    name: 'hal',
    label: '',
    parent: null,
    needs_restart: false,
    state: 'Closed',
    observed: 'Closed',
    confirmed_at: null,
    age_s: 1,
    wanted: false,
    by_mandate: false,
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

  it('offers the one-time host setup when no gateway runs', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(status({ status: 'not_installed', detail: 'No gateway.', targets: [] }))));
    render(<BridgeFoldout node={node} />);
    expect(await screen.findByText('Set up computeMCP on this host')).toBeTruthy();
  });

  it('opens a bridge when ticked, without a restart', async () => {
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
    expect(screen.getByText('Open in Terminal')).toBeTruthy();
    expect(screen.queryByText('Restart the agent')).toBeNull();
  });

  it('offers the one restart a bridge offered later needs', async () => {
    const calls: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (req: Request) => {
        calls.push(`${req.method} ${new URL(req.url).pathname}`);
        return json(status({ targets: [target({ label: 'HAL, CUDA', needs_restart: !calls.some((c) => c.endsWith('/restart')) })] }));
      }),
    );
    render(<BridgeFoldout node={node} />);
    await screen.findByLabelText('HAL, CUDA');
    fireEvent.click(await screen.findByText('Restart the agent'));
    await waitFor(() => expect(calls).toContain('POST /api/agents/a1/restart'));
    await waitFor(() => expect(screen.queryByText('Restart the agent')).toBeNull());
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

  it('closes a bridge when unticked', async () => {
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

describe('registry', () => {
  const info = {
    available: true, detail: '', gateway: '', config: '', version: '', kit: false, targets: ['hal'],
    ssh_config: '/home/me/.ssh/config', container_key: '/gw/container_key', setup_paths: [],
  };
  const ref = (scope: string, kind: string, name: string) => ({ scope, kind, name, project: kind === 'project' ? '' : 'P' });
  const project = ref('project:p', 'project', 'P');
  const open = [
    { agent: 'a1', name: 'Worker', project: 'P', state: 'Open', active: true },
    { agent: 'a2', name: 'Sleeper', project: 'P', state: 'Unknown', active: false },
  ];
  const hal = {
    id: 'hal', name: 'HAL, CUDA', host: 'hal', image: 'nvidia/cuda:1', gpus: ['nvidia'], runtime: 'docker', configured: true,
    route: 'connected', error: '', open,
    offers: [{ scope: project, excluded: [ref('node:g', 'group', 'G'), ref('node:c', 'task', 'C')] }],
  };
  const line = { id: 'hal', name: 'HAL, CUDA', host: 'hal', image: 'nvidia/cuda:1', configured: true, offered: true, origin: project, open };

  /** Answers like the dashboard; returns the requests other than GET. */
  function serve(answer: (path: string, n: number) => Response | undefined = () => undefined) {
    const sent: { what: string; body: unknown }[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (req: Request) => {
        const path = new URL(req.url).pathname;
        if (req.method !== 'GET') {
          const text = await req.text();
          sent.push({ what: `${req.method} ${path}`, body: text ? JSON.parse(text) : null });
        }
        const custom = answer(path, sent.length);
        if (custom) return custom;
        if (path === '/api/bridge/targets') return json(info);
        if (path === '/api/bridge/scope') return json({ scope: project, bridges: [line] });
        if (path.endsWith('/scopes')) {
          return json([
            { scope: ref('dashboard', 'dashboard', 'Dashboard'), level: 0, offered: false },
            { scope: project, level: 1, offered: true },
          ]);
        }
        return json([hal]);
      }),
    );
    return sent;
  }
  const show = (view: React.ReactNode) => render(<>{view}<ConfirmHost /></>);

  beforeEach(() => useBridge.setState({ byAgent: {}, targets: null, revision: 0 }));
  afterEach(() => vi.unstubAllGlobals());

  it('lists scopes with what is left out of them, and the tasks that have it open', async () => {
    const sent = serve();
    show(<BridgesView />);
    const scopes = await screen.findByLabelText('Scopes of HAL, CUDA');
    expect(scopes.textContent).toBe('Project Pexcluded: Group G (P)excluded: Task C (P)');
    expect(screen.getByText(/image nvidia\/cuda:1 · GPU access: nvidia/)).toBeTruthy();
    screen.getByText('Open in 1 task');
    screen.getByText('Switched on in 1 task not using it now');
    fireEvent.click(screen.getByLabelText('Close for Worker'));
    await waitFor(() => expect(sent.map((s) => s.what)).toEqual(['POST /api/agents/a1/bridge/hal/close']));
    fireEvent.click(screen.getByText('Open in Terminal'));
    await waitFor(() => expect(sent.at(-1)?.what).toBe('POST /api/bridges/hal/open-terminal'));
  });

  it('asks before a change of scope closes bridges', async () => {
    const needs = () => json({ detail: { message: 'This closes HAL for Worker.', needs_confirm: true } }, 409);
    const sent = serve((path, n) => (path.endsWith('/offer') && n === 1 ? needs() : undefined));
    show(<ScopeBridges scope="node:a1" kind="task" />);
    await screen.findByText('from project P');
    fireEvent.click(screen.getByLabelText('HAL, CUDA'));
    await screen.findByText('This closes HAL for Worker.');
    expect(sent).toHaveLength(1);
    fireEvent.click(screen.getByText('Leave out'));
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent.map((s) => s.body)).toEqual([
      { scope: 'node:a1', offered: false, confirm: false },
      { scope: 'node:a1', offered: false, confirm: true },
    ]);
  });

  it('asks before a moved task loses its bridges', async () => {
    const needs = () => json({ detail: { message: 'This closes HAL for Worker.', needs_confirm: true } }, 409);
    const sent = serve((path, n) => (path.endsWith('/move') && n === 1 ? needs() : undefined));
    show(<div />);
    const moved = moveNode('a1', null);
    fireEvent.click(await screen.findByText('Move'));
    await moved;
    expect(sent.map((s) => (s.body as { close_bridges: boolean }).close_bridges)).toEqual([false, true]);
  });

  it.each(['dashboard', 'project', 'group', 'task'] as const)('adds a bridge from the %s settings', async (kind) => {
    const sent = serve((path) =>
      path.includes('ssh-hosts') ? json({ path: info.ssh_config, hosts: ['gpu.lab'] }) : undefined,
    );
    show(<ScopeBridges scope="here" kind={kind} />);
    fireEvent.click(await screen.findByText('New bridge'));
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'My GPU' } });
    expect(sent).toEqual([]); // the SSH configuration is read only when ticked
    fireEvent.click(screen.getByLabelText('Suggest names from /home/me/.ssh/config'));
    await screen.findByText('1 host names found.');
    fireEvent.change(screen.getByLabelText('SSH host'), { target: { value: 'gpu.lab' } });
    const rocm = [...(screen.getByLabelText('Image') as HTMLSelectElement).options].find((o) => o.value.startsWith('rocm/'))!.value;
    fireEvent.change(screen.getByLabelText('Image'), { target: { value: rocm } });
    fireEvent.click(screen.getByText('Add bridge'));
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1].body).toMatchObject({
      name: 'My GPU', scope: 'here', ssh_host: 'gpu.lab', image: rocm, gpus: ['amd'], container_key: '/gw/container_key',
    });
  });

  it('adds a host by hand after the restart is confirmed', async () => {
    const sent = serve((path, n) =>
      path === '/api/bridges' && n === 1 ? json({ detail: { message: 'x', needs_restart: true } }, 409) : undefined,
    );
    show(<ScopeBridges scope="dashboard" kind="dashboard" />);
    fireEvent.click(await screen.findByText('New bridge'));
    fireEvent.change(screen.getByLabelText('Host'), { target: { value: 'manual' } });
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'box' } });
    fireEvent.change(screen.getByLabelText('Host name or address'), { target: { value: '10.0.0.5' } });
    fireEvent.change(screen.getByLabelText('Port'), { target: { value: '2200' } });
    expect((screen.getByText('Add bridge') as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText('Host key fingerprint'), { target: { value: 'SHA256:abc' } });
    fireEvent.click(screen.getByText('Add bridge'));
    fireEvent.click(await screen.findByText('Restart and add'));
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[0].body).not.toHaveProperty('restart_gateway');
    expect(sent[1].body).toMatchObject({ name: 'box', restart_gateway: true, manual: { hostname: '10.0.0.5', port: 2200 } });
    expect(sent[1].body).not.toHaveProperty('ssh_host');
  });

  it('removes a bridge after a confirmation', async () => {
    const sent = serve();
    show(<BridgesView />);
    fireEvent.click(await screen.findByLabelText('Remove HAL, CUDA'));
    fireEvent.click(await screen.findByText('Remove bridge'));
    await waitFor(() => expect(sent.map((s) => s.what)).toEqual(['DELETE /api/bridges/hal']));
  });
});
