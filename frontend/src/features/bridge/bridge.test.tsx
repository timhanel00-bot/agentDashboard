import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentNode } from '../../api/types';
import { ConfirmHost } from '../../ui';
import { useDashboard } from '../../app/store';
import { BridgeFoldout } from './BridgeFoldout';
import { HostBridge } from './GatewaySetup';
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

  it('offers the one-time host setup when no gateway runs', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(status({ status: 'not_installed', detail: 'No gateway.', targets: [] }))));
    render(<BridgeFoldout node={node} />);
    expect(await screen.findByText('Set up computeMCP on this host')).toBeTruthy();
  });

  describe('compute targets', () => {
    const info = {
      available: true, detail: '', gateway: '', config: '', version: '', kit: false, targets: ['hal'],
      ssh_config: '/home/me/.ssh/config', container_key: '/gw/container_key', setup_paths: [],
    };

    /** Answers like the dashboard; returns the requests other than GET. */
    async function openForm(answer: (req: Request, n: number) => Response | undefined = () => undefined) {
      const sent: { what: string; body: unknown }[] = [];
      vi.stubGlobal(
        'fetch',
        vi.fn(async (req: Request) => {
          const path = new URL(req.url).pathname;
          if (req.method !== 'GET') {
            const text = await req.text();
            sent.push({ what: `${req.method} ${path}`, body: text ? JSON.parse(text) : null });
            const custom = answer(req, sent.length);
            if (custom) return custom;
          }
          return json(info);
        }),
      );
      render(
        <>
          <HostBridge />
          <ConfirmHost />
        </>,
      );
      fireEvent.click(await screen.findByText('Add a compute target'));
      await screen.findByLabelText('SSH host');
      return sent;
    }

    it('reads the SSH configuration only when ticked', async () => {
      const sent = await openForm((req) =>
        req.url.includes('ssh-hosts') ? json({ path: info.ssh_config, hosts: ['gpu.lab'] }) : undefined,
      );
      expect(sent).toEqual([]);
      fireEvent.click(screen.getByLabelText('Suggest names from /home/me/.ssh/config'));
      await screen.findByText('1 host names found.');
      fireEvent.change(screen.getByLabelText('SSH host'), { target: { value: 'gpu.lab' } });
      fireEvent.click(screen.getByText('Add target'));
      await waitFor(() => expect(sent).toHaveLength(2));
      expect(sent[1].body).toMatchObject({ name: 'gpu-lab', ssh_host: 'gpu.lab', container_key: '/gw/container_key' });
    });

    it('adds a host by hand after the restart is confirmed', async () => {
      const sent = await openForm((_, n) => (n === 1 ? json({ detail: { message: 'x', needs_restart: true } }, 409) : undefined));
      fireEvent.change(screen.getByLabelText('New target'), { target: { value: 'manual' } });
      fireEvent.change(screen.getByLabelText('Target name'), { target: { value: 'box' } });
      fireEvent.change(screen.getByLabelText('Host name or address'), { target: { value: '10.0.0.5' } });
      fireEvent.change(screen.getByLabelText('Port'), { target: { value: '2200' } });
      expect((screen.getByText('Add target') as HTMLButtonElement).disabled).toBe(true);
      fireEvent.change(screen.getByLabelText('Host key fingerprint'), { target: { value: 'SHA256:abc' } });
      fireEvent.click(screen.getByText('Add target'));
      fireEvent.click(await screen.findByText('Restart and add'));
      await waitFor(() => expect(sent).toHaveLength(2));
      expect(sent[0].body).not.toHaveProperty('restart_gateway');
      expect(sent[1].body).toMatchObject({ name: 'box', restart_gateway: true, manual: { hostname: '10.0.0.5', port: 2200 } });
      expect(sent[1].body).not.toHaveProperty('ssh_host');
    });

    it('removes a target after a confirmation', async () => {
      const sent = await openForm();
      fireEvent.click(screen.getByLabelText('Remove hal'));
      fireEvent.click(await screen.findByText('Remove target'));
      await waitFor(() => expect(sent.map((s) => s.what)).toEqual(['DELETE /api/bridge/targets/hal']));
    });
  });

  it("takes the project's targets over only when asked to", async () => {
    const own = { ...node, project: 'proj' } as AgentNode;
    const project = { id: 'proj', effective_settings: { bridge_targets: ['hal'] } };
    useDashboard.setState({ projects: [project] as never });
    const calls: string[] = [];
    const ticked = new Set(['rosi']);
    vi.stubGlobal(
      'fetch',
      vi.fn(async (req: Request) => {
        const [, name, action] = new URL(req.url).pathname.match(/bridge\/(\w+)\/(open|close)$/) ?? [];
        if (name) {
          calls.push(`${action} ${name}`);
          if (action === 'open') ticked.add(name);
          else ticked.delete(name);
        }
        return json(status({ targets: ['hal', 'rosi'].map((n) => target({ name: n, wanted: ticked.has(n) })) }));
      }),
    );
    render(
      <>
        <BridgeFoldout node={own} />
        <ConfirmHost />
      </>,
    );
    fireEvent.click(await screen.findByText("Use the project's setting"));
    await screen.findByText(/Closes rosi/);
    expect(calls).toEqual([]);
    fireEvent.click(screen.getByText('Change this agent'));
    await waitFor(() => expect(calls).toEqual(['close rosi', 'open hal']));
    await waitFor(() => expect(screen.queryByText("Use the project's setting")).toBeNull());
    useDashboard.setState({ projects: [] });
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
