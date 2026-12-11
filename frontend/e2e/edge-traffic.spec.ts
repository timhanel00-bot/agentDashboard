/**
 * Messages per edge (PLAN.md 11.15) in the built app: strength and width of the line, the number on a click,
 * and the reset in the project settings.
 *   E2E_PORT=8765 E2E_HOME=<dir> npx playwright test e2e/edge-traffic.spec.ts (from frontend/)
 */
import { expect, test } from '@playwright/test';
import path from 'node:path';

const shot = (name: string) => (process.env.E2E_SHOTS ? path.join(process.env.E2E_SHOTS, `${name}.png`) : undefined);

test('an edge shows how many messages went over it, until the counter is reset', async ({ page, request }) => {
  const add = async (name: string, x: number, y: number) =>
    (await (await request.post('/api/nodes', { data: { kind: 'agent', name, runtime: 'fake', position: { x, y } } })).json()).id;
  const hub = await add('Hub', 500, 500);
  const peers = [
    { name: 'Quiet', messages: 0, at: [0, 300] },
    { name: 'Some', messages: 4, at: [1000, 300] },
    { name: 'Busy', messages: 12, at: [500, 900] },
  ];
  await request.post(`/api/agents/${hub}/start`);
  for (const { name, messages, at } of peers) {
    const id = await add(name, at[0], at[1]);
    const edge = await request.post('/api/edges', { data: { a: { node: hub }, b: { node: id }, name: `to-${name}` } });
    expect(edge.ok(), await edge.text()).toBe(true);
    await request.post(`/api/agents/${id}/start`);
    if (!messages) continue;
    await request.post(`/api/agents/${hub}/prompt`, {
      data: { text: Array.from({ length: messages }, (_, i) => `send ${name} note ${i + 1}`).join('\n') },
    });
  }
  const project = (await (await request.get('/api/projects')).json())[0].id;
  const counts = async () =>
    Object.values((await (await request.get(`/api/network?project=${project}`)).json()).traffic as Record<string, number>).sort((a, b) => a - b);
  await expect.poll(counts, { timeout: 30_000 }).toEqual([4, 12]);

  await page.goto('/');
  await expect(page.getByTestId('heat-range')).toHaveText('1–12 messages');
  await page.waitForTimeout(800);
  if (shot('edges-light')) await page.screenshot({ path: shot('edges-light') });
  const label = page.locator('.ad-edge-label', { hasText: 'to-Busy' });
  await label.click();
  await expect(label.getByTestId('edge-messages')).toHaveText('12 messages sent over this edge');
  if (shot('edge-selected')) await page.screenshot({ path: shot('edge-selected') });
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: 'toggle theme' }).click();
  await page.waitForTimeout(800);
  if (shot('edges-dark')) await page.screenshot({ path: shot('edges-dark') });

  await page.getByRole('button', { name: 'project settings' }).click();
  await page.locator('summary', { hasText: 'Message counter' }).click();
  await page.getByRole('button', { name: 'Reset message counter' }).scrollIntoViewIfNeeded();
  if (shot('reset')) await page.screenshot({ path: shot('reset') });
  await page.getByRole('button', { name: 'Reset message counter' }).click();
  await page.getByRole('button', { name: 'Reset', exact: true }).click();
  await expect(page.getByTestId('heat-range')).toHaveText('1–10 messages');
  expect(await counts()).toEqual([]);
  expect((await (await request.get('/api/messages')).json()).length).toBeGreaterThanOrEqual(16);
});
