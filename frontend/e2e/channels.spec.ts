/**
 * Channel options and files on messages (PLAN.md 11.9) in the built app on the fake runtime, with
 * the real `anet`. Run on its own: `E2E_PORT=8761 E2E_HOME=<dir> npx playwright test
 * e2e/channels.spec.ts` (from frontend/). Everything it creates is deleted again, so the
 * walk-through can follow it in the same run.
 */
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { execFile } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { promisify } from 'node:util';

test.describe.configure({ mode: 'serial' });

const run = promisify(execFile);
const home = process.env.E2E_HOME!;

let page: Page;
const made: string[] = [];

type Node = { id: string; name: string };
type Net = {
  nodes: Node[];
  channels: { id: string; name: string; options: { direction: string; paused: boolean } }[];
  edges: { id: string; channel: string; scope: string | null; a: unknown; b: unknown }[];
};

async function node(request: APIRequestContext, data: Record<string, unknown>): Promise<Node> {
  const response = await request.post('/api/nodes', { data: { runtime: 'fake', ...data } });
  expect(response.ok()).toBe(true);
  const created = (await response.json()) as Node;
  if (!data.parent) made.push(created.id);
  return created;
}

async function edge(request: APIRequestContext, data: Record<string, unknown>) {
  const response = await request.post('/api/edges', { data });
  expect(response.ok()).toBe(true);
  return (await response.json()) as { id: string; channel: string };
}

/** A screenshot into E2E_SHOTS (none when unset). */
async function shot(name: string) {
  if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/${name}.png` });
}

/** Wait until the canvas viewport stops moving (the zoom to an expanded group). */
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

const network = async (): Promise<Net> => (await page.request.get('/api/network')).json();
const card = (name: string) =>
  page.locator('.react-flow__node').filter({ has: page.locator('.ad-node__name', { hasText: new RegExp(`^${name}$`) }) });
const label = (name: string) =>
  page.locator('.ad-edge-label', { has: page.locator('.ad-edge-label__name', { hasText: new RegExp(`^${name}$`) }) });
const options = () => page.locator('.ad-channel-options');

async function centre(locator: ReturnType<Page['locator']>) {
  const box = (await locator.boundingBox())!;
  return { x: box.x + box.width / 2, y: box.y + box.height / 2 };
}
const distance = (a: { x: number; y: number }, b: { x: number; y: number }) => Math.hypot(a.x - b.x, a.y - b.y);

/** Which of two cards the (single) arrowhead points at. */
async function arrowNearer(a: string, b: string) {
  const tip = await centre(page.getByTestId('edge-arrow').first());
  return distance(tip, await centre(card(a))) < distance(tip, await centre(card(b))) ? a : b;
}

test.beforeAll(async ({ browser }) => {
  page = await browser.newPage();
  page.on('pageerror', (e) => console.log('PAGEERROR', e.message));
});

test.afterAll(async () => {
  for (const id of made) await page.request.delete(`/api/nodes/${id}`);
  await page.close();
});

let channelName = '';
let channelId = '';

test('select a channel, make it one-way, flip it, pause it', async () => {
  const alice = await node(page.request, { kind: 'agent', name: 'alice', position: { x: 0, y: 420 } });
  const bob = await node(page.request, { kind: 'agent', name: 'bob', position: { x: 520, y: 420 } });
  const e = await edge(page.request, { a: { node: alice.id }, b: { node: bob.id } });
  channelId = e.channel;
  channelName = (await network()).channels.find((c) => c.id === e.channel)!.name;
  await page.goto('/');
  await page.getByRole('button', { name: 'Fit', exact: true }).click();
  await expect(label(channelName)).toBeVisible();
  await expect(page.getByTestId('edge-arrow')).toHaveCount(0); // two-way: no arrowhead

  await label(channelName).click();
  await expect(options()).toBeVisible();
  await expect(options().getByRole('radio', { name: 'Two-way' })).toHaveAttribute('aria-checked', 'true');
  await options().getByRole('radio', { name: 'One-way' }).click();
  await expect(page.getByTestId('edge-arrow')).toHaveCount(1);
  await expect(options().getByTestId('channel-direction')).toHaveText('alice → bob');
  expect(await arrowNearer('alice', 'bob')).toBe('bob');
  await expect(label(channelName).getByLabel('one-way')).toBeVisible();
  await shot('channel-one-way');

  await options().getByRole('button', { name: 'Flip direction' }).click();
  await expect(options().getByTestId('channel-direction')).toHaveText('bob → alice');
  await expect.poll(() => arrowNearer('alice', 'bob')).toBe('alice');
  const flipped = (await network()).edges.find((x) => x.channel === e.channel)!;
  expect(flipped.a).toEqual({ node: bob.id });

  await options().getByLabel('Paused').click();
  await expect(options().getByLabel('Paused')).toBeChecked();
  await expect(label(channelName)).toHaveAttribute('data-paused', 'true');
  await expect(page.locator('.react-flow__edge-path.ad-edge--closed')).toHaveCount(1);
  expect((await network()).channels.find((c) => c.id === e.channel)!.options.paused).toBe(true);
  // A user message on a paused channel is refused with the reason.
  const refused = await page.request.post('/api/messages', { data: { target: e.channel, body: 'hi' } });
  expect(refused.status()).toBe(400);
  expect(await refused.text()).toContain('paused');

  await options().getByLabel('Paused').click();
  await expect(options().getByLabel('Paused')).not.toBeChecked();
  await options().getByRole('radio', { name: 'Two-way' }).click();
  await expect(page.getByTestId('edge-arrow')).toHaveCount(0);
  await expect(label(channelName)).not.toHaveAttribute('data-paused', 'true');
  await page.keyboard.press('Escape');
  await expect(options()).toHaveCount(0);
});

test('a one-way channel stays readable across an expanded group border', async () => {
  const dave = await node(page.request, { kind: 'agent', name: 'dave', position: { x: 0, y: 760 } });
  const team = await node(page.request, { kind: 'group', name: 'Team', position: { x: 520, y: 760 } });
  const carol = await node(page.request, { kind: 'agent', name: 'carol', parent: team.id });
  await node(page.request, { kind: 'agent', name: 'erin', parent: team.id });
  const outer = await edge(page.request, { a: { node: dave.id }, b: { node: team.id } });
  await edge(page.request, { scope: team.id, a: { port: outer.channel }, b: { node: carol.id } });
  const patched = await page.request.patch(`/api/channels/${outer.channel}`, {
    data: { options: { direction: 'one_way', files: false } },
  });
  expect(patched.ok()).toBe(true);
  const name = (await network()).channels.find((c) => c.id === outer.channel)!.name;
  await page.goto('/');
  await page.getByRole('button', { name: 'Fit', exact: true }).click();
  await expect(page.getByTestId('edge-arrow')).toHaveCount(1);
  await expect(label(name).getByLabel('no files')).toBeVisible();

  // Expand the group: the outer and the inner edge end at the port marker and carry no label,
  // and both still show their direction with an arrowhead.
  await page
    .locator('.react-flow__node-group')
    .filter({ has: page.locator('.ad-node__name', { hasText: /^Team$/ }) })
    .locator('.ad-node__head')
    .click();
  await expect(page.locator('.react-flow__node-frame')).toBeVisible();
  await settle();
  await expect(page.getByTestId('edge-arrow')).toHaveCount(2);
  // Both edges end at the port marker, which names the channel; neither has a label of its own.
  await expect(page.locator('.react-flow__node-port').filter({ hasText: new RegExp(`^${name}`) })).toBeVisible();
  await expect(label(name)).toHaveCount(0);
  const inner = (await network()).edges.find((x) => x.scope === team.id)!;
  // Click the middle of the drawn path (an edge's bounding box centre may lie on a card).
  const middle = await page.evaluate((edgeId) => {
    const path = document.querySelector(`.react-flow__edge[data-id="${edgeId}"] path.react-flow__edge-path`) as SVGPathElement;
    const m = path.getScreenCTM()!;
    const p = path.getPointAtLength(path.getTotalLength() / 2);
    return { x: p.x * m.a + p.y * m.c + m.e, y: p.x * m.b + p.y * m.d + m.f };
  }, inner.id);
  await page.mouse.click(middle.x, middle.y);
  await expect(options()).toBeVisible();
  await expect(options().getByTestId('channel-direction')).toHaveText('outside Team → carol');
  await shot('channel-expanded');
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: 'Collapse Team' }).click();
});

test('files sent with the real anet are listed in the Messages view and the chat, and open', async () => {
  const net = await network();
  const alice = net.nodes.find((n) => n.name === 'alice')!;
  const bob = net.nodes.find((n) => n.name === 'bob')!;
  for (const agent of [alice, bob]) {
    expect((await page.request.post(`/api/agents/${agent.id}/start`)).ok()).toBe(true);
  }
  await expect.poll(async () => (await (await page.request.get(`/api/nodes/${alice.id}`)).json()).state).toBe('idle');
  const agentDir = path.join(home, 'state', 'runtimes', 'fake', alice.id);
  fs.writeFileSync(path.join(agentDir, 'workspace', 'report.txt'), 'all tests pass\n');
  const anet = [path.join(home, 'state', 'shared', 'bin', 'anet')]
    .concat(
      fs.existsSync(path.join(home, 'state', 'projects'))
        ? fs.readdirSync(path.join(home, 'state', 'projects')).map((p) => path.join(home, 'state', 'projects', p, 'shared', 'bin', 'anet'))
        : [],
    )
    .find((p) => fs.existsSync(p))!;
  const env = { ...process.env, AGENT_NET_DIR: path.join(agentDir, 'mailbox') };
  const { stdout } = await run('python3', [anet, 'send', 'bob', 'the report', '--file', 'report.txt'], {
    env,
    cwd: path.join(agentDir, 'workspace'),
  });
  expect(stdout).toContain('with 1 file');
  // On the receiving end of a one-way channel the real anet tells why it cannot send.
  await page.request.patch(`/api/channels/${channelId}`, { data: { options: { direction: 'one_way' } } });
  const bobEnv = { ...process.env, AGENT_NET_DIR: path.join(home, 'state', 'runtimes', 'fake', bob.id, 'mailbox') };
  // The edge was flipped to bob -> alice above: alice is now the receiving end.
  const refused = await run('python3', [anet, 'send', 'bob', 'back'], { env }).catch((e: { code: number; stderr: string }) => e);
  expect('code' in refused && refused.code).toBe(1);
  expect((refused as { stderr: string }).stderr).toContain('one-way');
  const { stdout: peers } = await run('python3', [anet, 'peers'], { env: bobEnv });
  expect(peers).toMatch(/alice\s+send\s+-\s+files/);

  await page.goto('/');
  await page.getByRole('navigation').getByRole('button', { name: /^Messages/ }).click();
  const drawer = page.getByRole('complementary', { name: 'drawer' });
  const link = drawer.getByRole('link', { name: 'report.txt' });
  await expect(link).toBeVisible();
  await shot('message-attachment');
  const href = (await link.getAttribute('href'))!;
  const file = await page.request.get(href);
  expect(await file.text()).toBe('all tests pass\n');
  const [tab] = await Promise.all([page.waitForEvent('popup'), link.click()]);
  await expect(tab.locator('body')).toContainText('all tests pass');
  await tab.close();
  await drawer.getByRole('button', { name: 'Close' }).first().click();

  await card('bob').locator('.ad-node__head').click();
  const inspector = page.getByRole('complementary', { name: 'inspector' });
  await inspector.locator('.ad-inspector__actions').getByRole('button', { name: 'Open chat' }).click();
  const side = page.locator('.ad-chat').last().getByRole('complementary', { name: 'messages' });
  await expect(side.getByRole('link', { name: 'report.txt' })).toBeVisible();
});
