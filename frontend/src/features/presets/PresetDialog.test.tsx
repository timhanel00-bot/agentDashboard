import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Schemas } from '../../api/types';
import type { GraphNode } from '../../api/types';
import { useDashboard } from '../../app/store';
import { usePresetFromNode } from './fromNode';
import '../inspector';
import { AgentPalette } from '../palette/Palette';
import { usePresets } from '../palette/presets';
import { useSkills } from '../skills/api';
import { splitSentence, withDescription } from './draft';

const SAVED: Schemas['Preset'] = {
  id: 'linter', name: 'Linter', description: 'Checks style', instructions: 'Check the style.', icon: 'bug', colour: 'teal',
  runtime: null, runtime_options: {}, agent_cli: 'claude', model: null, thinking: null, default_cli: true, default_thinking: true,
  capabilities: ['network.read'], skills: ['old-skill'], bundles: [], wake_interval_s: 600, wake_prompt: 'look', wake_for_bridges: false, coordinator: false,
  manager: false, rank: 'mid', spawns: ['worker'], plan_mode: false, order: 100, source: 'user', overrides_builtin: false,
  logo: '/api/presets/linter/logo?v=1', role_capabilities: [], role_skills: [], files: [],
};
const BUILT_IN: Schemas['Preset'] = { ...SAVED, id: 'worker', name: 'Worker', source: 'builtin', logo: null };

const embed = (name: string, extra: Record<string, unknown>) => ({
  id: name, target: 'a1', target_kind: 'agent', source_kind: 'path', source: `/home/me/${name}`, name, mode: 'copy',
  created_at: '', destination: null, setup: true, fresh: false, run: '', from_preset: false, files: 1, bytes: 1,
  skipped: [], placements: [], inherited_from: null, ...extra,
});
const AGENT_EMBEDS = [
  embed('agent-env', { destination: '~', fresh: true, run: './install.sh' }),
  embed('notes', { setup: false }),
  embed('drop.txt', { source_kind: 'upload', source: 'drop.txt' }),
  embed('data', { mode: 'link' }),
];
const AGENT_SHARES = [
  { id: 's1', level: 'task', target: 'a1', name: 'papers', bundle: 'paper-sources' },
  { id: 's2', level: 'task', target: 'a1', name: 'scratch', bundle: null },
  { id: 's3', level: 'task', target: 'other', name: 'theirs', bundle: 'x' },
];
const WORKER = {
  id: 'a1', kind: 'agent', name: 'Planner', parent: null, position: { x: 0, y: 0 }, preset: null, project: 'p1',
  preset_applied: true, role_instructions: 'Plan the work.', runtime: 'fake', runtime_options: {},
  agent_cli: 'codex', model: 'gpt-x', model_inherited: false, thinking: 'xhigh', thinking_inherited: false,
  effort: 'xhigh', unrestricted: false, capabilities: ['repos.pr'], skills: ['repo-workflow', 'network-messaging'],
  options: {
    wake_interval_s: 0, wake_prompt: '', wake_for_bridges: false, autocompact: { enabled: false, threshold: 0.8 },
    coordinator: false, manager: false, cross_project: false, rank: null, spawns: null,
  },
  state: 'idle',
};

describe('preset dialog', () => {
  let sent: { method: string; path: string; body: unknown }[];

  beforeEach(async () => {
    sent = [];
    usePresets.setState({ presets: [], available: false, loaded: false });
    useSkills.setState({ skills: [], loaded: false });
    useDashboard.setState({ nodes: {}, projects: [], runtimes: [], projectId: 'p1' });
    vi.stubGlobal(
      'fetch',
      vi.fn(async (req: Request) => {
        const path = new URL(req.url).pathname;
        if (req.method !== 'GET') {
          sent.push({ method: req.method, path: path + new URL(req.url).search, body: req.method === 'DELETE' ? null : await req.json() });
          return req.method === 'DELETE' ? new Response(null, { status: 204 }) : Response.json(SAVED);
        }
        if (path === '/api/presets') return Response.json(new URL(req.url).search ? [] : [BUILT_IN, SAVED]);
        if (path === '/api/agents/a1/embeds') return Response.json(AGENT_EMBEDS);
        if (path === '/api/shares') return Response.json(AGENT_SHARES);
        if (path === '/api/skills') return Response.json([{ name: 'repo-workflow', description: 'Branches. Read it first.' }, { name: 'network-messaging', description: '' }]);
        return Response.json({}, { status: 404 });
      }),
    );
    await act(async () => void render(<AgentPalette />));
  });
  afterEach(() => vi.unstubAllGlobals());

  const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

  it('saves a new preset with its description, options, skills and logo', async () => {
    await act(async () => void fireEvent.click(screen.getByRole('button', { name: 'Add preset…' })));
    const copy = screen.getByRole<HTMLButtonElement>('button', { name: /Copy description/ });
    expect(copy.disabled).toBe(true);
    type('Name', 'Opener');
    type('Description', 'Opens pull requests');
    fireEvent.click(copy);
    expect(screen.getByLabelText<HTMLTextAreaElement>('Role instructions').value).toBe('Opens pull requests');
    expect(copy.disabled).toBe(true);
    fireEvent.click(screen.getByRole('checkbox', { name: /repos\.pr/ }));
    fireEvent.click(await screen.findByRole('checkbox', { name: /repo-workflow/ }));
    expect(screen.queryByRole('checkbox', { name: /network-messaging/ })).toBeNull();

    const input = screen.getByLabelText('Logo');
    fireEvent.change(input, { target: { files: [new File(['x'], 'logo.gif')] } });
    expect(await screen.findByText(/must be a PNG or SVG/)).toBeTruthy();
    fireEvent.change(input, { target: { files: [new File(['<svg/>'], 'logo.svg', { type: 'image/svg+xml' })] } });
    await screen.findByRole('button', { name: 'Remove logo' });
    expect(document.querySelector<HTMLImageElement>('.pr-logo img')!.src).toContain('data:image/svg+xml');

    fireEvent.click(screen.getByRole('button', { name: 'Add preset' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(sent).toMatchObject([
      {
        method: 'POST',
        path: '/api/presets',
        body: {
          name: 'Opener', description: 'Opens pull requests', instructions: 'Opens pull requests',
          capabilities: ['repos.manage', 'repos.pr'], skills: ['repo-workflow'], logo: btoa('<svg/>'),
        },
      },
    ]);
    expect(sent[0].body).not.toHaveProperty('agent_cli'); // the project's model
  });

  it('changes a user preset, and keeps what was not touched', async () => {
    expect(document.querySelector<HTMLImageElement>('.ad-palette__entry img')!.getAttribute('src')).toBe(SAVED.logo);
    await act(async () => void fireEvent.click(screen.getByRole('button', { name: 'Edit preset Linter' })));
    type('Name', 'Style');
    fireEvent.click(screen.getByRole('checkbox', { name: /old-skill.*no longer exists/ }));
    fireEvent.change(screen.getByLabelText('Role in the network'), { target: { value: 'manager' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({
      method: 'PUT',
      path: '/api/presets/linter',
      body: { name: 'Style', icon: 'bug', colour: 'teal', wake_interval_s: 600, rank: 'mid', spawns: ['worker'], skills: [], manager: true },
    });
    expect(sent[0].body).not.toHaveProperty('logo'); // stays as saved
  });

  it('saves an own version of a built-in preset, with its look and timer', async () => {
    await act(async () => void fireEvent.click(screen.getByRole('button', { name: 'Edit preset Worker' })));
    expect(screen.getByText(/saving keeps your own version/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Delete preset|Reset/ })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'rocket' }));
    fireEvent.click(screen.getByRole('button', { name: 'amber' }));
    type('Wake interval (seconds)', '300');
    fireEvent.click(screen.getByRole('checkbox', { name: 'Limit which presets it may create' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({
      method: 'PUT',
      path: '/api/presets/worker',
      body: { name: 'Worker', icon: 'rocket', colour: 'amber', wake_interval_s: 300, wake_prompt: 'look', rank: 'mid', spawns: null, order: 100 },
    });
  });

  it('deletes a user preset after asking', async () => {
    const ask = vi.fn(() => false);
    vi.stubGlobal('confirm', ask);
    await act(async () => void fireEvent.click(screen.getByRole('button', { name: 'Edit preset Linter' })));
    await act(async () => void fireEvent.click(screen.getByRole('button', { name: 'Delete preset' })));
    expect(ask).toHaveBeenCalledOnce();
    expect(sent).toEqual([]);
    ask.mockReturnValue(true);
    fireEvent.click(screen.getByRole('button', { name: 'Delete preset' }));
    await waitFor(() => expect(sent).toEqual([{ method: 'DELETE', path: '/api/presets/linter', body: null }]));
  });

  it('shows the first sentence of a skill and keeps the rest folded', () => {
    expect(splitSentence('Write v1.2 code, e.g. tests. Use it often. Always.')).toEqual(['Write v1.2 code, e.g. tests.', 'Use it often. Always.']);
    expect(splitSentence('Branches')).toEqual(['Branches', '']);
  });

  it('unfolds a skill without ticking it', async () => {
    await act(async () => void fireEvent.click(screen.getByRole('button', { name: 'Add preset…' })));
    const more = await screen.findByRole('button', { name: 'More about repo-workflow' });
    expect(screen.queryByText(/Read it first/)).toBeNull();
    fireEvent.click(more);
    expect(screen.getByText(/Read it first/)).toBeTruthy();
    expect((screen.getByRole('checkbox', { name: /^repo-workflow/ }) as HTMLInputElement).checked).toBe(false);
  });

  it('copies the description above what is already written', () => {
    expect(withDescription('Be brief.', ' Lints ')).toBe('Lints\n\nBe brief.');
    expect(withDescription('Lints\n\nBe brief.', 'Lints')).toBe('Lints\n\nBe brief.');
    expect(withDescription('Be brief.', ' ')).toBe('Be brief.');
  });

  it('adds new presets and saves existing agents to the selected Project tab', async () => {
    fireEvent.click(screen.getByRole('tab', { name: 'Project' }));
    await act(async () => void fireEvent.click(screen.getByRole('button', { name: 'Add preset…' })));
    expect(screen.getByText(/this project only/)).toBeTruthy();
    type('Name', 'Local');
    await act(async () => void fireEvent.click(screen.getByRole('button', { name: 'Add preset' })));
    expect(sent[0]).toMatchObject({ path: '/api/presets?project=p1', body: { name: 'Local' } });

    useDashboard.setState({ nodes: { a1: WORKER as unknown as GraphNode } });
    await act(async () => usePresetFromNode.getState().open('a1'));
    await act(async () => void fireEvent.click(screen.getByRole('button', { name: 'Add preset' })));
    expect(sent[1]).toMatchObject({ path: '/api/presets?project=p1', body: { name: 'Planner' } });
  });

  it('saves an agent as a preset with its setup and says what stays behind', async () => {
    useDashboard.setState({ nodes: { a1: WORKER as unknown as GraphNode } });
    await act(async () => usePresetFromNode.getState().open('a1'));
    expect(await screen.findByText('Add Planner as a preset')).toBeTruthy();
    const note = screen.getByRole('note');
    expect(note.textContent).toContain('notes: not part of the node');
    expect(note.textContent).toContain('drop.txt: uploaded');
    expect(note.textContent).toContain('data: a link');
    expect(note.textContent).toContain('scratch: shared with this node alone');
    expect(screen.getByLabelText<HTMLInputElement>('Put it at').value).toBe('~');

    fireEvent.click(screen.getByRole('button', { name: 'Add preset' }));
    await waitFor(() => expect(sent.length).toBe(1));
    expect(sent[0]).toMatchObject({
      method: 'POST',
      path: '/api/presets',
      body: {
        name: 'Planner', instructions: 'Plan the work.', agent_cli: 'codex', model: 'gpt-x', thinking: 'xhigh',
        capabilities: ['repos.pr'], skills: ['repo-workflow'], bundles: ['paper-sources'],
        files: [{ path: '/home/me/agent-env', mode: 'copy', destination: '~', fresh: true, run: './install.sh' }],
      },
    });
  });
});
