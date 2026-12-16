import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useCapabilities } from './api';
import { PresetsView } from './PresetsView';

const json = (body: unknown) =>
  new Response(JSON.stringify(body), { status: 200, headers: { 'content-type': 'application/json' } });

describe('presets view', () => {
  beforeEach(() => {
    useCapabilities.setState({ capabilities: [], loaded: false });
    vi.stubGlobal(
      'fetch',
      vi.fn(async (req: Request) => {
        const path = new URL(req.url).pathname;
        if (path === '/api/presets')
          return json([
            {
              id: 'orchestrator', name: 'Orchestrator', description: 'Main contact', icon: 'network',
              colour: 'violet', runtime: null, runtime_options: {}, agent_cli: 'claude', model: null,
              capabilities: ['tasks.spawn'], skills: ['network-messaging'], wake_interval_s: 0,
              wake_prompt: '', wake_for_bridges: false, coordinator: false, manager: true, order: 10, source: 'builtin',
              overrides_builtin: false, instructions: '# Role: orchestrator',
              role_capabilities: ['agents.configure', 'tasks.spawn'], role_skills: ['network-management'],
            },
            {
              id: 'coordinator', name: 'Coordinator', description: 'Keeps a team in step', icon: 'workflow',
              colour: 'cyan', runtime: null, runtime_options: {}, agent_cli: 'claude', model: null,
              capabilities: [], skills: ['network-messaging'], wake_interval_s: 0,
              wake_prompt: '', wake_for_bridges: false, coordinator: true, manager: false, order: 14, source: 'builtin',
              overrides_builtin: false, instructions: '# Role: coordinator',
              role_capabilities: [], role_skills: ['network-coordination'],
            },
          ]);
        if (path === '/api/capabilities')
          return json([
            { id: 'tasks.spawn', description: 'Spawn agents', operations: [{ name: 'tasks.spawn', summary: 'Create', args: {} }] },
          ]);
        if (path === '/api/control/audit')
          return json([
            { id: 1, ts: '2026-12-04T12:00:00Z', agent: 'a1', operation: 'tasks.spawn', args: '{}', outcome: 'denied', detail: 'no capability' },
          ]);
        return new Response('{}', { status: 404 });
      }),
    );
  });
  afterEach(() => vi.unstubAllGlobals());

  it('shows presets, capabilities and the audit log', async () => {
    render(<PresetsView params={{}} close={() => {}} />);
    expect(await screen.findByText('Orchestrator')).toBeTruthy();
    expect(screen.getByText('manager')).toBeTruthy();
    expect(screen.getAllByText('coordinator').length).toBe(2); // id and role badge
    expect(screen.queryByText('super mode')).toBeNull();
    fireEvent.click(screen.getAllByRole('button', { name: 'Instructions' })[0]);
    expect(screen.getByText('# Role: orchestrator')).toBeTruthy();
    fireEvent.click(screen.getByRole('tab', { name: 'Capabilities' }));
    expect(await screen.findByText('Spawn agents')).toBeTruthy();
    fireEvent.click(screen.getByRole('tab', { name: 'Control audit' }));
    expect(await screen.findByText('no capability')).toBeTruthy();
    expect(screen.getAllByText('denied').length).toBe(2);
  });

  it('marks the capabilities and skills that come with the role', async () => {
    render(<PresetsView params={{}} close={() => {}} />);
    await screen.findByText('Orchestrator');
    const roleMarked = (text: string) => screen.getByText((_, el) => el?.classList.contains('pr-role') === true && el.textContent === text);
    expect(roleMarked('agents.configure · role').getAttribute('title')).toBe('Comes with the manager role');
    expect(roleMarked('tasks.spawn · role')).toBeTruthy(); // listed once, as the role's
    expect(roleMarked('skill network-coordination · role').getAttribute('title')).toBe('Comes with the coordinator role');
    expect(screen.getAllByText('skill network-messaging').length).toBe(2); // the presets' own
    expect(screen.queryByText('messages only')).toBeNull();
  });
});
