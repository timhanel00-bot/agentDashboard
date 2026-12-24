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
  limits: true,
  can_update: false,
  source: 'git+https://github.com/psychocoderHPC-bot/computeMCP@8c20a3d',
};

type Scenario = 'new' | 'old' | 'slurm' | 'kinds' | 'first' | 'nolimits' | 'apptainer';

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
  const open = (agent: string, name: string, project: string, state: string, active = true) => ({ agent, name, project, state, active, by_mandate: false });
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
    cpus: null,
    memory: null,
    own: { cpus: null, memory: null, host_home: null, auto_connect: null, sandbox: null, build_location: null },
    offers: [],
    open: [],
    ...over,
  });
  if (scenario === 'first') return { gateway: { ...gateway, targets: [] }, units: [], scopes, entries: [], jobs: [], mandates: [] as unknown[], folder_requests: [] as Record<string, unknown>[], folders: [] as Record<string, unknown>[] };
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
    return { gateway: { ...gateway, environments: false, limits: false, can_update: true, targets: ['hal'] }, units: old, scopes, entries: oldEntries, jobs: [], mandates: [] as unknown[], folder_requests: [] as Record<string, unknown>[], folders: [] as Record<string, unknown>[] };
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
  let jobs: Record<string, unknown>[] = [];
  let job_kinds: Record<string, unknown>[] = [];
  if (scenario === 'kinds') {
    // Rosi with a second environment and two job kinds: GPU jobs for the default environment,
    // CPU jobs (and the shared job) for the plain one.
    const rosi = units.find((u) => u.id === 'rosi')!;
    Object.assign(rosi, { jobs: true, own_file: true, can_have_environments: true, second_factor: false, login: 'connected', route: 'connected', connected_since: since(), gpus: ['nvidia'], image: 'nvidia/cuda:13.5.1-devel-ubuntu24.04' });
    units.push(unit({ id: 'rosi.plain', name: 'Plain', parent: 'rosi', env: 'plain', editable: true, server: 'compute-rosi-plain', host: 'rosi.hpc.example.org', runtime: 'apptainer', jobs: true, route: 'connected', connected_since: since() }));
    units.push(unit({ id: 'rosi.docs', name: 'Docs', parent: 'rosi', env: 'docs', editable: true, server: 'compute-rosi-docs', host: 'rosi.hpc.example.org', runtime: 'apptainer', jobs: true }));
    jobs = [
      { ...job('job-shared', 'shared', 'ready', { ready: new Date(Date.now() - 47 * 60_000).toISOString(), slurm_id: '48213', node: 'cpu044', request: {} }), unit: 'rosi.plain', job_kind: 'cpu' },
      { ...job('job-t5', 'private', 'pending', { task: 't5', task_name: 'crawler', slurm_id: '48301', request: { 'gpus-per-node': 2 } }), job_kind: 'gpu' },
    ];
    job_kinds = [kindsOfRosi()];
  }
  if (scenario === 'slurm') {
    const rosi = units.find((u) => u.id === 'rosi')!;
    Object.assign(rosi, { jobs: true, own_file: true, can_have_environments: true, login: 'connected', route: 'connected', connected_since: since(), gpus: ['nvidia'] });
    jobs = [
      job('job-shared', 'shared', 'ready', { ready: new Date(Date.now() - 47 * 60_000).toISOString(), slurm_id: '48213', node: 'gpu017', job_kind: 'gpu', request: { 'gpus-per-node': 1 } }),
      job('job-t5', 'private', 'pending', { task: 't5', task_name: 'crawler', slurm_id: '48301', job_kind: 'gpu', request: { 'gpus-per-node': 2 } }),
      job('job-t7', 'private', 'submission_unknown', { task: 't7', task_name: 'deploy', job_kind: 'cpu', request: {} }),
    ];
    // One environment runs both kinds; the shared job is a GPU job.
    const both = kindsOfRosi();
    job_kinds = [{ ...both, units: ['rosi'], shared: 'gpu', kinds: both.kinds.map((k) => ({ ...k, units: ['rosi'], default_unit: 'rosi' })) }];
  }
  const search = { running: false, source: '', version: '', lines: [], written: false, modules: [], docker: false, slurm: true, searched: [], tried: [], problem: '' };
  const load = ['source /etc/profile.d/lmod.sh', 'module load apptainer >&2'];
  const failed = { second_factor: false, login: 'connected', route: 'failed', error: 'apptainer not found.', runtime: 'apptainer' };
  const set = (id: string, over: object) => Object.assign(units.find((u) => u.id === id)!, over);
  if (scenario === 'apptainer') {
    set('rosi', { ...failed, apptainer: { ...search, searched: ['path', 'module', 'spack'], tried: ['/etc/profile.d/lmod.sh', '/opt/spack'] } });
    set('hal', { ...failed, setup_lines: ['module load singularity'], apptainer: { ...search, source: 'module', lines: load } });
  }
  if (scenario === 'slurm')
    set('rosi', { apptainer: { ...search, source: 'module', version: '1.3.4', lines: load, written: true, modules: ['apptainer/1.3.4', 'apptainer/1.2.5'] } });
  return { gateway: scenario === 'nolimits' ? { ...gateway, limits: false, can_update: true } : gateway, units, scopes, entries, jobs, job_kinds, mandates: [] as unknown[], folder_requests: [] as Record<string, unknown>[], folders: [] as Record<string, unknown>[] };
}

const kind = (over: Record<string, unknown>) => ({ account: '', qos: '', job_limit: null, start_time: '01:00:00', max_time: '08:00:00', ...over });

function kindsOfRosi() {
  return {
    machine: 'rosi',
    editable: true,
    reason: '',
    units: ['rosi', 'rosi.plain', 'rosi.docs'],
    default: 'gpu',
    shared: 'cpu',
    max_jobs: 8,
    kinds: [
      kind({ name: 'gpu', partition: 'gpu-std', node_cpus: 48, node_gpus: 4, node_memory_mib: 380000, max_cpus: 24, max_gpus: 2, max_memory_mib: 190000, units: ['rosi'], default_unit: 'rosi' }),
      kind({ name: 'cpu', partition: 'cpu-long', node_cpus: 8, node_gpus: 0, node_memory_mib: 62500, max_cpus: 8, max_gpus: 0, max_memory_mib: 62500, units: ['rosi.plain'], default_unit: 'rosi.plain', job_limit: 2 }),
    ],
  };
}

const partitions = [
  { name: 'gpu-std', up: true, time_limit: 2880, nodes: 29, idle: 1, mixed: 27, allocated: 1, kinds: ['gpu'], shapes: [{ cpus: 48, gpus: 4, gpu_type: 'v100', memory_mib: 380000, count: 22 }, { cpus: 64, gpus: 4, gpu_type: 'v100', memory_mib: 380000, count: 7 }] },
  { name: 'gpu-big', up: true, time_limit: 2880, nodes: 9, idle: 0, mixed: 0, allocated: 9, kinds: [], shapes: [{ cpus: 128, gpus: 4, gpu_type: 'a100', memory_mib: 4024000, count: 9 }] },
  { name: 'cpu-long', up: true, time_limit: 7200, nodes: 29, idle: 0, mixed: 8, allocated: 21, kinds: ['cpu'], shapes: [{ cpus: 192, gpus: 0, gpu_type: '', memory_mib: 1500000, count: 29 }] },
  { name: 'cpu-short', up: true, time_limit: 600, nodes: 30, idle: 6, mixed: 8, allocated: 16, kinds: [], shapes: [{ cpus: 192, gpus: 0, gpu_type: '', memory_mib: 1500000, count: 30 }] },
  { name: 'archive', up: false, time_limit: 20160, nodes: 4, idle: 0, mixed: 0, allocated: 0, kinds: [], shapes: [{ cpus: 40, gpus: 0, gpu_type: '', memory_mib: 380000, count: 4 }] },
];

function job(id: string, kind: 'shared' | 'private', state: string, over: Record<string, unknown>) {
  return {
    id,
    unit: 'rosi',
    kind,
    state,
    scheduler_state: state === 'pending' ? 'PENDING' : '',
    slurm_id: '',
    node: '',
    created: new Date(Date.now() - 52 * 60_000).toISOString(),
    ready: null,
    ended: null,
    reason: '',
    task: '',
    task_name: '',
    owner: '',
    ...over,
  };
}

/** Rosi's settings as the dashboard's backend reads them, and a renderer like the gateway's. */
const slurm = {
  machine: 'rosi',
  settings: {
    jobs: true,
    sbatch: {
      options: [{ key: 'ntasks-per-node', value: 1 }],
      mapping: { 'gpus-per-node': 'gres' },
    },
    srun: { options: [{ key: 'cpu-bind', value: 'none' }], mapping: {} },
    bundle: { deploy_dir: '/scratch/me/computemcp/bundle', provision_env: ['source /etc/profile.d/lmod.sh', 'module load apptainer >&2'] },
    storage: '/scratch/me/computemcp',
    job_limit: 1,
  },
  editable: true,
  reason: '',
  file: '/home/me/.config/computeMCP-gateway/systems/rosi.toml',
  checks: [
    { id: 'gateway', label: 'The gateway runs multi-job Slurm targets', state: 'ok', detail: 'computeMCP 0.2.0' },
    { id: 'bundle', label: 'The gateway deploys its helper (bundle)', state: 'ok', detail: 'It submits the jobs and starts the containers on the compute nodes.' },
    { id: 'deploy', label: 'The deploy directory is on storage the login and compute nodes share', state: 'unknown', detail: '/scratch/me/computemcp/bundle: cannot be checked from here.' },
    { id: 'kinds', label: 'The machine has a job kind', state: 'ok', detail: 'gpu, cpu' },
    { id: 'factor', label: 'The login asks for a one-time code', state: 'info', detail: 'Open the login with it; jobs keep running when the login drops.' },
  ],
};

/** One job of a kind: its share of the node, or what was asked for, within the kind's limits. */
function render(request: { job_kind: string; gpus_per_node?: number; cpus_per_node?: number; mem_per_node?: string }, k: Record<string, never>) {
  const asked = Number((request.mem_per_node ?? '0').replace('M', ''));
  if (asked > k.max_memory_mib) return { status: 409, json: { detail: { message: `requested ${asked} MiB per node exceed the limit of queue '${request.job_kind}'`, field: 'mem_per_node' } } };
  const gpus = request.gpus_per_node ?? (k.node_gpus ? 1 : 0);
  const cpus = request.cpus_per_node ?? (k.node_gpus ? (k.node_cpus / k.node_gpus) * gpus : k.node_cpus);
  const memory = asked || (k.node_gpus ? (k.node_memory_mib / k.node_gpus) * gpus : k.node_memory_mib);
  return {
    status: 200,
    json: {
      unit: 'rosi',
      plan: { nodes: 1, cpus_per_node: cpus, gpus_per_node: gpus, memory_per_node_mib: memory, exclusive: false, mode: k.node_gpus ? 'gpu-proportional' : 'cpu-proportional' },
      sbatch: [`--partition=${k.partition}`, `--time=${k.start_time}`, '--ntasks-per-node=1', ...(gpus ? [`--gres=gpu:${gpus}`] : []), '--nodes=1', `--cpus-per-task=${cpus}`, `--mem=${memory}M`],
      srun: ['--cpu-bind=none'],
      connected: true,
      shared_reuse: null,
      settings_conflict: false,
      quota_available: true,
      warning: '',
    },
  };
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
  let current = slurm;
  // HAL runs its container on the login host; its settings hold nothing for Slurm yet.
  await page.route('**/api/bridges/hal/slurm', (route) =>
    route.fulfill({
      json: {
        ...slurm,
        machine: 'hal',
        file: '/home/me/.config/computeMCP-gateway/systems/hal.toml',
        settings: {
          jobs: false,
          sbatch: { options: [], mapping: {} },
          srun: { options: [], mapping: {} },
          bundle: { deploy_dir: '', provision_env: [] },
          storage: '$HOME/computemcp',
          job_limit: 1,
        },
      },
    }),
  );
  await page.route('**/api/bridges/rosi/slurm*', (route) => {
    if (route.request().method() === 'PUT') {
      const body = route.request().postDataJSON() as typeof slurm.settings;
      sent.push({ url: new URL(route.request().url()).pathname, body });
      current = { ...current, settings: body };
    }
    return route.fulfill({ json: current });
  });
  await page.route('**/api/bridges/*/preview', (route) => {
    const asked = route.request().postDataJSON() as { job_kind: string };
    const kinds = topology.job_kinds[0].kinds as Record<string, never>[];
    return route.fulfill(render(asked, kinds.find((k) => k.name === asked.job_kind)!));
  });
  await page.route('**/api/bridges/rosi/partitions', (route) => route.fulfill({ json: { partitions, problem: '', home: '/home/me', observed: new Date().toISOString() } }));
  await page.route('**/api/bridges/rosi/job-kinds', (route) => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    sent.push({ url: new URL(route.request().url()).pathname, body });
    Object.assign(topology.job_kinds[0], body);
    return route.fulfill({ json: topology.job_kinds[0] });
  });
  await page.route('**/api/compute/jobs/*/cancel', (route) => {
    sent.push({ url: new URL(route.request().url()).pathname, body: null });
    const id = new URL(route.request().url()).pathname.split('/').at(-2);
    Object.assign(topology.jobs.find((j) => j.id === id)!, { state: 'stopping' });
    return route.fulfill({ status: 204 });
  });
  await serveFiles(page, sent);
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

const HAL_FILE = `# HAL: the GPU box in the lab
[targets.hal]
ssh_targets = ["hal"]

[targets.hal.bundle]
source = "computemcp-container"
provision-env = []

[targets.hal.container]
runtime = "docker"
image = "ubuntu:24.04"
gpus = ["nvidia"]
storage-root = "$HOME/computemcp"

[targets.hal.environments.rocm]
image = "rocm/dev-ubuntu-24.04:7.2.4-complete"
gpus = ["amd"]
idle_stop = 86400
`;

const CONFIG_FILE = `# computeMCP gateway configuration.
include = [
    "systems/hal.toml",
    "systems/rosi.toml",
]

[server]
listen = "127.0.0.1"
port = 2222

[sessions]

[clients.admin]
token_hash = "<hidden 5f0c19ab>"
targets = ["*"]
`;

/** The gateway's files as the backend serves them: a check refuses `cores`, a save keeps the text. */
async function serveFiles(page: Page, sent: { url: string; body: unknown }[]) {
  const dir = '/home/me/.config/computeMCP-gateway';
  const texts: Record<string, string> = { 'config.toml': CONFIG_FILE, 'systems/hal.toml': HAL_FILE };
  const config = {
    directory: dir,
    files: [
      { name: 'config.toml', path: `${dir}/config.toml`, reason: '', targets: [] },
      { name: 'systems/hal.toml', path: `${dir}/systems/hal.toml`, reason: '', targets: ['hal'] },
      { name: '/etc/computemcp/rosi.toml', path: '/etc/computemcp/rosi.toml', reason: `It is outside ${dir}. Edit it where it is.`, targets: ['rosi'] },
    ],
    sessions: { max_per_client: 16, idle_timeout: 3600 },
    sessions_file: '',
    restart: [] as string[],
    can_restart: true,
  };
  const file = (name: string) => ({
    name,
    path: `${dir}/${name}`,
    text: texts[name],
    hash: `${name}:${texts[name].length}`,
    clients: name === 'config.toml' ? 3 : 0,
    hidden: name === 'config.toml' ? 1 : 0,
  });
  await page.route('**/api/compute/config', (route) => route.fulfill({ json: config }));
  await page.route('**/api/compute/config/sessions', (route) => {
    config.sessions = route.request().postDataJSON();
    config.restart = ['sessions.max_per_client'];
    return route.fulfill({ json: config });
  });
  await page.route('**/api/compute/config/file*', (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: file(new URL(route.request().url()).searchParams.get('name')!) });
    const body = route.request().postDataJSON() as { name: string; text: string; hash: string };
    if (body.hash !== file(body.name).hash)
      return route.fulfill({ status: 409, json: { detail: { message: `${body.name} was changed since you opened it.`, changed: true } } });
    sent.push({ url: new URL(route.request().url()).pathname, body });
    texts[body.name] = body.text;
    return route.fulfill({ json: { saved: true, problems: [], restart: [], reconnect: ['hal', 'hal.rocm'], commands: [], note: '', file: file(body.name) } });
  });
  await page.route('**/api/compute/config/check', (route) => {
    const body = route.request().postDataJSON() as { text: string };
    const line = body.text.split('\n').findIndex((l) => l.startsWith('cores')) + 1;
    const problems = line ? [{ message: '[targets.hal.container] has unknown key(s): cores', line }] : [];
    const commands = body.text.includes('module load') ? ['provision-env of hal runs on hal: module load cuda'] : [];
    return route.fulfill({ json: { saved: false, problems, restart: [], reconnect: ['hal'], commands, note: '', file: null } });
  });
  return texts;
}

async function openMap(page: Page, request: import('@playwright/test').APIRequestContext, scenario: Scenario) {
  const projectA = (await (await request.get('/api/projects')).json())[0].id as string;
  await page.setViewportSize({ width: 1680, height: 1050 });
  await page.emulateMedia({ colorScheme: 'light' });
  const sent = await serve(page, projectA, scenario);
  await page.goto('/');
  await page.getByRole('button', { name: 'Compute', exact: true }).click();
  await expect(page.getByRole('button', { name: scenario === 'first' ? 'Add a machine' : 'Machine HAL' })).toBeVisible();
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
    body: { name: 'cuda2', image: 'nvidia/cuda:13.5.1-devel-ubuntu24.04', gpus: ['nvidia'], idle_stop: 0, offer: 'like_machine', cpus: 0, memory: '0' },
  });

  await page.waitForTimeout(800); // the rack closes its form, the map makes room for the sheet
  // An image on "+ machine": the machine form, its GPU vendors as checkboxes with what each does.
  const from = (await page.getByLabel('Image CUDA').boundingBox())!;
  const to = (await page.getByRole('button', { name: 'Add a machine' }).boundingBox())!;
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

test('a Slurm cluster is set up, previewed and its jobs steered from the map', async ({ page, request }) => {
  const sent = await openMap(page, request, 'slurm');
  const lane = page.getByLabel('Job kinds of Rosi cluster');
  await expect(lane.getByRole('button', { name: /crawler/ })).toContainText('queued');
  await expect(lane.getByRole('button', { name: /deploy/ })).toContainText('unknown');
  await page.waitForTimeout(600);
  if (shot('slurm-map')) await page.screenshot({ path: shot('slurm-map') });

  const sheet = page.getByRole('complementary', { name: 'details' });
  await page.getByRole('button', { name: 'Machine Rosi cluster' }).click();
  await expect(sheet.getByRole('radio', { name: /In Slurm jobs/ })).toBeChecked();
  if (shot('slurm-machine')) await page.screenshot({ path: shot('slurm-machine') });
  if (shot('apptainer-setup')) {
    await sheet.getByRole('button', { name: 'Setup lines' }).click();
    await page.waitForTimeout(900);
    await page.screenshot({ path: shot('apptainer-setup') });
  }
  // The settings: an option that clashes with the mapping, two private jobs.
  await sheet.getByRole('button', { name: 'Add an option' }).first().click();
  await sheet.getByLabel('Option 2').fill('gres');
  await sheet.getByLabel('Value of gres').fill('gpu:2');
  await expect(sheet).toContainText('Conflicts with passing gpus per node as --gres');
  await expect(sheet.getByRole('button', { name: 'Save', exact: true })).toBeDisabled();
  await page.waitForTimeout(500);
  if (shot('slurm-conflict')) await page.screenshot({ path: shot('slurm-conflict') });
  await sheet.getByRole('button', { name: 'Remove gres' }).click();
  await sheet.getByRole('button', { name: 'Private jobs per task: more' }).click();
  await sheet.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(sheet).toContainText('Saved to');
  const put = sent.find((x) => x.url === '/api/bridges/rosi/slurm')!.body as typeof slurm.settings;
  expect(put.job_limit).toBe(2);
  expect(put.sbatch.options).toEqual([{ key: 'ntasks-per-node', value: 1 }]);
  await sheet.evaluate((el) => (el.scrollTop = 0));
  await page.waitForTimeout(500);
  if (shot('slurm-settings')) await page.screenshot({ path: shot('slurm-settings') });

  // What if: two GPUs, drawn into the node and rendered; too much memory is refused at the control.
  await lane.getByRole('button', { name: 'Job kind gpu' }).click();
  const what = sheet.locator('.cx-whatif');
  await expect(sheet.locator('.cx-arg', { hasText: '--gres=gpu:1' })).toBeVisible();
  await what.getByRole('button', { name: '2 GPUs per node' }).click();
  await expect(sheet.locator('.cx-arg', { hasText: '--gres=gpu:2' })).toBeVisible();
  await what.scrollIntoViewIfNeeded();
  await page.waitForTimeout(500);
  if (shot('slurm-preview')) await page.screenshot({ path: shot('slurm-preview') });
  await what.getByLabel('Memory', { exact: true }).focus();
  await page.keyboard.press('End');
  await expect(what.locator('.cx-whatif__line--refused')).toContainText('Memory');
  await expect(what).toContainText('exceed the limit of queue');
  if (shot('slurm-refused')) await page.screenshot({ path: shot('slurm-refused') });
  await what.getByRole('button', { name: 'Back to the defaults' }).click();

  // A job from its tile: what it is, and Cancel.
  await lane.getByRole('button', { name: /deploy/ }).click();
  await expect(sheet).toContainText('nobody knows whether it runs');
  await expect(sheet.getByRole('button', { name: 'Cancel job' })).toBeDisabled();
  await lane.getByRole('button', { name: /crawler/ }).click();
  await expect(sheet).toContainText('2 GPUs per node');
  await page.waitForTimeout(400);
  if (shot('slurm-job')) await page.screenshot({ path: shot('slurm-job') });
  await sheet.getByRole('button', { name: 'Cancel job' }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Cancel job' }).click();
  await expect.poll(() => sent.some((x) => x.url === '/api/compute/jobs/job-t5/cancel')).toBe(true);
  await expect(sheet).toContainText('cancelling');

  await page.getByRole('button', { name: 'Environment Rosi cluster' }).click();
  await expect(sheet.getByRole('button', { name: 'Shared job exists' })).toBeDisabled();
  await page.waitForTimeout(400);
  if (shot('slurm-unit')) await page.screenshot({ path: shot('slurm-unit') });

  // A machine that runs on its login host becomes a Slurm one; what it starts with.
  await page.getByRole('button', { name: 'Settings of HAL' }).click();
  await sheet.getByRole('radio', { name: /In Slurm jobs/ }).click();
  await expect(sheet).toContainText('Before jobs work');
  await expect(sheet.getByLabel('Storage folder')).toHaveValue('$HOME/computemcp');
  await expect(sheet.getByLabel('Option 1')).toHaveValue('ntasks-per-node');
  await page.waitForTimeout(500);
  if (shot('slurm-first')) await page.screenshot({ path: shot('slurm-first') });

  await page.getByRole('button', { name: 'Add a machine' }).click();
  await sheet.getByRole('checkbox', { name: /Slurm cluster/ }).check();
  await sheet.getByText(/drag a job kind onto the machine/).scrollIntoViewIfNeeded();
  await page.getByRole('button', { name: 'toggle theme' }).click();
  await page.waitForTimeout(400);
  if (shot('slurm-add-dark')) await page.screenshot({ path: shot('slurm-add-dark') });
  await page.getByRole('button', { name: 'Machine Rosi cluster' }).click();
  await page.waitForTimeout(700);
  if (shot('slurm-dark')) await page.screenshot({ path: shot('slurm-dark') });
});

test('a file is edited in place, and an environment gets limits', async ({ page, request }) => {
  const sent = await openMap(page, request, 'new');
  const sheet = page.getByRole('complementary', { name: 'details' });

  // Limits of a new environment: one step of the ladder, and one typed value.
  await page.getByRole('button', { name: /environment drop an image/ }).first().click();
  await expect(page.getByRole('radio', { name: 'CPU cores: no limit' })).toBeChecked();
  await page.getByLabel('Environment name').fill('tests');
  await page.getByRole('radio', { name: 'CPU cores: 16' }).click();
  await page.getByLabel('Memory, exact value').click();
  await page.getByLabel('Memory, exact value').fill('96');
  await page.getByRole('button', { name: 'Advanced' }).click();
  await page.getByLabel('Home folder on the host').fill('/data/me/home');
  await page.waitForTimeout(700);
  if (shot('limits-form')) await page.screenshot({ path: shot('limits-form') });
  await page.getByRole('button', { name: 'Create', exact: true }).click();
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0].body).toMatchObject({ name: 'tests', cpus: 16, memory: '96G', host_home: '/data/me/home' });

  // The unit sheet names computeMCP's default; the machine's file opens at its table.
  await page.getByRole('button', { name: 'Settings of HAL' }).click();
  await expect(sheet).toContainText("1 core, 20 GB: computeMCP's default");
  await sheet.getByText('Default container').scrollIntoViewIfNeeded();
  await page.waitForTimeout(500);
  if (shot('limits-machine')) await page.screenshot({ path: shot('limits-machine') });
  await sheet.getByRole('button', { name: 'Edit file' }).click();
  const editor = page.getByRole('dialog', { name: 'Configuration files' });
  const text = editor.getByLabel('Text of the file');
  await expect(text).toHaveValue(HAL_FILE);

  // A key computeMCP does not know: the line is marked, nothing is saved.
  await text.fill(HAL_FILE.replace('runtime = "docker"', 'runtime = "docker"\ncores = 16'));
  await text.press('Control+s');
  await expect(editor.getByRole('alert')).toContainText('Line 11');
  await page.waitForTimeout(400);
  if (shot('file-error')) await page.screenshot({ path: shot('file-error') });

  // The right one, with a command that runs on the machine: named in the review, then saved.
  await text.fill(HAL_FILE.replace('runtime = "docker"', 'runtime = "docker"\ncpus = 16').replace('provision-env = []', 'provision-env = ["module load cuda"]'));
  await text.press('Control+s');
  await expect(editor).toContainText('runs commands on your machines');
  await expect(editor.getByRole('table', { name: 'Changed lines' })).toContainText('cpus = 16');
  await page.waitForTimeout(300);
  if (shot('file-review')) await page.screenshot({ path: shot('file-review') });
  await page.keyboard.press('Control+s');
  await expect(editor).toContainText('Saved, and the gateway loaded it');
  expect(sent.find((x) => x.url === '/api/compute/config/file')!.body).toMatchObject({ name: 'systems/hal.toml' });

  // config.toml: what is kept out of the text is said.
  await editor.getByRole('button', { name: 'config.toml' }).click();
  await expect(editor).toContainText("3 clients of the dashboard's tasks are left out here");
  await page.waitForTimeout(400);
  if (shot('file-config')) await page.screenshot({ path: shot('file-config') });
  await editor.getByRole('button', { name: 'Close the editor' }).click();

  await page.getByRole('button', { name: 'Gateway settings' }).click();
  await sheet.getByRole('button', { name: '64', exact: true }).click();
  await sheet.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(sheet).toContainText('only after a restart');
  await page.waitForTimeout(500);
  if (shot('gateway')) await page.screenshot({ path: shot('gateway') });
});

// More pictures than checks: only when screenshots are asked for.
test('limits and files in the dark, on an older gateway, and the first machine', async ({ page, request }) => {
  test.skip(!process.env.E2E_SHOTS, 'screenshots only');
  await openMap(page, request, 'nolimits');
  await page.getByRole('button', { name: /environment drop an image/ }).first().click();
  await expect(page.getByText('CPUs and memory cannot be set yet').first()).toBeVisible();
  await page.getByRole('button', { name: 'Environment ROCm 7' }).click();
  await page.waitForTimeout(700);
  await page.screenshot({ path: shot('limits-old') });
  await page.unrouteAll({ behavior: 'ignoreErrors' });

  await openMap(page, request, 'apptainer');
  await page.getByRole('button', { name: 'Environment Rosi cluster' }).click();
  await page.waitForTimeout(700);
  await page.screenshot({ path: shot('apptainer-none') });
  await page.getByRole('button', { name: 'Apptainer cannot start on HAL.' }).click();
  await page.waitForTimeout(700);
  await page.screenshot({ path: shot('apptainer-lines') });
  await page.getByRole('button', { name: 'Edit config' }).click();
  await page.waitForTimeout(900);
  await page.screenshot({ path: shot('apptainer-editor') });
  await page.getByRole('button', { name: 'Close the editor' }).click();
  await page.unrouteAll({ behavior: 'ignoreErrors' });

  await openMap(page, request, 'first');
  await page.screenshot({ path: shot('first') });
  await page.unrouteAll({ behavior: 'ignoreErrors' });

  await openMap(page, request, 'new');
  await page.getByRole('button', { name: 'toggle theme' }).click();
  await page.getByRole('button', { name: 'Environment ROCm 7' }).click();
  await page.waitForTimeout(800);
  await page.screenshot({ path: shot('limits-dark') });
  await page.getByRole('button', { name: 'Edit file' }).first().click();
  await page.getByLabel('Text of the file').press('End');
  await page.waitForTimeout(600);
  await page.screenshot({ path: shot('file-dark') });
  await page.getByRole('button', { name: 'Close the editor' }).click();
  await page.getByRole('button', { name: 'Add a machine' }).click();
  await page.getByText('CPU cores').scrollIntoViewIfNeeded();
  await page.waitForTimeout(700);
  await page.screenshot({ path: shot('limits-add-dark') });
});

test('an agent manages the bridges of a machine after one approval, until the user revokes it', async ({ page, request }) => {
  await page.setViewportSize({ width: 1680, height: 1050 });
  await page.emulateMedia({ colorScheme: 'light' });
  const projectA = (await (await request.get('/api/projects')).json())[0].id as string;
  const topology = fixture(projectA);
  const sent: string[] = [];

  // A plain worker gets the capability with both options afterwards, in its settings.
  await page.goto('/');
  await page.getByRole('button', { name: /^Worker General/ }).click();
  const inspector = page.getByRole('complementary', { name: 'inspector' });
  await inspector.getByRole('tab', { name: 'Settings' }).click();
  await inspector.getByLabel('Name', { exact: true }).fill('planner');
  await inspector.locator('summary', { hasText: /^Capabilities/ }).click();
  const compute = inspector.locator('summary', { hasText: /^Compute/ });
  const spawn = inspector.getByRole('checkbox', { name: /bridges\.spawn/ });
  if (!(await spawn.isVisible())) await compute.click();
  await spawn.check();
  await compute.scrollIntoViewIfNeeded();
  await inspector.getByRole('checkbox', { name: /after one approval per machine/ }).check();
  await inspector.getByRole('checkbox', { name: /bridges\.inspect/ }).check();
  if (shot('manage-options')) await page.screenshot({ path: shot('manage-options') });
  await inspector.getByRole('button', { name: 'Save', exact: true }).click();
  type Node = { id: string; name: string; capabilities?: string[] };
  const planner = async () => ((await (await request.get('/api/network')).json()).nodes as Node[]).find((n) => n.name === 'planner');
  await expect.poll(async () => (await planner())?.capabilities).toEqual(['bridges.inspect', 'bridges.manage', 'bridges.spawn']);
  const agent = (await planner())!;
  const worker = ((await (await request.get('/api/network')).json()).nodes as (Node & { kind: string })[]).find((n) => n.kind === 'agent' && n.id !== agent.id)!;

  const now = Date.now();
  const at = (minutes: number) => new Date(now - minutes * 60_000).toISOString();
  const ask = {
    id: 'r1', project: projectA, requested_by: agent.id, for_agent: agent.id, action: 'manage', target: 'hal', target_name: 'HAL',
    machine: 'hal', machine_name: 'HAL', environment: null, closes: [], slurm_jobs: null, scope: `project:${projectA}`,
    scope_name: 'the project Solver', units: ['HAL', 'ROCm 7', 'CUDA 13'], covers: [worker.id], reason: 'Three benchmarks wait for the same two GPUs.',
    state: 'pending', created_at: at(2), decided_at: null as string | null, result: '', error: null, attention: 'i1', needs_factor: false,
  };
  const act = (minutes: number, over: object) => ({
    at: at(minutes), action: 'open', agent: 't1', agent_name: 'bench-rocm', unit: 'hal.rocm', unit_name: 'ROCm 7', reason: '', forced: false, own: false, error: '', ...over,
  });
  const mandate = {
    id: 'm1', agent: 't3', agent_name: 'planner', project: projectA, machine: 'hal', machine_name: 'HAL', scope: `project:${projectA}`,
    scope_name: 'the project Solver', reason: ask.reason, request: 'r1', approved_at: at(1), state: 'active', ended_at: null as string | null, end_reason: '',
    own: {}, access: ['hal', 'hal.rocm', 'hal.cuda'], needs_restart: ['hal.cuda'],
    actions: [
      act(4, { reason: 'It waited longest; bench-cuda is done.' }),
      act(6, { action: 'close', agent: 't2', agent_name: 'bench-cuda', unit: 'hal.cuda', unit_name: 'CUDA 13', reason: 'No call for two hours, and you said you are done.' }),
      act(20, { agent: 't3', agent_name: 'planner', own: true }),
      act(21, { agent: 't3', agent_name: 'planner', unit: 'hal.cuda', unit_name: 'CUDA 13', own: true }),
      act(22, { agent: 't3', agent_name: 'planner', unit: 'hal', unit_name: 'HAL', own: true }),
    ],
  };
  await page.route('**/api/compute/topology', (route) => route.fulfill({ json: topology }));
  await page.route('**/api/bridge/targets*', (route) => route.fulfill({ json: topology.gateway }));
  await page.route('**/api/bridges', (route) => route.fulfill({ json: topology.units }));
  await page.route('**/api/attention?*', (route) =>
    route.fulfill({
      json:
        ask.state === 'pending'
          ? [{ id: 'i1', agent: agent.id, kind: 'bridge', project: projectA, summary: 'planner asks to manage the bridges of HAL', created_at: at(2), resolved_at: null }]
          : [],
    }),
  );
  await page.route('**/api/bridge/requests?*', (route) => route.fulfill({ json: [ask] }));
  await page.route('**/api/bridge/requests/r1/approve', (route) => {
    sent.push('approve');
    Object.assign(ask, { state: 'done', decided_at: at(0) });
    const own = (name: string, id: string) => ({ agent: 't3', name, project: 'Solver', state: 'Open', active: true, by_mandate: true, id });
    topology.mandates = [mandate];
    for (const id of ['hal', 'hal.rocm']) (topology.units.find((u) => u.id === id)!.open as unknown[]).push(own('planner', id));
    return route.fulfill({ json: ask });
  });
  await page.route('**/api/bridge/mandates/m1/revoke', (route) => {
    sent.push('revoke');
    Object.assign(mandate, { state: 'ended', ended_at: at(0), end_reason: 'You revoked it.', access: [], needs_restart: [] });
    for (const u of topology.units) u.open = (u.open as { agent: string }[]).filter((t) => t.agent !== 't3') as typeof u.open;
    return route.fulfill({ json: mandate });
  });

  await page.reload();
  await page.getByRole('navigation').getByRole('button', { name: /^Attention/ }).click();
  const item = page.locator('.ad-attention__item', { hasText: 'planner' });
  await expect(item).toContainText('without asking you again');
  await expect(item).toContainText('new or removed environments ask you every time');
  if (shot('manage-card')) await page.screenshot({ path: shot('manage-card') });
  await item.getByRole('button', { name: 'Approve: Let it manage HAL' }).click();
  await expect.poll(() => sent).toEqual(['approve']);

  await page.getByRole('button', { name: 'Compute', exact: true }).click();
  await expect(page.getByLabel('managed by planner')).toBeVisible();
  await page.waitForTimeout(1200);
  await page.getByRole('button', { name: 'Machine HAL' }).click();
  const details = page.getByRole('complementary', { name: 'details' });
  const managed = details.getByRole('group', { name: 'planner manages HAL' });
  await managed.scrollIntoViewIfNeeded();
  await expect(managed).toContainText('Opened ROCm 7 for bench-rocm');
  if (shot('manage-machine')) await page.screenshot({ path: shot('manage-machine') });

  await managed.getByRole('button', { name: 'Revoke' }).click();
  const question = page.getByRole('alertdialog');
  await expect(question).toContainText('The bridges it opened for other agents stay open');
  await question.getByRole('button', { name: 'Revoke' }).click();
  await expect(details).toContainText('Ended approvals (1)');
  await expect(page.getByLabel('managed by planner')).toHaveCount(0);
  expect(sent).toEqual(['approve', 'revoke']);
  await request.delete(`/api/nodes/${agent.id}`);
});

/** A real pointer drag of a job kind from the shelf onto an environment's module. */
async function dragKind(page: Page, kind: string, unit: string, midShot?: string) {
  const from = (await page.getByLabel(`Job kind ${kind}`, { exact: true }).boundingBox())!;
  const to = (await page.locator(`[data-unit="${unit}"]`).boundingBox())!;
  await page.mouse.move(from.x + 20, from.y + 20);
  await page.mouse.down();
  await page.mouse.move(from.x + 60, from.y - 60, { steps: 6 });
  await page.mouse.move(to.x + to.width / 2, to.y + to.height - 14, { steps: 12 });
  await page.waitForTimeout(350);
  if (midShot) await page.screenshot({ path: midShot });
  await page.mouse.up();
}

test('job kinds are dragged onto the environments of a Slurm machine and tuned in their panel', async ({ page, request }) => {
  const sent = await openMap(page, request, 'kinds');
  // One lane per kind of the environment; an environment without one says so.
  await expect(page.getByLabel('Job kinds of Rosi cluster').getByRole('button', { name: 'Job kind gpu' })).toBeVisible();
  await expect(page.getByLabel('Job kinds of Plain').getByRole('button', { name: /shared/ })).toContainText('47 min');
  await expect(page.getByLabel('Job kinds of Docs')).toContainText('no job kind yet');
  await page.waitForTimeout(600);
  if (shot('kinds-map')) await page.screenshot({ path: shot('kinds-map') });

  // A preset from the shelf, dropped on the environment without a kind: pick a partition.
  await dragKind(page, 'Test', 'rosi.docs', shot('kinds-drag'));
  const sheet = page.getByRole('complementary', { name: 'details' });
  await expect(sheet.getByText('Job kind for Docs')).toBeVisible();
  // What the machine has can be placed with one click; the partitions that fit come first.
  await expect(sheet.getByRole('button', { name: /^cpu/ })).toBeVisible();
  const options = sheet.getByRole('option');
  await expect(options.first()).toContainText('cpu-short');
  await expect(sheet.getByRole('option', { name: /archive/ })).toBeDisabled();
  await options.first().click();
  await expect(sheet.getByText('4 CPUs · 31 GiB')).toBeVisible();
  if (shot('kinds-pick')) await page.screenshot({ path: shot('kinds-pick') });
  await sheet.getByRole('button', { name: 'Add to Docs' }).click();
  const made = sent.find((x) => x.url === '/api/bridges/rosi/job-kinds')!.body as { kinds: Record<string, unknown>[]; default: string; shared: string };
  expect(made.kinds.map((k) => k.name)).toEqual(['gpu', 'cpu', 'test']);
  expect(made.kinds[2]).toMatchObject({ partition: 'cpu-short', node_cpus: 4, node_gpus: 0, max_cpus: 4, start_time: '00:10:00', max_time: '00:30:00', units: ['rosi.docs'] });
  expect([made.default, made.shared]).toEqual(['gpu', 'cpu']);

  // The panel of a kind: its size, where it is placed, what Slurm gets.
  await page.getByLabel('Job kinds of Rosi cluster').getByRole('button', { name: 'Job kind gpu' }).click();
  await expect(sheet.locator('.cx-arg', { hasText: '--partition=gpu-std' })).toBeVisible();
  await sheet.getByRole('group', { name: 'Most GPUs of one job' }).getByRole('button', { name: 'more' }).click();
  await sheet.getByRole('checkbox', { name: 'Docs' }).check();
  await sheet.getByLabel('A job that names none runs in').selectOption('rosi.docs');
  if (shot('kinds-panel')) await page.screenshot({ path: shot('kinds-panel') });
  await sheet.getByRole('button', { name: 'Save' }).click();
  const saved = sent.filter((x) => x.url === '/api/bridges/rosi/job-kinds').at(-1)!.body as { kinds: Record<string, unknown>[] };
  expect(saved.kinds[0]).toMatchObject({ name: 'gpu', max_gpus: 3, max_cpus: 36, max_memory_mib: 285000, units: ['rosi', 'rosi.docs'], default_unit: 'rosi.docs' });

  await page.getByLabel('Job kinds of Plain').getByRole('button', { name: 'Job kind cpu' }).click();
  await page.getByRole('button', { name: 'toggle theme' }).click();
  await page.waitForTimeout(300);
  if (shot('kinds-dark')) await page.screenshot({ path: shot('kinds-dark') });
});

test('a folder of the cluster is asked for, approved in Attention, given and taken back', async ({ page, request }) => {
  await page.setViewportSize({ width: 1680, height: 1050 });
  await page.emulateMedia({ colorScheme: 'light' });
  const projectA = (await (await request.get('/api/projects')).json())[0].id as string;
  const topology = fixture(projectA, 'kinds');
  const rosi = topology.units.find((u) => u.id === 'rosi')! as unknown as { open: Record<string, unknown>[] };
  rosi.open = [{ agent: 't5', name: 'crawler', project: 'Solver', state: 'Open', active: true, by_mandate: false }];
  const asked = {
    id: 'dreq_1', project: projectA, agent: 't5', agent_name: 'crawler', unit: 'rosi', unit_name: 'Rosi cluster', machine: 'rosi', client: 'c',
    path: '/project/plasma/results', access: 'rw', reason: 'The run writes 40 GB of fields, too much for the home folder.', state: 'pending',
    created_at: new Date().toISOString(), decided_at: null, decided_by: '', decided_by_name: '', note: '', approved_path: '', approved_access: null as string | null,
    handle: '', grant: '', attention: 'i1',
  };
  const folder = (id: string, path: string, access: string, by: string) => ({
    id, handle: 'data_1', agent: 't5', agent_name: 'crawler', unit: 'rosi', unit_name: 'Rosi cluster', machine: 'rosi', path, mount_path: path, access,
    approved_at: null, approved_by: by === 'the user' ? 'user' : 'planner', approved_by_name: by,
  });
  topology.folder_requests.push(asked);
  topology.folders.push(folder('dgrant_1', '/project/plasma/input', 'ro', 'planner'));
  const waiting = () => topology.folder_requests.length > 0;
  await page.route('**/api/compute/topology', (route) => route.fulfill({ json: topology }));
  await page.route('**/api/bridge/targets*', (route) => route.fulfill({ json: topology.gateway }));
  await page.route('**/api/bridges', (route) => route.fulfill({ json: topology.units }));
  await page.route('**/api/attention?*', (route) =>
    route.fulfill({
      json: waiting()
        ? [{ id: 'i1', agent: 't5', kind: 'folder', project: projectA, summary: `crawler asks to read and write the folder ${asked.path} on Rosi cluster, in its Slurm jobs there. Reason, in the agent's words: “${asked.reason}”`, created_at: asked.created_at, resolved_at: null }]
        : [],
    }),
  );
  await page.route('**/api/compute/folders/requests?*', (route) => route.fulfill({ json: topology.folder_requests }));
  await page.route('**/api/compute/folders/requests/dreq_1/approve', (route) => {
    expect(route.request().postDataJSON()).toEqual({ access: 'ro' });
    topology.folder_requests.pop();
    topology.folders.push(folder('dgrant_2', asked.path, 'ro', 'the user'));
    return route.fulfill({ json: { ...asked, state: 'approved', approved_path: asked.path, approved_access: 'ro', grant: 'dgrant_2' } });
  });
  await page.route('**/api/compute/folders', (route) => {
    const body = route.request().postDataJSON() as { path: string; access: string };
    topology.folders.push(folder('dgrant_3', body.path, body.access, 'the user'));
    return route.fulfill({ status: 201, json: topology.folders.at(-1) });
  });
  await page.route('**/api/compute/folders/dgrant_1/revoke', (route) => {
    topology.folders.splice(0, 1);
    return route.fulfill({ json: { running: 0 } });
  });

  await page.goto('/');
  await page.getByRole('button', { name: 'Compute', exact: true }).click();
  const banner = page.getByRole('region', { name: 'Requests of agents' });
  await expect(banner).toContainText('An agent asks');
  await page.getByRole('button', { name: 'Machine Rosi cluster' }).click();
  const folders = page.getByRole('region', { name: 'Folders on the cluster' });
  await folders.scrollIntoViewIfNeeded();
  await expect(folders.getByRole('group', { name: `crawler asks for ${asked.path}` })).toContainText('read and write');
  await expect(folders.getByRole('group', { name: 'crawler has /project/plasma/input' })).toContainText('approved by planner');
  if (shot('folders')) await page.screenshot({ path: shot('folders') });
  await banner.getByRole('button', { name: 'Show it' }).click();
  await expect(page.getByText('Cluster folder')).toBeVisible();
  if (shot('folders-attention')) await page.screenshot({ path: shot('folders-attention') });
  await page.locator('.ad-attention').getByRole('button', { name: 'Read only' }).click();
  await expect(banner).toBeHidden();
  await page.keyboard.press('Escape');

  await page.reload();
  await page.getByRole('button', { name: 'Compute', exact: true }).click();
  await page.getByRole('button', { name: 'Machine Rosi cluster' }).click();
  await expect(folders.getByRole('group', { name: `crawler has ${asked.path}` })).toContainText('approved by you');
  await folders.getByText('Give a folder').click();
  await folders.getByLabel('Folder on the cluster').fill('/scratch/shared');
  await folders.getByLabel('May write there').check();
  if (shot('folders-give')) await page.screenshot({ path: shot('folders-give') });
  await folders.getByRole('button', { name: 'Give', exact: true }).click();
  await expect(folders.getByRole('group', { name: 'crawler has /scratch/shared' })).toContainText('read and write');
  await folders.getByRole('group', { name: 'crawler has /project/plasma/input' }).getByRole('button', { name: 'Revoke' }).click();
  await page.getByRole('button', { name: 'Take it back' }).click();
  await expect(folders.getByRole('group', { name: 'crawler has /project/plasma/input' })).toBeHidden();
});
