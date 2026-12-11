/**
 * The Compute view's Map, for looking at it and for the two gestures people try first.
 * Topology and gateway come from a fixture; the dashboard's API is answered by `page.route`.
 *   - "new": a gateway with environments; two machines, one with three environments, one with a
 *     second factor; two projects, a group, offers at several levels, one exclusion, tasks with
 *     open, connecting and unavailable units. Drags an image onto a rack and creates it.
 *   - "old": the gateway still runs a computeMCP without environments; one connected Docker
 *     machine and one unit the gateway does not have any more, still named by tasks.
 * With E2E_SHOTS=<dir> it saves screenshots.
 *   E2E_SHOTS=/tmp/shots npx --prefix frontend playwright test compute.spec.ts
 */
import { expect, test, type Page } from '@playwright/test';
import path from 'node:path';

const shot = (name: string) => (process.env.E2E_SHOTS ? path.join(process.env.E2E_SHOTS, `compute-${name}.png`) : undefined);

const gateway = {
  available: true,
  detail: '',
  gateway: 'http://127.0.0.1:2222',
  config: '/home/me/.config/computeMCP-gateway/config.toml',
  version: '0.2.0',
  kit: true,
  targets: ['hal', 'hal.bench', 'hal.cuda', 'hal.rocm', 'rosi'],
  ssh_config: '/home/me/.ssh/config',
  container_key: '/home/me/.config/computeMCP-gateway/container_key',
  setup_paths: [],
  environments: true,
  can_update: false,
  source: 'git+https://github.com/timhanel00-bot/computeMCP@7239f51',
};

type Scenario = 'new' | 'old';

/** When the connected containers came up: 1 h 12 min before the page loads. */
const since = () => new Date(Date.now() - 72 * 60_000).toISOString();

function fixture(projectA: string, scenario: Scenario = 'new') {
  const A = `project:${projectA}`;
  const B = 'project:other';
  const ref = (scope: string, kind: string, name: string, project = '') => ({
    scope,
    kind,
    name,
    project,
  });
  const line = (scope: ReturnType<typeof ref>, level: number, parent: string | null, state = '', runtime = '') => ({
    scope,
    level,
    parent,
    state,
    runtime,
  });
  const task = (id: string, name: string, parent: string, level: number, state: string, project: string) =>
    line(ref(`node:${id}`, 'task', name, project), level, parent, state, 'terok');
  const scopes = [
    line(ref('dashboard', 'dashboard', 'Dashboard'), 0, null),
    line(ref(A, 'project', 'Solver'), 1, 'dashboard'),
    line(ref('node:g1', 'group', 'Benchmarks', 'Solver'), 2, A),
    task('t1', 'bench-rocm', 'node:g1', 3, 'working', 'Solver'),
    task('t2', 'bench-cuda', 'node:g1', 3, 'starting', 'Solver'),
    task('t3', 'planner', A, 2, 'waiting', 'Solver'),
    task('t4', 'writer', A, 2, 'working', 'Solver'),
    line(ref(B, 'project', 'Website'), 1, 'dashboard'),
    line(ref('node:g2', 'group', 'Ops', 'Website'), 2, B),
    task('t7', 'deploy', 'node:g2', 3, 'idle', 'Website'),
    task('t5', 'crawler', B, 2, 'stopped', 'Website'),
    task('t6', 'reviewer', B, 2, 'idle', 'Website'),
  ];
  const open = (agent: string, name: string, project: string, state: string, active = true) => ({ agent, name, project, state, active });
  const unit = (over: Record<string, unknown>) => ({
    parent: null,
    env: '',
    editable: false,
    can_have_environments: false,
    idle_stop: 0,
    second_factor: false,
    login: 'connected',
    host: 'hal.lab',
    image: 'ubuntu:24.04',
    gpus: [],
    runtime: 'docker',
    configured: true,
    route: 'disconnected',
    error: '',
    connected_since: null,
    sessions: 0,
    storage: '$HOME/computemcp',
    home: '',
    own_file: false,
    jobs: false,
    offers: [],
    open: [],
    ...over,
  });
  const units = [
    unit({
      id: 'hal',
      name: 'HAL',
      server: 'compute-hal',
      can_have_environments: true,
      own_file: true,
      gpus: ['nvidia'],
      route: 'connected',
      connected_since: since(),
      sessions: 1,
      open: [open('t4', 'writer', 'Solver', 'Unavailable')],
    }),
    unit({
      id: 'hal.rocm',
      name: 'ROCm 7',
      parent: 'hal',
      env: 'rocm',
      editable: true,
      server: 'compute-hal-rocm',
      image: 'rocm/dev-ubuntu-24.04:7.2.4-complete',
      gpus: ['amd'],
      idle_stop: 86400,
      route: 'connected',
      connected_since: new Date(Date.now() - 9 * 60_000).toISOString(),
      sessions: 1,
      open: [open('t1', 'bench-rocm', 'Solver', 'Open')],
    }),
    unit({
      id: 'hal.cuda',
      name: 'CUDA 13',
      parent: 'hal',
      env: 'cuda',
      editable: true,
      server: 'compute-hal-cuda',
      image: 'nvidia/cuda:13.5.1-devel-ubuntu24.04',
      gpus: ['nvidia'],
      idle_stop: 3600,
      route: 'connecting',
      open: [open('t2', 'bench-cuda', 'Solver', 'Unknown')],
    }),
    unit({
      id: 'hal.bench',
      name: 'oneAPI bench',
      parent: 'hal',
      env: 'bench',
      editable: true,
      server: 'compute-hal-bench',
      image: 'intel/oneapi-basekit:2025.3.2-0-devel-ubuntu24.04',
      gpus: ['intel'],
      route: 'disconnected',
    }),
    unit({
      id: 'rosi',
      name: 'Rosi cluster',
      server: 'compute-rosi',
      host: 'rosi.hpc.example.org',
      runtime: 'apptainer',
      second_factor: true,
      login: 'waiting',
      image: 'ubuntu:24.04',
      route: 'disconnected',
      can_have_environments: false,
      open: [open('t5', 'crawler', 'Website', 'Closed', false), open('t6', 'reviewer', 'Website', 'Unknown')],
    }),
  ];
  for (const u of units) {
    if (u.parent) u.login = 'connected';
    if (u.runtime === 'docker') u.home = `$HOME/computemcp/${u.id}/home`;
  }
  if (scenario === 'old') {
    // The user's computer: the old gateway, HAL alone, and rosi that the gateway has forgotten.
    const named = scopes.filter((s) => s.scope.kind === 'task').map((s) => open(s.scope.scope.slice(5), s.scope.name, s.scope.project, 'Closed', false));
    const old = [
      { ...units[0], open: [] },
      unit({ id: 'rosi', name: 'rosi', server: 'compute-rosi', host: '', image: '', runtime: '', storage: '', configured: false, login: '', open: named }),
    ];
    const oldEntries = [
      { unit: 'hal', scope: 'dashboard', offered: true },
      { unit: 'rosi', scope: A, offered: true },
    ];
    return { gateway: { ...gateway, environments: false, can_update: true, targets: ['hal'] }, units: old, scopes, entries: oldEntries };
  }
  const entries = [
    { unit: 'hal', scope: 'dashboard', offered: true },
    { unit: 'hal', scope: 'node:g1', offered: false },
    { unit: 'hal.rocm', scope: A, offered: true },
    { unit: 'hal.cuda', scope: 'node:g1', offered: true },
    { unit: 'hal.bench', scope: 'node:t3', offered: true },
    { unit: 'rosi', scope: B, offered: true },
  ];
  // What the List shows: each offer with what is left out below it.
  const refOf = (id: string) => scopes.find((s) => s.scope.scope === id)!.scope;
  const below = (inner: string, outer: string): boolean => {
    const line = scopes.find((s) => s.scope.scope === inner);
    return !!line?.parent && (line.parent === outer || below(line.parent, outer));
  };
  for (const u of units) {
    const own = entries.filter((e) => e.unit === u.id);
    (u as { offers: unknown[] }).offers = own
      .filter((e) => e.offered)
      .map((e) => ({ scope: refOf(e.scope), excluded: own.filter((x) => !x.offered && below(x.scope, e.scope)).map((x) => refOf(x.scope)) }));
  }
  return { gateway, units, scopes, entries };
}

async function serve(page: Page, projectA: string, scenario: Scenario = 'new') {
  const topology = fixture(projectA, scenario);
  const sent: { url: string; body: unknown }[] = [];
  await page.route('**/api/compute/topology', (route) => route.fulfill({ json: topology }));
  await page.route('**/api/bridge/targets*', (route) => route.fulfill({ json: topology.gateway }));
  await page.route('**/api/bridges/*/environments', (route) => {
    sent.push({ url: new URL(route.request().url()).pathname, body: route.request().postDataJSON() });
    return route.fulfill({ status: 201, json: { ...topology.units[0], id: 'hal.cuda-2', parent: 'hal', name: 'cuda' } });
  });
  await page.route('**/api/bridges', (route) => route.fulfill({ json: topology.units }));
  await page.route('**/api/bridges/*/scopes', (route) =>
    route.fulfill({
      json: topology.scopes.map((s) => ({
        scope: s.scope,
        level: s.level,
        offered: ['dashboard', `project:${projectA}`].includes(s.scope.scope),
      })),
    }),
  );
  return sent;
}

async function openMap(page: Page, request: import('@playwright/test').APIRequestContext, scenario: Scenario) {
  const projectA = (await (await request.get('/api/projects')).json())[0].id as string;
  await page.setViewportSize({ width: 1680, height: 1050 });
  await page.emulateMedia({ colorScheme: 'light' });
  const sent = await serve(page, projectA, scenario);
  await page.goto('/');
  await page.getByRole('button', { name: 'Compute', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Machine HAL' })).toBeVisible();
  await page.waitForTimeout(1200); // cables draw in
  return sent;
}

/** A real pointer drag of an image cartridge onto a machine's rack; `shot` is taken mid-drag. */
async function dragImage(page: Page, image: string, machine: string, midShot?: string) {
  const from = (await page.getByLabel(`Image ${image}`).boundingBox())!;
  const to = (await page.locator(`[data-machine="${machine}"]`).boundingBox())!;
  await page.mouse.move(from.x + 20, from.y + 20);
  await page.mouse.down();
  await page.mouse.move(from.x + 60, from.y - 60, { steps: 6 });
  await page.mouse.move(to.x + to.width / 2, to.y + 110, { steps: 12 });
  await page.waitForTimeout(350);
  if (midShot) await page.screenshot({ path: midShot });
  await page.mouse.up();
}

test('an image dragged onto a machine becomes an environment', async ({ page, request }) => {
  const sent = await openMap(page, request, 'new');
  await expect(page.getByRole('button', { name: 'Environment ROCm 7' })).toContainText(/running · 9 min/);
  await expect(page.getByRole('button', { name: 'Environment oneAPI bench' })).toContainText('stopped or not created yet');
  if (shot('states')) await page.screenshot({ path: shot('states') });
  await dragImage(page, 'CUDA', 'hal', shot('dragging'));
  await expect(page.getByLabel('Environment name')).toHaveValue('cuda');
  await page.getByLabel('Environment name').fill('cuda2');
  await page.waitForTimeout(400);
  if (shot('form')) await page.screenshot({ path: shot('form') });
  await page.getByRole('button', { name: 'Create', exact: true }).click();
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0]).toEqual({
    url: '/api/bridges/hal/environments',
    body: { name: 'cuda2', image: 'nvidia/cuda:13.5.1-devel-ubuntu24.04', gpus: ['nvidia'], idle_stop: 0, offer: 'like_machine' },
  });

  // An image on "+ machine": the machine form, its GPU vendors as checkboxes with what each does.
  const from = (await page.getByLabel('Image CUDA').boundingBox())!;
  const to = (await page.getByRole('button', { name: 'machine', exact: true }).boundingBox())!;
  await page.mouse.move(from.x + 20, from.y + 20);
  await page.mouse.down();
  await page.mouse.move(to.x + to.width / 2, to.y + to.height / 2, { steps: 10 });
  await page.mouse.up();
  const sheet = page.getByRole('complementary', { name: 'details' });
  await sheet.getByRole('checkbox', { name: 'amd' }).check();
  await expect(sheet).toContainText('does not bring ROCm/HIP for AMD');
  await page.mouse.move(5, 600);
  await page.waitForTimeout(600);
  if (shot('add-machine')) await page.screenshot({ path: shot('add-machine') });
});

test('with the old gateway every blocked step says why and offers the way out', async ({ page, request }) => {
  await openMap(page, request, 'old');
  const banner = page.getByRole('region', { name: 'computeMCP update' });
  await expect(banner).toContainText('Environments need a newer computeMCP');
  await expect(banner.getByRole('button', { name: 'Update computeMCP' })).toBeVisible();
  await expect(page.locator('[data-machine="rosi"]')).toContainText('Forget it');
  if (shot('old')) await page.screenshot({ path: shot('old') });

  await dragImage(page, 'ROCm', 'hal', shot('old-dragging'));
  await expect(page.locator('[data-machine="hal"]')).toContainText('knows no environments');
  await expect(page.getByRole('status')).toContainText('No environment on HAL');
  await page.waitForTimeout(150);
  if (shot('old-refused')) await page.screenshot({ path: shot('old-refused') });

  await page.getByRole('button', { name: 'Environment HAL' }).click();
  const sheet = page.getByRole('complementary', { name: 'details' });
  await expect(sheet).toContainText('Kept between connections');
  await expect(sheet).toContainText('$HOME/computemcp/hal/home');
  await page.mouse.move(5, 600);
  await page.waitForTimeout(700);
  if (shot('old-container')) await page.screenshot({ path: shot('old-container') });

  await page.getByRole('button', { name: 'Settings of HAL' }).click();
  await expect(sheet).toContainText('Machine settings');
  await expect(sheet).toContainText('systems/hal.toml');
  await page.mouse.move(5, 600);
  await page.waitForTimeout(700);
  if (shot('old-machine')) await page.screenshot({ path: shot('old-machine') });

  await page.getByRole('radio', { name: 'List' }).click();
  await expect(page.getByRole('region', { name: 'computeMCP update' })).toBeVisible();
});

test('the Compute map shows machines, environments and who may use them', async ({ page, request }) => {
  await openMap(page, request, 'new');
  await expect(page.getByRole('button', { name: 'Task bench-rocm' })).toBeVisible();
  if (shot('light')) await page.screenshot({ path: shot('light') });
  if (shot('scopes'))
    await page.screenshot({
      path: shot('scopes'),
      clip: { x: 880, y: 190, width: 520, height: 340 },
    });

  await page.getByRole('button', { name: 'Environment ROCm 7' }).hover();
  await page.waitForTimeout(500);
  if (shot('hover')) await page.screenshot({ path: shot('hover') });

  await page.getByRole('button', { name: 'Environment ROCm 7' }).click();
  await expect(page.getByRole('complementary', { name: 'details' })).toContainText('compute-hal-rocm');
  await page.mouse.move(5, 300);
  await page.waitForTimeout(700);
  if (shot('selected')) await page.screenshot({ path: shot('selected') });
  await page.getByRole('button', { name: 'Close details' }).click();

  await page.getByRole('button', { name: 'Expand Website' }).click();
  await page.getByRole('button', { name: 'toggle theme' }).click();
  await page.mouse.move(5, 300);
  await page.waitForTimeout(1000);
  if (shot('dark')) await page.screenshot({ path: shot('dark') });

  await page.getByRole('button', { name: 'Machine Rosi cluster' }).click();
  await expect(page.getByRole('complementary', { name: 'details' })).toContainText('asks for a one-time code');
  await page.mouse.move(5, 300);
  await page.waitForTimeout(700);
  if (shot('machine-dark')) await page.screenshot({ path: shot('machine-dark') });

  await page.getByRole('radio', { name: 'List' }).click();
  await expect(page.getByText('Compute bridges')).toBeVisible();
  await page.waitForTimeout(500);
  if (shot('list')) await page.screenshot({ path: shot('list') });
  await page.getByRole('radio', { name: 'Map' }).click();
});
