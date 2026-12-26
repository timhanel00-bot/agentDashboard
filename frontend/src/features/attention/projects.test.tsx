import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { useDashboard } from '../../app/store';
import { useRepos } from '../repos/api';
import { AttentionBadge, AttentionView } from './AttentionView';
import { useAttention, type AttentionItem } from './store';

const item = (id: string, project: string, extra: Partial<AttentionItem> = {}): AttentionItem => ({
  id, agent: `agent-${project}`, kind: 'blocker', summary: `needs ${id}`, created_at: '2026-01-01T00:00:00Z', resolved_at: null, project, ...extra,
});
const agent = (project: string, extra: object = {}) => ({ id: `agent-${project}`, kind: 'agent', name: `Worker ${project}`, project, agent_cli: 'claude', state: 'idle', capabilities: [], ...extra });

const project = (id: string, name: string) => ({ id, name, runtime_binding: { status: 'none', target: null } });

let sent: string[] = [];
let items: AttentionItem[] = [];
const pending = {
  id: 'r1', attention: 'repo', status: 'pending', project_id: 'b', requested_by: 'agent-b', action: 'create', host: 'github.com', forge: 'github',
  account: 'me', path: 'me/tool', private: true, description: '', reason: '', before: null, error: null, url: '', created_at: '', decided_at: null,
};

beforeEach(() => {
  sent = [];
  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url);
    sent.push(`${request.method} ${url.pathname}${url.search}`);
    const inB = url.searchParams.get('project') === 'b';
    if (url.pathname === '/api/attention') return Response.json(items);
    if (url.pathname.startsWith('/api/nodes/')) return Response.json(agent(url.pathname.slice(-1)));
    if (url.pathname === '/api/repos/forge-requests') return Response.json(inB ? [pending] : []);
    if (url.pathname === '/api/network') return Response.json({ nodes: [agent('b')], edges: [], channels: [], ports: [], levels: {}, traffic: {} });
    return Response.json([]);
  });
  useDashboard.setState({
    connection: 'open', projectId: 'a', projects: [project('a', 'Alpha'), project('b', 'Beta')] as never, nodes: { 'agent-a': agent('a') } as never,
  });
  useAttention.setState({ items: {}, project: '', agents: {}, loaded: false });
  useRepos.setState({ others: {}, loaded: false });
});
afterEach(() => {
  vi.unstubAllGlobals();
  useDashboard.setState({ connection: 'closed', projectId: null, projects: [], nodes: {} });
});

it('lists all projects first and narrows to one', async () => {
  items = [item('one', 'a'), item('two', 'b'), item('three', 'b'), item('new release', '', { kind: 'update', agent: 'program:x' })];
  render(<><AttentionBadge /><AttentionView /></>);
  await screen.findByText('needs two');
  expect(screen.getByLabelText('4 open')).toBeTruthy();
  const select = screen.getByLabelText('Project') as HTMLSelectElement;
  expect(select.value).toBe('');
  expect([...select.options].map((o) => o.text)).toEqual(['All projects (4)', 'Alpha (1)', 'Beta (2)']);
  const row = screen.getByText('needs two').closest('li')!;
  expect(within(row).getByText('Beta')).toBeTruthy();
  await within(row).findByText('Worker b'); // named although its project is not open

  fireEvent.change(select, { target: { value: 'b' } });
  expect(screen.getAllByRole('listitem')).toHaveLength(2);
  expect(screen.queryByText('needs one')).toBeNull();
  expect(screen.getByLabelText('4 open')).toBeTruthy(); // the count stays complete
  useDashboard.setState({ projects: [project('a', 'Alpha'), project('c', 'Gamma')] as never });
  await screen.findByText('needs one'); // a deleted project gives way to all
});

it('acts on items of a project that is not open', async () => {
  items = [item('repo', 'b', { kind: 'forge' }), item('login', 'b', { kind: 'signin' })];
  render(<AttentionView />);
  fireEvent.click(await screen.findByRole('button', { name: 'Create private me/tool' }));
  await waitFor(() => expect(sent.some((s) => s.startsWith('POST /api/repos/forge-requests/r1/approve'))).toBe(true));
  await screen.findByRole('button', { name: 'Sign in' });
});

it("opens the agent's project", async () => {
  items = [item('two', 'b')];
  render(<AttentionView />);
  const name = (await screen.findByText('Worker b')) as HTMLButtonElement;
  fireEvent.click(name);
  await waitFor(() => expect(useDashboard.getState()).toMatchObject({ projectId: 'b', selectedId: 'agent-b' }));
});
