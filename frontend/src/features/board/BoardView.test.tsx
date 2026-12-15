import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { CreateAgentDialog } from '../../app/CreateAgentDialog';
import { useDashboard } from '../../app/store';
import { useAttention } from '../attention/store';
import { usePresets, type Preset } from '../palette/presets';
import { BoardView } from './BoardView';
import { useBoard, type TaskView } from './store';

const worker = {
  id: 'worker',
  name: 'Worker',
  description: 'Generic coding agent',
  icon: 'hammer',
  colour: 'blue',
  capabilities: [],
  skills: ['network-messaging'],
  instructions: 'Do the work.',
  coordinator: false,
  manager: false,
  wake_interval_s: 0,
  wake_prompt: '',
  default_cli: true,
  logo: null,
  rank: null,
  spawns: null,
} as unknown as Preset;

function task(id: string, fields: Partial<TaskView>): TaskView {
  return {
    id,
    title: id,
    description: '',
    origin: 'user',
    created_by: 'user',
    project: null,
    group: null,
    agents: [],
    state: 'todo',
    difficulty: null,
    priority: null,
    priority_by: null,
    difficulty_by: null,
    title_by: 'user',
    description_by: null,
    max_agents: null,
    autostart: true,
    lead: null,
    lead_pin: null,
    progress: null,
    milestones: [],
    order: 0,
    created_group: false,
    created_at: '2026-12-11T10:00:00Z',
    started_at: null,
    done_at: null,
    cleanup: null,
    members: [],
    metrics: { agents: 0, messages: 0, tokens: 0, calls: 0, tokens_new: 0 },
    attention: 0,
    warnings: [],
    group_name: null,
    created_by_name: null,
    ...fields,
  };
}

const running = task('Port the solver', {
  project: 'beta',
  group: 'g1',
  state: 'running',
  lead: 'a1',
  progress: 40,
  milestones: [{ id: 'm1', text: 'Builds on GPUs', by: 'a1', at: '2026-12-11T10:05:00Z', percent: 40 }],
  members: [
    { id: 'a1', name: 'Lead', preset: 'worker', state: 'working', tier: 'mid-level', role: 'plain', lead: true, other_tasks: [] },
    { id: 'a2', name: 'Helper', preset: 'worker', state: 'idle', tier: 'worker', role: 'plain', lead: false, other_tasks: [] },
  ],
  metrics: { agents: 2, messages: 12, tokens: 1_500_000, calls: 19, tokens_new: 86_000 },
  warnings: ['no_lead'],
});
const todo = task('Write docs', { order: 1 });

let calls: { method: string; path: string; body: unknown }[] = [];

function respond(method: string, path: string, body: unknown): unknown {
  if (path === '/api/board')
    return {
      tasks: [running, todo],
      projects: [
        { id: 'alpha', name: 'Alpha', groups: [{ id: 'free', name: 'Spare team', agents: 1 }] },
        { id: 'beta', name: 'Beta', groups: [] },
      ],
    };
  if (path === '/api/network') return { nodes: [{ id: 'g1', kind: 'group', name: 'Port the solver', parent: null, position: { x: 0, y: 0 }, project: 'beta', skills: [] }], edges: [], channels: [], ports: [], levels: {} };
  if (path.endsWith('/assign')) return { ...todo, project: (body as { project: string }).project, group: 'g9', state: 'staffing' };
  if (path === '/api/nodes' && method === 'POST') return { ...(body as object), id: 'new-agent', project: 'beta' };
  if (path.endsWith('/joined')) return { ...running, metrics: { ...running.metrics, agents: 3 } };
  if (path === '/api/presets') return [worker];
  if (path === '/api/runtimes') return [];
  if (path === '/api/models') return { vendors: [] };
  return {};
}

beforeEach(() => {
  calls = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (req: Request) => {
      const url = new URL(req.url);
      const body = req.method === 'GET' ? null : await req.clone().json().catch(() => null);
      calls.push({ method: req.method, path: url.pathname, body });
      return new Response(JSON.stringify(respond(req.method, url.pathname, body)), {
        status: req.method === 'POST' && url.pathname === '/api/nodes' ? 201 : 200,
        headers: { 'content-type': 'application/json' },
      });
    }),
  );
  useBoard.setState({ tasks: {}, projects: [], loaded: false, selected: null, dragging: null, error: null });
  usePresets.setState({ presets: [worker], available: true, loaded: true });
  useDashboard.setState({ projectId: 'alpha', projects: [], nodes: {}, createAgent: { open: false, defaults: {} } });
});
afterEach(() => vi.unstubAllGlobals());

function Harness() {
  const open = useDashboard((s) => s.createAgent.open);
  return (
    <>
      <BoardView params={{}} close={() => {}} />
      {open && <CreateAgentDialog />}
    </>
  );
}

describe('Tasks view', () => {
  it('shows lanes per project with their cards and the to-dos', async () => {
    render(<Harness />);
    const beta = await screen.findByRole('region', { name: 'Project Beta' });
    const card = within(beta).getByRole('article', { name: 'Task Port the solver' });
    expect(within(card).getByText('Running')).toBeTruthy();
    expect(within(card).getByText('Builds on GPUs')).toBeTruthy();
    expect(within(card).getByText(/Nobody can lead/)).toBeTruthy();
    expect(within(card).getByText('~1.5M read').getAttribute('title')).toBe(
      '19 model calls · ~86k new · ~1.5M read (each call reads the whole context again; an estimate, not a bill)',
    );
    expect(card.dataset.size).toBe('l');
    expect(within(screen.getByRole('region', { name: 'To do' })).getByText('Write docs')).toBeTruthy();
    expect(within(screen.getByRole('region', { name: 'Project Alpha' })).getByText(/Drag a to-do here/)).toBeTruthy();
  });

  it('assigns a to-do through its menu', async () => {
    render(<Harness />);
    await screen.findByText('Write docs');
    fireEvent.click(screen.getByRole('button', { name: 'Actions for Write docs' }));
    expect(screen.getByRole('menuitem', { name: 'Spare team (Alpha)' })).toBeTruthy();
    fireEvent.click(screen.getByRole('menuitem', { name: 'Assign to Beta' }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith('/assign'))).toBe(true));
    const call = calls.find((c) => c.path.endsWith('/assign'))!;
    expect(call.body).toEqual({ project: 'beta' });
    // The lanes' free groups changed with it: the board is loaded again.
    await waitFor(() => expect(calls.filter((c) => c.path === '/api/board').length).toBe(2));
  });

  it('adds an agent through the create dialog with the task group and project', async () => {
    render(<Harness />);
    const card = await screen.findByRole('article', { name: 'Task Port the solver' });
    fireEvent.click(within(card).getByRole('button', { name: 'Actions for Port the solver' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Add Worker' }));
    const dialog = await screen.findByRole('dialog');
    const defaults = useDashboard.getState().createAgent.defaults;
    expect([defaults.parent, defaults.project, defaults.preset]).toEqual(['g1', 'beta', 'worker']);
    // The project shown stays as it is: the dialog works for another one.
    expect(useDashboard.getState().projectId).toBe('alpha');
    await act(async () => fireEvent.click(within(dialog).getByRole('button', { name: 'Create' })));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith('/joined'))).toBe(true));
    const created = calls.find((c) => c.path === '/api/nodes')!.body as Record<string, unknown>;
    expect([created.parent, created.project, created.name]).toEqual(['g1', 'beta', 'Worker']);
    expect(calls.find((c) => c.path.endsWith('/joined'))!.body).toEqual({ agent: 'new-agent' });
    await waitFor(() => expect(useBoard.getState().tasks['Port the solver'].metrics.agents).toBe(3));
  });

  it('opens the sheet of an item', async () => {
    render(<Harness />);
    fireEvent.click(await screen.findByRole('button', { name: 'Port the solver' }));
    const sheet = await screen.findByRole('complementary', { name: 'task details' });
    expect((within(sheet).getByLabelText('Title') as HTMLInputElement).value).toBe('Port the solver');
    expect(within(sheet).getByText('Helper')).toBeTruthy();
    expect(within(sheet).getByText(/^19 model calls · ~86k new · ~1\.5M read \(each call/)).toBeTruthy();
    expect(within(sheet).getByRole('button', { name: 'Close task' })).toBeTruthy();
  });

  it('shows the question whether to remove the team on the card and in the sheet', async () => {
    const plan = { group: 'g1', group_agents: ['a1', 'a2'], group_groups: 0, agents: [], kept: [] };
    const review = { ...running, state: 'review' as const, attention: 1, cleanup: { attention: 'q1', agent: 'rep', plan } };
    useAttention.setState({
      loaded: true,
      available: true,
      items: {
        q1: { id: 'q1', agent: 'rep', kind: 'cleanup', summary: 'Remove its team?', created_at: '2026-12-11T10:00:00Z', resolved_at: null, project: 'beta' },
      },
    });
    render(<Harness />);
    await screen.findByRole('article', { name: 'Task Port the solver' });
    act(() => useBoard.setState((s) => ({ tasks: { ...s.tasks, [review.id]: review } })));
    const card = screen.getByRole('article', { name: 'Task Port the solver' });
    fireEvent.click(within(card).getByRole('button', { name: /Remove team\?/ }));
    const sheet = await screen.findByRole('complementary', { name: 'task details' });
    expect(within(sheet).getByText('Remove its team?')).toBeTruthy();
    expect(within(sheet).getByRole('button', { name: 'Remove team' })).toBeTruthy();
    expect(within(sheet).getByRole('button', { name: 'Keep' })).toBeTruthy();
    expect(within(sheet).getByLabelText(/Remove its team: agents, group and channels/)).toBeTruthy();
  });
});
