/**
 * User presets (PLAN.md 6.2) in the built app: add one with a logo, make an agent from it, change
 * it, delete it; the agent stays. An SVG opened directly runs no script.
 *   E2E_PORT=8756 E2E_HOME=<dir> npx playwright test e2e/preset-editor.spec.ts (from frontend/)
 */
import { expect, test } from '@playwright/test';
import path from 'node:path';

const shot = (name: string) => (process.env.E2E_SHOTS ? path.join(process.env.E2E_SHOTS, `${name}.png`) : undefined);

const LOGO = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
  <script>document.documentElement.setAttribute('data-ran', 'yes')</script>
  <rect width="24" height="24" rx="5" fill="#0f766e"/><path d="M6 13l4 4 8-10" stroke="#fff" stroke-width="3" fill="none"/>
</svg>`;

test('a preset with a logo is added, used, changed and deleted', async ({ page, request }) => {
  const nodes = async () => (await (await request.get('/api/network')).json()).nodes;
  const drawn = (selector: string) =>
    page.locator(selector).evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0);
  await page.goto('/');

  await page.getByRole('button', { name: 'Add preset…' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Name', { exact: true }).fill('Style checker');
  await dialog.getByLabel('Description', { exact: true }).fill('Checks the code style and reports what to fix.');
  await dialog.getByRole('button', { name: 'Copy description to role instructions' }).click();
  await expect(dialog.getByLabel('Role instructions', { exact: true })).toHaveValue('Checks the code style and reports what to fix.');
  await dialog.getByLabel('Logo', { exact: true }).setInputFiles({ name: 'logo.svg', mimeType: 'image/svg+xml', buffer: Buffer.from(LOGO) });
  await expect(dialog.getByRole('button', { name: 'Remove logo' })).toBeVisible();
  if (shot('preset-dialog')) await page.screenshot({ path: shot('preset-dialog') });
  await dialog.locator('summary', { hasText: 'Repositories' }).click();
  await dialog.getByRole('checkbox', { name: /^repos\.manage/ }).check();
  await dialog.getByRole('checkbox', { name: /^repos\.pr/ }).check();
  await dialog.getByRole('checkbox', { name: /^repo-workflow/ }).check();
  if (shot('preset-dialog-below')) await page.screenshot({ path: shot('preset-dialog-below') });
  await dialog.getByRole('button', { name: 'Add preset', exact: true }).click();
  await expect(dialog).toBeHidden();

  const entry = page.getByRole('button', { name: /^Style checker / });
  await entry.scrollIntoViewIfNeeded();
  await expect.poll(() => drawn('.ad-palette__entry .ad-logo')).toBe(true);
  await entry.click(); // a preset with options asks first
  await expect(dialog.getByRole('checkbox', { name: /^repos\.pr/ })).toBeChecked();
  await dialog.getByRole('button', { name: 'Create' }).click();
  await expect(dialog).toBeHidden();
  const card = '.ad-node--agent .ad-logo';
  await expect.poll(() => drawn(card)).toBe(true);
  if (shot('preset-card')) await page.screenshot({ path: shot('preset-card') });
  const made = (await nodes()).find((n: { name: string }) => n.name === 'Style checker');
  expect(made).toMatchObject({ capabilities: ['repos.manage', 'repos.pr'], skills: ['repo-workflow'] });

  // Opened directly the file shows, and its script does not run.
  const { logo } = await (await request.get('/api/presets/style-checker')).json();
  const direct = await page.context().newPage();
  await direct.goto(logo);
  await expect(direct.locator('rect')).toHaveCount(1);
  expect(await direct.locator('svg').getAttribute('data-ran')).toBeNull();
  await direct.close();

  await page.getByRole('button', { name: 'Edit preset Style checker' }).click();
  await expect(dialog.getByRole('checkbox', { name: /^repo-workflow/ })).toBeChecked();
  await dialog.getByLabel('Name', { exact: true }).fill('Linter');
  await dialog.getByRole('button', { name: 'Remove logo' }).click();
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByRole('button', { name: /^Linter / })).toBeVisible();
  await expect(page.locator('.ad-logo')).toHaveCount(0);

  await page.getByRole('button', { name: 'Edit preset Linter' }).click();
  await dialog.getByRole('button', { name: 'Delete preset' }).click();
  const confirm = page.getByRole('alertdialog');
  if (shot('preset-delete')) await page.screenshot({ path: shot('preset-delete') });
  await confirm.getByRole('button', { name: 'Delete' }).click();
  await expect(page.getByRole('button', { name: /^Linter / })).toHaveCount(0);
  const after = (await nodes()).find((n: { id: string }) => n.id === made.id);
  expect(after).toEqual(made);
});

test('presets are sorted by dragging, and a built-in one is changed and reset', async ({ page, request }) => {
  const order = async () => (await (await request.get('/api/preset-order')).json()).order;
  // By its name alone: descriptions name other presets.
  const entry = (name: string) => page.locator('.ad-palette__item').filter({ has: page.getByText(name, { exact: true }) });
  await page.goto('/');
  const before = await order();
  expect(before.slice(0, 2)).toEqual(['worker', ':blank']);

  // Onto the upper half of the first entry. Shown while the mouse is down, kept after a reload.
  const [from, to] = [await entry('Orchestrator').boundingBox(), await entry('Worker').boundingBox()];
  await page.mouse.move(from!.x + 60, from!.y + 12);
  await page.mouse.down();
  await page.mouse.move(to!.x + 60, to!.y + 20, { steps: 8 });
  await page.mouse.move(to!.x + 60, to!.y + 6, { steps: 4 });
  await expect(page.locator('.ad-palette__entry[data-before]')).toHaveCount(1);
  if (shot('preset-sort')) await page.screenshot({ path: shot('preset-sort') });
  await page.mouse.up();
  const sorted = ['orchestrator', ...before.filter((id: string) => id !== 'orchestrator')];
  await expect.poll(order).toEqual(sorted);
  await page.reload();
  await expect(page.locator('.ad-palette__item').first()).toContainText('Orchestrator');

  // A drop on the canvas still makes an agent and leaves the order alone.
  const agents = async () => (await (await request.get('/api/network')).json()).nodes.length;
  const had = await agents();
  await entry('Reviewer').dragTo(page.locator('.react-flow__pane'), { targetPosition: { x: 500, y: 420 } });
  await expect.poll(agents).toBe(had + 1);
  expect(await order()).toEqual(sorted);

  const dialog = page.getByRole('dialog');
  await page.getByRole('button', { name: 'Edit preset Reviewer' }).click();
  await dialog.getByLabel('Name', { exact: true }).fill('Strict reviewer');
  await dialog.getByRole('button', { name: 'amber' }).click();
  if (shot('preset-built-in')) await page.screenshot({ path: shot('preset-built-in') });
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(entry('Strict reviewer')).toBeVisible();
  expect(await order()).toEqual(sorted);

  await page.getByRole('button', { name: 'Edit preset Strict reviewer' }).click();
  await dialog.getByRole('button', { name: 'Reset to built-in' }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Reset' }).click();
  await expect(entry('Strict reviewer')).toHaveCount(0);
  await expect(entry('Reviewer')).toBeVisible();
});

test('a project preset survives reload and stays out of General and other projects', async ({ page, request }) => {
  await page.emulateMedia({ colorScheme: 'dark' });
  const { name: first } = (await (await request.get('/api/projects')).json())[0];
  const second = await request.post('/api/projects', { data: { name: 'Other canvas' } });
  expect(second.ok()).toBe(true);
  await page.goto('/');
  const palette = page.getByLabel('palette', { exact: true });
  const project = palette.getByRole('tab', { name: 'Project' });
  const general = palette.getByRole('tab', { name: 'General' });
  const entry = palette.getByText('Local analyst', { exact: true });
  await expect(general).toHaveAttribute('aria-selected', 'true');
  await expect(palette.getByText('Worker', { exact: true })).toBeVisible();
  if (shot('general-presets')) await palette.screenshot({ path: shot('general-presets') });
  await project.click();
  await expect(palette.getByText(/No project presets yet/)).toBeVisible();
  await expect(palette.getByText('Blank agent')).toHaveCount(0);
  if (shot('project-empty')) await palette.screenshot({ path: shot('project-empty') });
  await palette.getByRole('button', { name: 'Add preset…' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Name', { exact: true }).fill('Local analyst');
  await dialog.getByRole('button', { name: 'Add preset', exact: true }).click();
  await expect(entry).toBeVisible();
  await general.click();
  await expect(entry).toHaveCount(0);
  await page.reload();
  await project.click();
  await entry.click();
  await expect(page.locator('.ad-node--agent').getByText('Local analyst', { exact: true })).toBeVisible();

  await page.getByRole('tab', { name: 'Other canvas', exact: true }).click();
  await project.click();
  await expect(palette.getByText(/No project presets yet/)).toBeVisible();
  await expect(entry).toHaveCount(0);
  await page.getByRole('tab', { name: first, exact: true }).click();
  await project.click();
  await expect(entry).toBeVisible();
  if (shot('project-presets')) await palette.screenshot({ path: shot('project-presets') });

  await palette.getByRole('button', { name: 'Edit preset Local analyst' }).click();
  await dialog.getByLabel('Name', { exact: true }).fill('Local editor');
  await dialog.getByRole('button', { name: 'Save' }).click();
  await palette.getByRole('button', { name: 'Edit preset Local editor' }).click();
  await dialog.getByRole('button', { name: 'Delete preset' }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Delete' }).click();
  await expect(palette.getByText(/No project presets yet/)).toBeVisible();
  await expect(page.locator('.ad-node--agent').getByText('Local analyst', { exact: true })).toBeVisible();
});
