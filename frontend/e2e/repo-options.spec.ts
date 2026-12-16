/**
 * Repo options (PLAN.md 6.1, 11.16) in the built app: chosen at creation, and asked for once when
 * an agent needs one that is off. The agent's side is its real `anet`.
 *   E2E_PORT=8754 E2E_HOME=<dir> npx playwright test e2e/repo-options.spec.ts (from frontend/)
 */
import { expect, test } from '@playwright/test';
import { execFile, execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const home = process.env.E2E_HOME!;
const shot = (name: string) => (process.env.E2E_SHOTS ? path.join(process.env.E2E_SHOTS, `${name}.png`) : undefined);

function find(dir: string, test: (p: string) => boolean): string | undefined {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (test(p)) return p;
    const below = e.isDirectory() ? find(p, test) : undefined;
    if (below) return below;
  }
  return undefined;
}

test('options are picked at creation and switched on from the attention item', async ({ page, request }) => {
  const bare = path.join(home, 'lib.git');
  const work = path.join(home, 'lib-work');
  const git = (cwd: string, ...args: string[]) =>
    execFileSync('git', ['-c', 'user.name=t', '-c', 'user.email=t@example.invalid', ...args], { cwd });
  git(home, 'init', '-q', '--bare', '-b', 'main', bare);
  git(home, 'init', '-q', '-b', 'main', work);
  git(work, 'commit', '-q', '--allow-empty', '-m', 'first');
  git(work, 'push', '-q', bare, 'main');

  await page.goto('/');
  const project = (await (await request.get('/api/projects')).json())[0].id;
  expect((await request.post('/api/repos', { data: { project_id: project, url: bare } })).ok()).toBe(true);

  await page.getByRole('button', { name: /^RepoController / }).click();
  const dialog = page.getByRole('dialog');
  const repos = dialog.locator('summary', { hasText: 'Repositories' });
  await expect(repos).toContainText('1 of 12 on');
  await dialog.getByRole('checkbox', { name: /repos\.comment/ }).check();
  await expect(repos).toContainText('2 of 12 on');
  await repos.scrollIntoViewIfNeeded();
  if (shot('create')) await page.screenshot({ path: shot('create') });
  await dialog.getByRole('button', { name: 'Create' }).click();
  await expect(dialog).toBeHidden();

  const nodes = async () => (await (await request.get('/api/network')).json()).nodes;
  const agent = (await nodes()).find((n: { name: string }) => n.name === 'RepoController');
  expect(agent.capabilities).toEqual(['repos.comment', 'repos.manage']);
  expect(agent.skills).toContain('repo-control');
  expect((await request.post(`/api/agents/${agent.id}/start`)).ok()).toBe(true);

  const box = find(home, (p) => p.endsWith(`${agent.id}/mailbox`))!;
  const anet = find(home, (p) => p.endsWith('bin/anet'))!;
  const output = await new Promise<string>((done) =>
    execFile('python3', [anet, 'repo', 'publish', 'lib', 'main'], { env: { ...process.env, AGENT_NET_DIR: box } }, (_e, out, err) =>
      done(out + err),
    ),
  );
  expect(output).toContain('repos.publish is switched off for you');

  await page.getByRole('navigation').getByRole('button', { name: /^Attention/ }).click();
  const item = page.locator('.ad-attention__item', { hasText: 'repos.publish' });
  await expect(item).toBeVisible();
  if (shot('option')) await page.screenshot({ path: shot('option') });
  await item.getByRole('button', { name: 'Switch on repos.publish' }).click();
  await expect(item).toBeHidden();
  const after = (await nodes()).find((n: { id: string }) => n.id === agent.id);
  expect(after.capabilities).toEqual(['repos.comment', 'repos.manage', 'repos.publish']);
});
