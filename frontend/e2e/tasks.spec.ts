/**
 * The Tasks board, the automatic mode: a to-do assigned to the project gets a group on the
 * canvas, a worker added through the create dialog starts it, and the item runs.
 */
import { expect, test, type Page } from '@playwright/test';

const SHOTS = process.env.E2E_SHOTS;

/** Both themes, set on the page itself: an open dialog covers the header's toggle. */
async function shots(page: Page, name: string) {
  if (!SHOTS) return;
  const before = await page.locator('html').getAttribute('data-theme');
  for (const theme of ['light', 'dark']) {
    await page.evaluate((t) => (document.documentElement.dataset.theme = t), theme);
    await page.waitForTimeout(250);
    await page.screenshot({ path: `${SHOTS}/tasks-${name}-${theme}.png` });
  }
  await page.evaluate((t) => (document.documentElement.dataset.theme = t ?? 'light'), before);
}

test('a to-do becomes a running task with its group on the canvas', async ({ page, request }) => {
  page.on('pageerror', (e) => console.log('PAGEERROR', e.message));
  await page.goto('/');
  await expect(page.getByText('live')).toBeVisible();
  const project = (await (await request.get('/api/projects')).json())[0] as { id: string; name: string };

  await page.getByRole('button', { name: 'Tasks', exact: true }).click();
  const todo = page.getByRole('region', { name: 'To do' });
  await todo.getByLabel('New to-do').fill('Speed up the solver');
  await todo.getByLabel('More fields').click();
  await todo.getByLabel('Description').fill('Halve the runtime of the GPU solver on the large mesh.');
  await todo.getByRole('radio', { name: /Difficulty 3/ }).click();
  await todo.getByRole('button', { name: 'Add to-do' }).click();
  await expect(todo.getByRole('button', { name: 'Speed up the solver', exact: true })).toBeVisible();
  await shots(page, 'todo');

  // The preset list fills the side column down to the bottom at any window height.
  for (const size of [{ width: 1366, height: 768 }, { width: 2560, height: 1440 }]) {
    await page.setViewportSize(size);
    const side = await page.locator('.tb-side').boundingBox();
    const list = await page.locator('.tb-side__presets').boundingBox();
    expect(side!.y + side!.height - (list!.y + list!.height)).toBeLessThan(40);
    await shots(page, `side-${size.width}`);
  }
  await page.setViewportSize({ width: 1366, height: 768 });

  // Assign through the menu (the click way of dragging it onto the lane).
  await todo.getByRole('button', { name: 'Actions for Speed up the solver' }).click();
  await page.getByRole('menuitem', { name: `Assign to ${project.name}` }).click();
  const lane = page.getByRole('region', { name: `Project ${project.name}` });
  const card = lane.getByRole('article', { name: 'Task Speed up the solver' });
  await expect(card.getByText('Staffing', { exact: true })).toBeVisible();
  await expect(card.getByText(/No agents yet/)).toBeVisible();
  await shots(page, 'staffing');

  // Add a worker: the create dialog asks first, filled from the preset.
  await card.getByRole('button', { name: 'Actions for Speed up the solver' }).click();
  await page.getByRole('menuitem', { name: 'Add Worker' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByLabel('Name')).toHaveValue('Worker');
  await shots(page, 'dialog');
  await dialog.getByRole('button', { name: 'Create' }).click();
  await expect(dialog).toBeHidden();
  await expect(card.getByText('Running', { exact: true })).toBeVisible();
  await expect(card.getByText(/lead is not running/)).toHaveCount(0);
  await expect(card.locator('.tb-dot')).toHaveCount(1);
  await expect(card.locator('.tb-dot').first()).toHaveAttribute('title', /Worker: (starting|idle|working)/);

  await card.getByRole('button', { name: 'Speed up the solver', exact: true }).click();
  const sheet = page.getByRole('complementary', { name: 'task details' });
  await expect(sheet.getByLabel('Title')).toHaveValue('Speed up the solver');
  await expect(sheet.getByText('Worker', { exact: true })).toBeVisible();
  await shots(page, 'board');

  // The task is a group on the canvas, with a fold-out that leads back.
  await lane.getByRole('button', { name: 'Canvas' }).click();
  const group = page
    .locator('.react-flow__node')
    .filter({ has: page.locator('.ad-node__name', { hasText: /^Speed up the solver$/ }) });
  await expect(group).toBeVisible();
  await group.getByRole('button', { name: 'Task' }).click();
  await expect(group.getByRole('button', { name: 'Open in Tasks' })).toBeVisible();
  await shots(page, 'canvas');

  // The other specs share this dashboard: leave it as it was.
  const tasks = (await (await request.get('/api/board')).json()).tasks as { id: string }[];
  for (const t of tasks) await request.delete(`/api/board/tasks/${t.id}?delete_group=true&confirm=true`);
});
