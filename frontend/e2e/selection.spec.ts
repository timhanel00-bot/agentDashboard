/**
 * Box selection on the canvas (PLAN.md 11.12): Shift + drag over empty canvas draws a transparent
 * box and selects the cards it touches; the selection is copied, pasted and deleted.
 */
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';

const SHOTS = process.env.E2E_SHOTS;

async function shots(page: Page, name: string) {
  if (!SHOTS) return;
  const before = await page.locator('html').getAttribute('data-theme');
  for (const theme of ['light', 'dark']) {
    await page.evaluate((t) => (document.documentElement.dataset.theme = t), theme);
    await page.waitForTimeout(150);
    await page.screenshot({ path: `${SHOTS}/selection-${name}-${theme}.png` });
  }
  await page.evaluate((t) => (document.documentElement.dataset.theme = t ?? 'light'), before);
}

test('Shift + drag selects two cards; they are copied, pasted, and the copies deleted', async ({ page, request }) => {
  // A project of its own: Fit then shows these cards only, whatever other specs left behind.
  const project = (await (await request.post('/api/projects', { data: { name: 'selection' } })).json()) as { id: string };
  try {
    await selectCopyPasteDelete(page, request, project.id);
  } finally {
    // The other specs share this dashboard and expect one project.
    await request.delete(`/api/projects/${project.id}`);
  }
});

async function selectCopyPasteDelete(page: Page, request: APIRequestContext, project: string) {
  const add = async (name: string, x: number, y: number) =>
    (await request.post('/api/nodes', { data: { kind: 'agent', name, runtime: 'fake', project, position: { x, y } } })).ok();
  for (const [name, x, y] of [['Alpha', 1200, 0], ['Beta', 1500, 0], ['Gamma', 1200, 300]] as const) {
    expect(await add(name, x, y)).toBe(true);
  }

  await page.goto('/');
  await expect(page.getByText('live')).toBeVisible();
  await page.getByRole('tab', { name: 'selection' }).click();
  const card = (name: string) =>
    page.locator('.react-flow__node').filter({ has: page.locator('.ad-node__name', { hasText: new RegExp(`^${name}$`) }) });
  const selected = page.locator('.react-flow__node.selected .ad-node__name');
  await expect(card('Gamma')).toBeVisible();
  await page.getByRole('button', { name: 'Fit', exact: true }).click();
  await page.waitForTimeout(400);

  // From empty canvas above-left of Alpha to the middle of Beta: Beta counts though only half inside.
  const a = (await card('Alpha').boundingBox())!;
  const b = (await card('Beta').boundingBox())!;
  const from = { x: a.x - 24, y: a.y - 24 };
  const to = { x: b.x + b.width / 2, y: b.y + b.height / 2 };
  await page.keyboard.down('Shift');
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move(to.x, to.y, { steps: 8 });
  const box = page.locator('.react-flow__selection');
  await expect(box).toBeVisible();
  // Transparent: the box does not hide the cards under it.
  expect(await box.evaluate((el) => getComputedStyle(el).backgroundColor)).toMatch(/(\/ 0\.0\d*\)|, 0(\.0\d*)?\))$/);
  await shots(page, 'box');
  await page.mouse.up();
  await page.keyboard.up('Shift');

  await expect(selected).toHaveText(['Alpha', 'Beta']);
  await expect(page.locator('.react-flow__nodesselection-rect')).toBeHidden();
  const bar = page.getByRole('toolbar', { name: 'Selection' });
  await expect(bar).toContainText('2 selected');
  await shots(page, 'selected');

  // Dragging one selected card moves both.
  const before = (await card('Beta').boundingBox())!;
  const head = (await card('Alpha').locator('.ad-node__head').boundingBox())!;
  await page.mouse.move(head.x + 20, head.y + head.height / 2);
  await page.mouse.down();
  await page.mouse.move(head.x + 20, head.y + head.height / 2 + 60, { steps: 6 });
  await page.mouse.up();
  await expect.poll(async () => (await card('Beta').boundingBox())!.y - before.y).toBeGreaterThan(40);
  await expect(selected).toHaveText(['Alpha', 'Beta']);

  // Shift+click takes Beta out and puts it back.
  await card('Beta').locator('.ad-node__head').click({ modifiers: ['Shift'] });
  await expect(selected).toHaveText(['Alpha']);
  await card('Beta').locator('.ad-node__head').click({ modifiers: ['Shift'] });
  await expect(selected).toHaveText(['Alpha', 'Beta']);

  // Copy, then paste at the pointer on empty canvas right of Gamma.
  await page.keyboard.press('ControlOrMeta+c');
  const g = (await card('Gamma').boundingBox())!;
  await page.mouse.move(g.x + g.width + 160, g.y + 20);
  await page.keyboard.press('ControlOrMeta+v');
  await expect(card('Alpha 2')).toBeVisible();
  await expect(card('Beta 2')).toBeVisible();

  // Select the copies with a box, delete them after one confirmation that names them.
  const a2 = (await card('Alpha 2').boundingBox())!;
  const b2 = (await card('Beta 2').boundingBox())!;
  await page.keyboard.down('Shift');
  await page.mouse.move(Math.min(a2.x, b2.x) - 20, Math.min(a2.y, b2.y) - 20);
  await page.mouse.down();
  await page.mouse.move(Math.max(a2.x + a2.width, b2.x + b2.width) + 20, Math.max(a2.y + a2.height, b2.y + b2.height) + 20, { steps: 8 });
  await page.mouse.up();
  await page.keyboard.up('Shift');
  await expect(selected).toHaveText(['Alpha 2', 'Beta 2']);
  await page.keyboard.press('Delete');
  const dialog = page.getByRole('alertdialog');
  await expect(dialog).toContainText('Delete 2 agents?');
  await expect(dialog).toContainText('Agents Alpha 2 and Beta 2.');
  await dialog.getByRole('button', { name: 'Delete' }).click();
  await expect(card('Alpha 2')).toHaveCount(0);
  await expect(card('Beta 2')).toHaveCount(0);
  await expect(card('Alpha')).toBeVisible();
  await expect(bar).toHaveCount(0);

  // Escape clears a selection.
  await card('Alpha').locator('.ad-node__head').click();
  await card('Gamma').locator('.ad-node__head').click({ modifiers: ['Shift'] });
  await expect(bar).toContainText('2 selected');
  await page.keyboard.press('Escape');
  await expect(selected).toHaveCount(0);
}
