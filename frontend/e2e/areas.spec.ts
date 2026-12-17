/**
 * The header (PLAN.md 11.18): the area switch (Canvas | Tasks | Compute), the tools that open over
 * the current area, and the dashboard-wide buttons at the right end, at 1366 px with badges.
 */
import { expect, test, type Page } from '@playwright/test';

const SHOTS = process.env.E2E_SHOTS;

async function shots(page: Page, name: string) {
  if (!SHOTS) return;
  const before = await page.locator('html').getAttribute('data-theme');
  for (const theme of ['light', 'dark']) {
    await page.evaluate((t) => (document.documentElement.dataset.theme = t), theme);
    await page.waitForTimeout(250);
    await page.screenshot({ path: `${SHOTS}/header-${name}-${theme}.png` });
  }
  await page.evaluate((t) => (document.documentElement.dataset.theme = t ?? 'light'), before);
}

test('areas switch, tools open over the area and return to it', async ({ page, request }) => {
  // A tracked team whose worker raised a blocker: both the Attention and the Tasks badge show.
  const group = await (await request.post('/api/nodes', { data: { kind: 'group', name: 'Solver team' } })).json();
  const worker = await (
    await request.post('/api/nodes', { data: { kind: 'agent', name: 'Worker', runtime: 'fake', parent: group.id } })
  ).json();
  const task = await (await request.post('/api/board/track', { data: { group: group.id } })).json();
  expect((await request.post(`/api/agents/${worker.id}/start`)).ok()).toBe(true);
  await request.post(`/api/agents/${worker.id}/prompt`, { data: { text: 'block Need the mesh files' } });

  await page.goto('/');
  await expect(page.getByText('live')).toBeVisible();
  const areas = page.getByRole('navigation', { name: 'areas' });
  const tools = page.getByRole('navigation', { name: 'tools' });
  const current = areas.locator('[aria-current="page"]');
  await expect(tools.getByRole('button', { name: /^Attention/ })).toContainText('1');
  await expect(areas.getByRole('button', { name: /^Tasks/ })).toContainText('1');
  await expect(current).toHaveText('Canvas');
  await expect(tools.getByRole('button')).toHaveText(['Attention1', 'Messages', 'Skills', 'Read-only shares', 'Repos', 'Roles']);
  await expect(page.getByRole('button', { name: 'Dashboard settings' })).toBeVisible();

  // Nothing in the header overflows or wraps at 1366 px.
  const fit = await page.locator('.ad-shell__header').evaluate((h) => ({
    overflow: h.scrollWidth - h.clientWidth,
    right: Math.max(...[...h.children].map((c) => c.getBoundingClientRect().right)),
    width: h.clientWidth,
    height: h.getBoundingClientRect().height,
  }));
  expect(fit.overflow).toBeLessThanOrEqual(0);
  expect(fit.right).toBeLessThanOrEqual(fit.width);
  await shots(page, 'canvas');

  // Tasks is an area; Attention opened from it lies over it, and closing it lands on Tasks again.
  await areas.getByRole('button', { name: /^Tasks/ }).click();
  await expect(current).toHaveText(/^Tasks/);
  const todo = page.getByRole('region', { name: 'To do' });
  await expect(todo).toBeVisible();
  await shots(page, 'tasks');
  await tools.getByRole('button', { name: /^Attention/ }).click();
  const attention = page.getByRole('complementary', { name: 'drawer' }).filter({ hasText: 'Need the mesh files' });
  await expect(attention).toBeVisible();
  await expect(current).toHaveText(/^Tasks/);
  await shots(page, 'tool-over-tasks');
  await attention.getByRole('button', { name: 'Close' }).click();
  await expect(attention).toBeHidden();
  await expect(current).toHaveText(/^Tasks/);
  await expect(todo).toBeVisible();

  // Escape closes the tool first, then the area.
  await tools.getByRole('button', { name: 'Messages' }).click();
  await page.keyboard.press('Escape');
  await expect(current).toHaveText(/^Tasks/);
  await expect(todo).toBeVisible();

  // Switching the area closes an open tool; the area's own close button goes back to the canvas.
  await tools.getByRole('button', { name: 'Roles' }).click();
  await areas.getByRole('button', { name: 'Compute' }).click();
  await expect(current).toHaveText('Compute');
  await expect(page.getByRole('complementary', { name: 'drawer' })).toHaveCount(1);
  await shots(page, 'compute');
  await page.getByRole('button', { name: 'Back to canvas' }).click();
  await expect(current).toHaveText('Canvas');
  await expect(page.getByRole('complementary', { name: 'drawer' })).toHaveCount(0);

  // Dashboard settings sits at the right end as a gear.
  await page.getByRole('button', { name: 'Dashboard settings' }).click();
  await expect(page.getByRole('complementary', { name: 'drawer' }).getByRole('heading', { name: 'Dashboard settings' })).toBeVisible();
  await expect(current).toHaveText('Canvas');
  await page.getByRole('button', { name: 'Dashboard settings' }).click();

  // The other specs share this dashboard: leave it as it was.
  await request.delete(`/api/board/tasks/${task.id}?delete_group=true&confirm=true`);
});
