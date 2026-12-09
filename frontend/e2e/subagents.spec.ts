/**
 * Subagents (PLAN.md 11.4) in the built app on the fake runtime. Run on its own port:
 * `E2E_PORT=8781 E2E_HOME=<dir> npx playwright test e2e/subagents.spec.ts` (from frontend/).
 */
import { expect, test } from '@playwright/test';

test('a spawned subagent appears under its parent and can be opened', async ({ page, request }) => {
  const agent = await (
    await request.post('/api/nodes', { data: { kind: 'agent', name: 'Spawner', runtime: 'fake', position: { x: 600, y: 420 } } })
  ).json();
  expect((await request.post(`/api/agents/${agent.id}/start`)).ok()).toBe(true);
  await page.goto('/');
  await request.post(`/api/agents/${agent.id}/prompt`, {
    data: { text: 'spawn bg Helper: Explore\n  sleep 20\n  helped' },
  });
  const card = page.getByTestId('subagent-card').filter({ hasText: 'Helper' });
  await expect(card).toBeVisible();
  await expect(card).toContainText('working');
  await card.click();
  const view = page.getByTestId('subagent-view');
  await expect(view.getByRole('heading', { name: 'Helper' })).toBeVisible();
  await expect(view.getByTestId('subagent-relay-note')).toContainText('There is no direct line to a subagent');
  await view.getByRole('textbox').fill('check the logs too');
  await view.getByRole('button', { name: /Send through Spawner/ }).click();
  await expect(view.getByTestId('relay-state')).toContainText(/passed on to the subagent by the parent/);
  await view.getByRole('button', { name: 'Stop' }).click();
  await expect(view.getByText('failed', { exact: true })).toBeVisible();
  await request.delete(`/api/nodes/${agent.id}`);
});
