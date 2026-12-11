/**
 * A finished task's team (PLAN.md 11.17): the lead reports done with the real `anet`, the user is
 * asked in the lead's name whether to remove the team, and Remove team deletes it.
 */
import { expect, test, type Page } from '@playwright/test';
import { execFile } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { promisify } from 'node:util';

const run = promisify(execFile);
const home = process.env.E2E_HOME!;
const SHOTS = process.env.E2E_SHOTS;

async function shots(page: Page, name: string) {
  if (!SHOTS) return;
  const before = await page.locator('html').getAttribute('data-theme');
  for (const theme of ['light', 'dark']) {
    await page.evaluate((t) => (document.documentElement.dataset.theme = t), theme);
    await page.waitForTimeout(250);
    await page.screenshot({ path: `${SHOTS}/cleanup-${name}-${theme}.png` });
  }
  await page.evaluate((t) => (document.documentElement.dataset.theme = t ?? 'light'), before);
}

function anetPath(): string {
  const dirs = [path.join(home, 'state', 'shared', 'bin', 'anet')];
  const projects = path.join(home, 'state', 'projects');
  if (fs.existsSync(projects)) for (const p of fs.readdirSync(projects)) dirs.push(path.join(projects, p, 'shared', 'bin', 'anet'));
  return dirs.find((p) => fs.existsSync(p))!;
}

test('the lead reports done; the user removes the team from the attention item', async ({ page, request }) => {
  const group = await (await request.post('/api/nodes', { data: { kind: 'group', name: 'Solver port' } })).json();
  const add = async (name: string) =>
    (await (await request.post('/api/nodes', { data: { kind: 'agent', name, runtime: 'fake', parent: group.id } })).json()).id as string;
  const lead = await add('Lead');
  const worker = await add('Helper');
  const edge = await request.post('/api/edges', { data: { scope: group.id, a: { node: lead }, b: { node: worker }, name: 'solver-talk' } });
  expect(edge.ok(), await edge.text()).toBe(true);
  const task = await (await request.post('/api/board/track', { data: { group: group.id } })).json();
  await request.patch(`/api/board/tasks/${task.id}`, { data: { lead_pin: lead } });
  await request.post(`/api/board/tasks/${task.id}/start`);
  await expect.poll(async () => (await (await request.get(`/api/nodes/${lead}`)).json()).state, { timeout: 20_000 }).toBe('idle');

  // The lead reports the item done with the real anet; the reply says the user was asked.
  const env = { ...process.env, AGENT_NET_DIR: path.join(home, 'state', 'runtimes', 'fake', lead, 'mailbox') };
  const { stdout } = await run('python3', [anetPath(), 'ctl', 'board.progress', JSON.stringify({ task: task.id, state: 'done' })], { env });
  expect(stdout).toContain('Do not delete agents yourself');

  await page.goto('/');
  await expect(page.getByText('live')).toBeVisible();
  const areas = page.getByRole('navigation', { name: 'areas' });
  const tools = page.getByRole('navigation', { name: 'tools' });

  // On the board: the card says a question is open, and the sheet holds it.
  await areas.getByRole('button', { name: /^Tasks/ }).click();
  const card = page.getByRole('article', { name: 'Task Solver port' });
  await expect(card.getByRole('button', { name: /Remove team\?/ })).toBeVisible();
  await card.getByRole('button', { name: /Remove team\?/ }).click();
  const sheet = page.getByRole('complementary', { name: 'task details' });
  await expect(sheet.locator('.ad-attention__item[data-kind="cleanup"]')).toContainText('Remove its team?');
  await shots(page, 'sheet');

  // In Attention, opened over the board: the item in the lead's name with its two buttons.
  await tools.getByRole('button', { name: /^Attention/ }).click();
  const item = page.locator('.ad-attention__item[data-kind="cleanup"]').last();
  await expect(item).toContainText('Lead');
  await expect(item).toContainText('the group Solver port with the 2 agents inside it, with their channels');
  await expect(item.getByRole('button', { name: 'Keep' })).toBeVisible();
  await shots(page, 'attention');
  await item.getByRole('button', { name: 'Remove team' }).click();
  await expect(page.locator('.ad-attention__item[data-kind="cleanup"]')).toHaveCount(0);

  const nodes = ((await (await request.get('/api/network')).json()).nodes as { id: string }[]).map((n) => n.id);
  expect(nodes).not.toContain(group.id);
  expect(nodes).not.toContain(lead);
  expect(nodes).not.toContain(worker);
  const done = ((await (await request.get('/api/board')).json()).tasks as { id: string; state: string }[]).find((t) => t.id === task.id)!;
  expect(done.state).toBe('done');

  // The other specs share this dashboard: leave it as it was.
  await request.delete(`/api/board/tasks/${task.id}`);
});
