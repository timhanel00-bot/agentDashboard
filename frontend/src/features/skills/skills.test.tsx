import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useDashboard } from '../../app/store';
import { useSkills } from './api';
import { SkillsTab } from './SkillsTab';
import { SkillsView } from './SkillsView';

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

const skill = (name: string, description = `About ${name}.`, words = 120) => ({
  name,
  description,
  files: ['SKILL.md'],
  updated_at: null,
  revisions: 1,
  words,
  soft_limit: 600,
  over_limit: words > 600,
});

const agent = {
  id: 'a1',
  kind: 'agent',
  name: 'alice',
  parent: 'g1',
  skills: ['alpha'],
  state: 'idle',
} as never;
const group = { id: 'g1', kind: 'group', name: 'team', parent: null, skills: ['beta'] } as never;

describe('skills', () => {
  let calls: { method: string; path: string; body: unknown }[] = [];
  beforeEach(() => {
    calls = [];
    useSkills.setState({ skills: [], loaded: false, error: null, version: 0 });
    useDashboard.setState({ nodes: { a1: agent, g1: group } });
    vi.stubGlobal(
      'fetch',
      vi.fn(async (req: Request) => {
        const url = new URL(req.url);
        const body = req.method === 'GET' ? null : await req.json().catch(() => null);
        calls.push({ method: req.method, path: url.pathname, body });
        if (url.pathname === '/api/skills')
          return json([skill('alpha', 'About alpha.', 655), skill('beta'), skill('gamma')]);
        if (url.pathname === '/api/skills/alpha')
          return json({ ...skill('alpha', 'About alpha.', 655), content: '---\nname: alpha\ndescription: x\n---\nold' });
        if (url.pathname === '/api/effective-skills/a1')
          return json([
            { name: 'alpha', description: 'About alpha.', missing: false, sources: [{ kind: 'agent', id: 'a1', name: 'alice' }] },
            { name: 'beta', description: 'About beta.', missing: false, sources: [{ kind: 'group', id: 'g1', name: 'team' }] },
            { name: 'ghost', description: '', missing: true, sources: [{ kind: 'preset', id: 'worker', name: 'Worker' }] },
            { name: 'network-management', description: 'Role.', missing: false, sources: [{ kind: 'role', id: 'manager', name: 'manager role' }] },
          ]);
        if (url.pathname === '/api/nodes/a1') return json({ ...(agent as object), ...(body as object) });
        if (url.pathname === '/api/skills/alpha/history')
          return json([
            { id: '20261204T120000000000Z', created_at: '2026-12-04T12:00:00.000Z', author: 'sm1', why: 'clarify', action: 'write', existed: true, words: 500 },
            { id: '20261203T120000000000Z', created_at: '2026-12-03T12:00:00.000Z', author: 'builtin', why: 'built-in skill', action: 'create', existed: false, words: null },
          ]);
        if (url.pathname === '/api/skills/alpha/revert') return json({ ...skill('alpha'), content: 'x' });
        return json({ detail: 'not found' }, 404);
      }),
    );
  });
  afterEach(() => vi.unstubAllGlobals());

  it('shows effective skills with their sources and assigns a skill', async () => {
    render(<SkillsTab node={useDashboard.getState().nodes.a1} />);
    expect(await screen.findByText('ghost')).toBeTruthy();
    expect(screen.getByText('missing')).toBeTruthy();
    expect(screen.getByText('group team')).toBeTruthy();
    expect(screen.getByText('preset Worker')).toBeTruthy();
    expect(screen.getByText('manager role (comes and goes with the option)')).toBeTruthy();
    await waitFor(() => expect(screen.getByRole('option', { name: 'gamma' })).toBeTruthy());
    fireEvent.change(screen.getByLabelText('Skill to add'), { target: { value: 'gamma' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true));
    const patch = calls.find((c) => c.method === 'PATCH');
    expect(patch?.path).toBe('/api/nodes/a1');
    expect(patch?.body).toEqual({ skills: ['alpha', 'gamma'] });
  });

  it('does not offer skills the node already has through another source', async () => {
    render(<SkillsTab node={useDashboard.getState().nodes.a1} />);
    await waitFor(() => expect(screen.getByRole('option', { name: 'gamma' })).toBeTruthy());
    // beta comes from the group: shown as included with its source, not offered.
    expect(screen.queryByRole('option', { name: 'beta' })).toBeNull();
    expect(screen.queryByRole('option', { name: 'alpha' })).toBeNull();
    expect(screen.getByTestId('sk-included').textContent).toContain('beta (group team)');
  });

  it('lists, edits with a reason, and restores from history', async () => {
    render(<SkillsView params={{ skill: 'alpha' }} close={() => {}} />);
    expect(await screen.findByRole('option', { name: /beta/ })).toBeTruthy();
    const editor = (await screen.findByLabelText('File content')) as HTMLTextAreaElement;
    await waitFor(() => expect(editor.value).toContain('old'));
    fireEvent.change(editor, { target: { value: '---\nname: alpha\ndescription: x\n---\nnew' } });
    fireEvent.change(screen.getByLabelText('Reason'), { target: { value: 'be clearer' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true));
    expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({
      files: { 'SKILL.md': '---\nname: alpha\ndescription: x\n---\nnew' },
      delete: [],
      why: 'be clearer',
    });

    fireEvent.click(screen.getByRole('tab', { name: 'History' }));
    expect(await screen.findByText('clarify')).toBeTruthy();
    expect(screen.getByText('by sm1')).toBeTruthy();
    vi.stubGlobal('confirm', () => true);
    expect(screen.getByText('replaced 500 words')).toBeTruthy();
    expect(screen.getByText('new skill')).toBeTruthy();
    fireEvent.click(screen.getAllByRole('button', { name: 'Restore' })[0]);
    await waitFor(() =>
      expect(calls.find((c) => c.path === '/api/skills/alpha/revert')?.body).toEqual({
        revision: '20261204T120000000000Z',
        why: '',
      }),
    );
  });

  it('filters the list', async () => {
    render(<SkillsView params={{}} close={() => {}} />);
    await screen.findByRole('option', { name: /gamma/ });
    fireEvent.change(screen.getByLabelText('Filter skills'), { target: { value: 'gam' } });
    expect(screen.queryByRole('option', { name: /alpha/ })).toBeNull();
    expect(screen.getByRole('option', { name: /gamma/ })).toBeTruthy();
  });

  it('shows size, the soft limit and growth over the history', async () => {
    render(<SkillsView params={{ skill: 'alpha' }} close={() => {}} />);
    expect(await screen.findByText('over 600 words')).toBeTruthy(); // list badge, alpha only
    expect(screen.getAllByText('120 words · 1 file').length).toBe(2);
    expect((await screen.findByTestId('sk-size')).textContent).toBe('655 words · 1 file');
    expect(screen.getByText(/over the soft limit of 600 words/)).toBeTruthy();
    expect((await screen.findByTestId('sk-growth')).textContent).toBe('500 → 655 words over 2 changes');
  });
});
