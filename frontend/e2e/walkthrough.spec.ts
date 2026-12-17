import { expect, test, type Page } from '@playwright/test';

test.describe.configure({ mode: 'serial' });

let page: Page;

const canvas = () => page.locator('.ad-canvas .react-flow__pane');
const card = (name: string) =>
  page.locator('.react-flow__node').filter({ has: page.locator('.ad-node__name', { hasText: new RegExp(`^${name}$`) }) });

const SHOTS = process.env.E2E_SHOTS;

/** Screenshot the current screen in light and dark (through the header toggle) into E2E_SHOTS. */
async function shots(name: string) {
  if (!SHOTS) return;
  const toggle = page.getByRole('button', { name: 'toggle theme' });
  for (const theme of ['light', 'dark']) {
    if ((await page.locator('html').getAttribute('data-theme')) !== theme) await toggle.click();
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
    await page.waitForTimeout(150);
    await page.screenshot({ path: `${SHOTS}/${name}-${theme}.png` });
  }
  await toggle.click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
}

/** Wait until the canvas viewport stops moving (fit-view animations). */
async function settle() {
  const viewport = page.locator('.react-flow__viewport');
  let last = '';
  for (let i = 0; i < 40; i++) {
    const now = (await viewport.getAttribute('style')) ?? '';
    if (now === last) return;
    last = now;
    await page.waitForTimeout(120);
  }
}

async function center(locator: ReturnType<Page['locator']>) {
  const box = await locator.boundingBox();
  if (!box) throw new Error('no box');
  return { x: box.x + box.width / 2, y: box.y + box.height / 2 };
}

test.beforeAll(async ({ browser }) => {
  page = await browser.newPage();
  page.on('pageerror', (e) => console.log('PAGEERROR', e.message));
  page.on('console', (m) => {
    if (m.type() === 'error') console.log('CONSOLE', m.text());
  });
});

// Playwright requires the fixtures argument to be a destructuring pattern.
// eslint-disable-next-line no-empty-pattern
test.afterEach(async ({}, info) => {
  if (info.status !== info.expectedStatus) await page.screenshot({ path: info.outputPath('failure.png') });
});

test.afterAll(async () => {
  await page.close();
});

test('a fresh network shows the orchestrator in the centre', async () => {
  await page.goto('/');
  const orch = card('Orchestrator');
  await expect(orch).toBeVisible();
  await expect(page.getByText('live')).toBeVisible();
  // The view fits once the first nodes arrive (animated): poll until it settles. The fit leaves
  // room for the breadcrumbs above and the minimap below (72 px top, 140 px bottom, 48/64 px sides).
  await expect
    .poll(async () => {
      const c = await center(orch);
      const pane = (await canvas().boundingBox())!;
      const mid = { x: pane.x + 48 + (pane.width - 112) / 2, y: pane.y + 72 + (pane.height - 212) / 2 };
      return Math.max(Math.abs(c.x - mid.x), Math.abs(c.y - mid.y));
    })
    .toBeLessThan(40);
});

test('a fresh start lands in empty_project; rename it by clicking its tab', async () => {
  const tabs = page.getByRole('navigation', { name: 'projects' });
  await expect(tabs.getByRole('tab')).toHaveText(['empty_project']);
  await expect(tabs.getByRole('tab', { name: 'empty_project' })).toHaveAttribute('aria-selected', 'true');
  await tabs.getByRole('tab', { name: 'empty_project' }).click();
  const input = page.getByLabel('project name');
  await input.fill('Research');
  await input.press('Enter');
  await expect(tabs.getByRole('tab')).toHaveText(['Research']);
  // Nobody is asked for a terok project: not on the card, not when creating an agent.
  await expect(page.getByText(/terok project/i)).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole('navigation', { name: 'projects' }).getByRole('tab')).toHaveText(['Research']);
  await expect(card('Orchestrator')).toBeVisible();
});

test('drag a preset onto the canvas and create a blank agent', async () => {
  const pane = await canvas().boundingBox();
  await page.locator('.ad-palette__item', { hasText: /^Worker/ }).dragTo(canvas(), {
    targetPosition: { x: pane!.width / 2 + 0, y: 90 },
  });
  await expect(card('Worker')).toBeVisible();

  await page.locator('.ad-palette__item', { hasText: /^Blank agent/ }).dragTo(canvas(), {
    targetPosition: { x: 120, y: pane!.height - 140 },
  });
  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();
  await dialog.getByLabel('Name').fill('Scratch');
  await dialog.getByRole('button', { name: /create/i }).click();
  await expect(dialog).toBeHidden();
  await expect(card('Scratch')).toBeVisible();
});

async function connect(from: string, to: string) {
  const handle = card(from).locator('.ad-handle').first();
  const a = await center(handle);
  const b = await center(card(to));
  await page.mouse.move(a.x, a.y);
  await page.mouse.down();
  await page.mouse.move((a.x + b.x) / 2, (a.y + b.y) / 2, { steps: 8 });
  await page.mouse.move(b.x, b.y, { steps: 8 });
  await page.mouse.up();
}

const edgeLabel = (name: string) =>
  page.locator('.ad-edge-label', { has: page.locator('.ad-edge-label__name', { hasText: new RegExp(`^${name}$`) }) });

test('draw a channel, rename it, delete it', async () => {
  const before = await page.locator('.ad-edge-label').count();
  await connect('Worker', 'Scratch');
  await expect(page.locator('.ad-edge-label')).toHaveCount(before + 1);
  const label = page.locator('.ad-edge-label').last();
  const name = await label.locator('.ad-edge-label__name').innerText();
  await label.dblclick();
  const input = page.getByLabel('Channel name');
  await input.fill('scratchpad');
  await input.press('Enter');
  await expect(edgeLabel('scratchpad')).toBeVisible();
  expect(name).not.toBe('scratchpad');
  await edgeLabel('scratchpad').click();
  await edgeLabel('scratchpad').getByRole('button', { name: 'Delete edge' }).click();
  await expect(edgeLabel('scratchpad')).toHaveCount(0);

  // A channel that stays: orchestrator to worker, renamed "tasks".
  await connect('Orchestrator', 'Worker');
  await expect(page.locator('.ad-edge-label')).toHaveCount(before + 1);
  await page.locator('.ad-edge-label').last().dblclick();
  await page.getByLabel('Channel name').fill('tasks');
  await page.getByLabel('Channel name').press('Enter');
  await expect(edgeLabel('tasks')).toBeVisible();
});

async function dragNode(locator: ReturnType<Page['locator']>, to: { x: number; y: number }) {
  // Grab the card by its title row, away from handles and fold-outs.
  const head = locator.locator('.ad-node__head');
  const a = await center(head);
  await page.mouse.move(a.x, a.y);
  await page.mouse.down();
  await page.mouse.move(a.x + 10, a.y + 10, { steps: 3 });
  await page.mouse.move(to.x, to.y, { steps: 12 });
  await page.mouse.up();
}

const byName = (sel: string, name: string) =>
  page.locator(sel).filter({ has: page.locator('.ad-node__name, .ad-frame__name', { hasText: new RegExp(`^${name}$`) }) });
/** A closed group (a card) and an expanded group (a frame), by name. */
const groupCard = (name = 'Group') => byName('.react-flow__node-group', name);
const frame = (name = 'Group') => byName('.react-flow__node-frame', name);
const port = (channel: string) => page.locator('.react-flow__node-port').filter({ hasText: new RegExp(`^${channel}`) });

async function expand(name = 'Group') {
  await settle();
  await groupCard(name).locator('.ad-node__head').click();
  await expect(frame(name)).toBeVisible();
  await settle();
}

async function collapse(name = 'Group') {
  // Zooming to an inner frame may have moved this frame's title bar out of view.
  await page.getByRole('button', { name: 'Fit', exact: true }).click();
  await settle();
  await frame(name)
    .getByRole('button', { name: `Collapse ${name}` })
    .click();
  await expect(frame(name)).toHaveCount(0);
  await expect(groupCard(name)).toBeVisible();
}

type Net = {
  nodes: { id: string; name: string; kind: string; parent: string | null }[];
  edges: { id: string; channel: string; scope: string | null }[];
  channels: { id: string; name: string }[];
};
const network = async (): Promise<Net> => (await page.request.get('/api/network')).json();

/** Screen coordinates of both ends of a drawn edge. */
async function edgeEnds(id: string) {
  return page.evaluate((edgeId) => {
    const path = document.querySelector(
      `.react-flow__edge[data-id="${edgeId}"] path.react-flow__edge-path`,
    ) as SVGPathElement | null;
    if (!path) return null;
    const m = path.getScreenCTM()!;
    const at = (l: number) => {
      const p = path.getPointAtLength(l);
      return { x: p.x * m.a + p.y * m.c + m.e, y: p.x * m.b + p.y * m.d + m.f };
    };
    return [at(0), at(path.getTotalLength())];
  }, id);
}

/** Whether a point lies on (or within a few pixels of) an element. */
async function touches(point: { x: number; y: number }, locator: ReturnType<Page['locator']>, slack = 6) {
  const b = (await locator.boundingBox())!;
  return (
    point.x >= b.x - slack && point.x <= b.x + b.width + slack && point.y >= b.y - slack && point.y <= b.y + b.height + slack
  );
}

test('stack two agents into a group, expand it in place, follow a channel across the border', async () => {
  // Scratch onto Worker: Worker's channel "tasks" now enters the group through a port.
  await dragNode(card('Scratch'), await center(card('Worker')));
  await expect(groupCard()).toHaveCount(1);
  await expect(card('Worker')).toHaveCount(0);
  await expect(groupCard()).toContainText('2 members');
  await expect(groupCard()).toContainText('1 port');
  await expect(edgeLabel('tasks')).toBeVisible();

  // A third member from the palette, dropped onto the group card.
  await page.locator('.ad-palette__item', { hasText: /^Reviewer/ }).dragTo(groupCard().locator('.ad-node__head'));
  await expect(groupCard()).toContainText('3 members');

  // Expand in place: the frame holds the members, the top level stays around it, and the outside
  // channel ends at a port marker on the border.
  await expand();
  await expect(card('Orchestrator')).toBeVisible();
  await expect(card('Worker')).toBeVisible();
  await expect(port('tasks')).toBeVisible();
  await expect(page.locator('.ad-crumbs__item', { hasText: 'Group' })).toBeVisible();

  // Follow "tasks": orchestrator -> port marker (outer edge), port marker -> Worker (inner edge).
  const net = await network();
  const tasks = net.channels.find((c) => c.name === 'tasks')!;
  const outer = net.edges.find((e) => e.channel === tasks.id && e.scope === null)!;
  const inner = net.edges.find((e) => e.channel === tasks.id && e.scope !== null)!;
  const [o1, o2] = (await edgeEnds(outer.id))!;
  expect((await touches(o1, card('Orchestrator'))) || (await touches(o2, card('Orchestrator')))).toBe(true);
  expect((await touches(o1, port('tasks'))) || (await touches(o2, port('tasks')))).toBe(true);
  const [i1, i2] = (await edgeEnds(inner.id))!;
  expect((await touches(i1, port('tasks'))) || (await touches(i2, port('tasks')))).toBe(true);
  expect((await touches(i1, card('Worker'))) || (await touches(i2, card('Worker')))).toBe(true);

  // Wire the port to a second member.
  const edgesBefore = await page.locator('.react-flow__edge').count();
  const h = await center(port('tasks').locator('.ad-handle'));
  const t = await center(card('Scratch'));
  await page.mouse.move(h.x, h.y);
  await page.mouse.down();
  await page.mouse.move(t.x, t.y, { steps: 12 });
  await page.mouse.up();
  await expect(page.locator('.react-flow__edge')).toHaveCount(edgesBefore + 1);
  await page.mouse.click(5, 5); // move the pointer off the canvas
  await shots('group-expanded');

  // Collapse: back to the card, with the channel ending at the card.
  await collapse();
  await expect(card('Worker')).toHaveCount(0);
  await expect(edgeLabel('tasks')).toBeVisible();
});

test('nested groups expand from the top level, are remembered, and collapse', async () => {
  await expand();
  // A preset dropped into the open frame lands inside the group, where it was dropped.
  const f = (await frame().boundingBox())!;
  const pane = (await canvas().boundingBox())!;
  const drop = { x: f.x + f.width / 2 - pane.x, y: f.y + f.height - 40 - pane.y };
  await page.locator('.ad-palette__item', { hasText: /^Reporter/ }).dragTo(canvas(), { targetPosition: drop });
  await expect(card('Reporter')).toBeVisible();
  await expect(frame()).toContainText('4 members');
  // Another preset onto it stacks them into a group nested in the first.
  await settle();
  await page.locator('.ad-palette__item', { hasText: /^Benchmark/ }).dragTo(card('Reporter').locator('.ad-node__head'));
  await expect(card('Reporter')).toHaveCount(0);
  const net = await network();
  const nested = net.nodes.find((n) => n.kind === 'group' && n.parent !== null)!;
  await page.request.patch(`/api/nodes/${nested.id}`, { data: { name: 'Inner' } });
  await expect(groupCard('Inner')).toBeVisible();

  // Nested expand: both frames are open, the inner one inside the outer.
  await expand('Inner');
  await expect(frame()).toBeVisible();
  await expect(card('Reporter')).toBeVisible();
  await expect(card('Benchmark')).toBeVisible();
  const outerBox = (await frame().boundingBox())!;
  const innerBox = (await frame('Inner').boundingBox())!;
  expect(innerBox.x).toBeGreaterThan(outerBox.x);
  expect(innerBox.y + innerBox.height).toBeLessThan(outerBox.y + outerBox.height);

  // Collapsing the outer group hides the inner one; expanding it brings the inner frame back.
  await collapse();
  await expect(frame('Inner')).toHaveCount(0);
  await expect(card('Benchmark')).toHaveCount(0);
  await expand();
  await expect(frame('Inner')).toBeVisible();

  // Kept across a reload.
  await page.reload();
  await expect(frame('Inner')).toBeVisible();
  await expect(frame()).toBeVisible();
  await page.getByRole('button', { name: 'Fit', exact: true }).click();
  await settle();
  await shots('nested-expanded');

  // Escape collapses the innermost open group holding the selection, then the next one out.
  await card('Benchmark').locator('.ad-node__head').click();
  await page.keyboard.press('Escape');
  await expect(frame('Inner')).toHaveCount(0);
  await expect(inspector().locator('.ad-inspector__name')).toHaveText('Inner');
  await page.keyboard.press('Escape');
  await expect(frame()).toHaveCount(0);
});

test('drag a member out over the border and back in; connect from outside to a nested member', async () => {
  await expand();
  // Out: release the reviewer below the frame.
  let f = (await frame().boundingBox())!;
  const pane = (await canvas().boundingBox())!;
  const below = { x: f.x + f.width / 2, y: Math.min(f.y + f.height + 50, pane.y + pane.height - 10) };
  if (below.y < f.y + f.height + 10) throw new Error('no room below the frame');
  await dragNode(card('Reviewer'), below);
  await expect(frame()).toContainText('3 members');
  await expect(card('Reviewer')).toBeVisible();
  const net = await network();
  expect(net.nodes.find((n) => n.name === 'Reviewer')!.parent).toBeNull();

  // In: release it on an empty spot inside the frame.
  await settle();
  f = (await frame().boundingBox())!;
  await dragNode(card('Reviewer'), { x: f.x + f.width / 2, y: f.y + f.height - 34 });
  await expect(frame()).toContainText('4 members');
  // ... and out again, to stay at the top level.
  await settle();
  f = (await frame().boundingBox())!;
  const p2 = (await canvas().boundingBox())!;
  await dragNode(card('Reviewer'), { x: f.x + f.width / 2, y: Math.min(f.y + f.height + 50, p2.y + p2.height - 10) });
  await expect(frame()).toContainText('3 members');

  // One step from an outside agent to a member of the nested group: the outer edge and a port on
  // each border are created together.
  await expand('Inner');
  // The project tabs take a row: show the whole network so the reviewer's handle is clear of
  // the zoom controls.
  await page.getByRole('button', { name: 'Fit', exact: true }).click();
  await settle();
  const portsBefore = await page.locator('.react-flow__node-port').count();
  await connect('Reviewer', 'Benchmark');
  await expect(page.locator('.react-flow__node-port')).toHaveCount(portsBefore + 2);
  await expect(page.locator('.ad-port[data-connected]')).toHaveCount(portsBefore + 2);
  await page.mouse.click(5, 5);
  await page.getByRole('button', { name: 'Fit', exact: true }).click();
  await settle();
  await shots('channel-across-borders');
  await collapse('Inner');
  await collapse();
});

const inspector = () => page.getByRole('complementary', { name: 'inspector' });
const chat = () => page.locator('.ad-chat').last();
const transcript = () => chat().getByRole('log', { name: 'transcript' });

async function prompt(text: string) {
  const box = chat().getByRole('textbox', { name: 'prompt' });
  await box.fill(text);
  await box.press('Enter');
}

test('start an agent, chat with it, queue a prompt, answer a permission request', async () => {
  await card('Orchestrator').locator('.ad-node__head').click();
  await expect(inspector().locator('.ad-inspector__name')).toHaveText('Orchestrator');
  await inspector().locator('.ad-inspector__actions').getByRole('button', { name: 'Start' }).click();
  await expect(card('Orchestrator').locator('.ad-node__state')).toHaveText(/idle/i);
  await inspector().locator('.ad-inspector__actions').getByRole('button', { name: 'Open chat' }).click();
  await expect(chat()).toBeVisible();

  // A streamed reply with a thought, a tool call and usage.
  await prompt('think weighing the request\ntool Read the plan\nusage 42000 200000\nhello there');
  await expect(transcript()).toContainText('hello there');
  await expect(transcript()).toContainText('echo: hello there');
  await expect(transcript()).toContainText('Read the plan');
  await expect(transcript()).toContainText(/Thinking/);

  // Queue while busy.
  await prompt('sleep 3\nfirst');
  await expect(card('Orchestrator').locator('.ad-node__state')).toHaveText(/working/i);
  await prompt('queued second');
  await expect(chat().getByLabel('prompt queue')).toContainText('queued second');
  await expect(transcript()).toContainText('echo: queued second', { timeout: 15_000 });
  await expect(chat().getByLabel('prompt queue')).toHaveCount(0);

  // A permission request waits for the user.
  await prompt('permission Run the test suite');
  const pending = chat().locator('.ad-chat-pending');
  await expect(pending).toContainText('Run the test suite');
  await pending.getByRole('button').first().click();
  await expect(pending).toHaveCount(0);
  await expect(transcript()).toContainText(/Answered/);
  await shots('chat');
});

const drawer = () => page.getByRole('complementary', { name: 'drawer' });
const closeDrawer = () => drawer().getByRole('button', { name: 'Close' }).first().click();

async function enterGroup() {
  await expect(frame()).toHaveCount(0);
  await expand();
}

async function openGroupMember(name: string) {
  await enterGroup();
  await card(name).locator('.ad-node__head').click();
  await expect(inspector().locator('.ad-inspector__name')).toHaveText(name);
}

test('an agent messages another over a channel; a blocker reaches the attention list', async () => {
  // Start the worker inside the group, then let the orchestrator send on "tasks".
  await closeDrawer();
  await openGroupMember('Worker');
  await inspector().locator('.ad-inspector__actions').getByRole('button', { name: 'Start' }).click();
  await expect(card('Worker').locator('.ad-node__state')).toHaveText(/idle/i);
  await collapse();
  await card('Orchestrator').locator('.ad-node__head').click();
  await inspector().locator('.ad-inspector__actions').getByRole('button', { name: 'Open chat' }).click();
  await prompt('send tasks Please summarise the plan in one line.');
  await expect(chat().getByRole('complementary', { name: 'messages' })).toContainText('Please summarise the plan');
  await closeDrawer();

  // The worker got a nudge in its chat and the message in its side list.
  await openGroupMember('Worker');
  await inspector().locator('.ad-inspector__actions').getByRole('button', { name: 'Open chat' }).click();
  await expect(transcript()).toContainText('[network]');
  await expect(transcript()).toContainText('Please summarise the plan');
  const side = chat().getByRole('complementary', { name: 'messages' });
  await expect(side).toContainText('Please summarise the plan');
  await expect(side).toContainText('Orchestrator');

  // The worker answers and raises a blocker.
  await prompt('send tasks Done: the plan is one line.\nblock Need the deploy credentials from the user');
  await expect(side).toContainText('Done: the plan is one line.');
  await shots('chat-side');
  await closeDrawer();

  // The Messages view lists both messages.
  await collapse();
  await page
    .getByRole('navigation')
    .getByRole('button', { name: /^Messages/ })
    .click();
  await expect(drawer()).toContainText('Please summarise the plan');
  await expect(drawer()).toContainText('Done: the plan is one line.');
  await shots('messages');
  await closeDrawer();

  // The blocker is in the attention list and on the card; resolve it.
  const attentionNav = page.getByRole('navigation').getByRole('button', { name: /^Attention/ });
  await expect(attentionNav).toContainText('1');
  await expect(groupCard().locator('.ad-node__attention')).toBeVisible();
  await attentionNav.click();
  const item = drawer().locator('.ad-attention__item', { hasText: 'deploy credentials' });
  await expect(item).toBeVisible();
  await shots('attention');
  await item.getByRole('button', { name: 'Resolve' }).click();
  await expect(item).toHaveCount(0);
  await expect(drawer()).toContainText('Nothing needs you');
  await closeDrawer();
});

async function inspectorTab(name: string) {
  await inspector().getByRole('tab', { name }).click();
}

test('edit a skill, assign it to an agent; every agent has network-messaging', async () => {
  await page
    .getByRole('navigation')
    .getByRole('button', { name: /^Skills/ })
    .click();
  await drawer()
    .getByRole('option', { name: /skill-authoring/ })
    .click();
  const content = drawer().getByLabel('File content');
  await expect(content).toContainText('skill-authoring');
  await content.press('ControlOrMeta+End');
  await content.pressSequentially('\nEdited in the end-to-end walk-through.\n');
  await drawer().getByLabel('Reason').fill('e2e check');
  await drawer().getByRole('button', { name: 'Save' }).click();
  await expect(drawer().getByText(/2 revisions|revisions/)).toBeVisible();
  await drawer().getByRole('tab', { name: 'History' }).click();
  await expect(drawer()).toContainText('e2e check');
  await shots('skills');
  await closeDrawer();

  // Assign it to the orchestrator.
  await card('Orchestrator').locator('.ad-node__head').click();
  await inspectorTab('Skills');
  await inspector().getByLabel('Skill to add').selectOption('skill-authoring');
  await inspector().getByRole('button', { name: 'Add', exact: true }).click();
  await expect(inspector().locator('.sk-assigned')).toContainText('skill-authoring');
  await shots('inspector');

  // A blank agent (no preset) still gets the messaging skill.
  await openGroupMember('Scratch');
  await inspectorTab('Skills');
  await expect(inspector().locator('.sk-effective')).toContainText('network-messaging');
  await collapse();
});

test('embed an uploaded file into a group; a member points to where it is removed', async () => {
  await enterGroup();
  await inspectorTab('Copied in');
  const transfer = await page.evaluateHandle(() => {
    const dt = new DataTransfer();
    dt.items.add(new File(['release notes\n'], 'notes.txt', { type: 'text/plain' }));
    return dt;
  });
  await inspector().locator('.ad-dropzone').dispatchEvent('drop', { dataTransfer: transfer });
  await inspector().getByRole('button', { name: 'Upload and copy in' }).click();
  const item = inspector().locator('.ad-embed-list__item', { hasText: 'notes.txt' });
  await expect(item).toBeVisible();

  await settle();
  await card('Worker').locator('.ad-node__head').click();
  await expect(inspector().locator('.ad-inspector__name')).toHaveText('Worker');
  const inherited = inspector().locator('.ad-embed-list__item', { hasText: 'notes.txt' });
  await expect(inherited).toContainText('from Group');
  await expect(inherited).toContainText('placed');
  await inherited.getByRole('button', { name: /Remove in Group/ }).click();
  await expect(inspector().locator('.ad-inspector__name')).toHaveText('Group');
  await expect(inspector().getByRole('button', { name: 'Remove notes.txt' })).toBeVisible();
  await collapse();
});

test('open the bridge fold-out on a node', async () => {
  await card('Orchestrator').getByRole('button', { name: 'Bridge' }).click();
  const fold = card('Orchestrator').locator('.ad-node__foldout');
  await expect(fold).toBeVisible();
  await expect(fold).toContainText(/terok/i);
  await card('Orchestrator').getByRole('button', { name: 'Bridge' }).click();
  await expect(fold).toHaveCount(0);
});

test('a second project is blank and independent, and can be deleted', async () => {
  const tabs = page.getByRole('navigation', { name: 'projects' });
  const cards = page.locator('.react-flow__node.react-flow__node-agent, .react-flow__node.react-flow__node-group');
  const before = await cards.count();
  expect(before).toBeGreaterThan(1);
  await page.getByRole('button', { name: 'New project' }).click();
  await page.getByRole('button', { name: 'Create project' }).click();
  await expect(tabs.getByRole('tab')).toHaveText(['Research', 'new_project']);
  await expect(tabs.getByRole('tab', { name: 'new_project' })).toHaveAttribute('aria-selected', 'true');
  // Blank: only its own orchestrator, not started, nothing from the first project.
  await expect(card('Orchestrator')).toBeVisible();
  await expect(cards).toHaveCount(1);
  await expect(card('Orchestrator').locator('.ad-node__state')).toHaveText(/created/i);
  // Started here without touching a setting, independent of the other orchestrator.
  await card('Orchestrator').locator('.ad-node__head').click();
  await inspector().locator('.ad-inspector__actions').getByRole('button', { name: 'Start' }).click();
  await expect(card('Orchestrator').locator('.ad-node__state')).toHaveText(/idle/i);
  await shots('second-project');

  // Back in the first project, everything is as it was.
  await tabs.getByRole('tab', { name: 'Research' }).click();
  await expect(card('Orchestrator')).toBeVisible();
  await expect(cards).toHaveCount(before);

  // Delete the second project from its settings, after a confirmation naming what goes.
  await tabs.getByRole('tab', { name: 'new_project' }).click();
  await expect(cards).toHaveCount(1);
  await page.getByRole('button', { name: 'project settings' }).click();
  await page.locator('summary', { hasText: 'Delete' }).click();
  await page.getByRole('button', { name: 'Delete project' }).click();
  const dialog = page.getByRole('alertdialog');
  await expect(dialog).toContainText('Delete project new_project?');
  await expect(dialog).toContainText('1 agent');
  await dialog.getByRole('button', { name: 'Delete project' }).click();
  await expect(tabs.getByRole('tab')).toHaveText(['Research']);
  await expect(tabs.getByRole('tab', { name: 'Research' })).toHaveAttribute('aria-selected', 'true');
  await expect(card('Orchestrator')).toBeVisible();
  await expect(cards).toHaveCount(before);
});

test('switch between light and dark themes', async () => {
  const toggle = page.getByRole('button', { name: 'toggle theme' });
  const background = () => page.locator('body').evaluate((el) => getComputedStyle(el).backgroundColor);
  const start = (await page.locator('html').getAttribute('data-theme')) ?? 'light';
  const before = await background();
  await toggle.click();
  await expect(page.locator('html')).not.toHaveAttribute('data-theme', start);
  expect(await background()).not.toBe(before);
  // The choice survives a reload.
  await page.reload();
  await expect(page.locator('html')).not.toHaveAttribute('data-theme', start);
  await page.getByRole('button', { name: 'toggle theme' }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', start);
  expect(await background()).toBe(before);
});

test('large screen layout', async () => {
  test.skip(!SHOTS, 'screenshots only');
  await page.setViewportSize({ width: 2560, height: 1440 });
  await page.getByRole('button', { name: 'Fit', exact: true }).click();
  await settle();
  await shots('large-canvas');
  await openGroupMember('Worker');
  await shots('large-group-view');
  await inspector().locator('.ad-inspector__actions').getByRole('button', { name: 'Open chat' }).click();
  await shots('large-chat');
  await closeDrawer();
  await collapse();
  await page.setViewportSize({ width: 1366, height: 768 });
});
