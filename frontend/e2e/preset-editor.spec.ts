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
  await expect.poll(() => drawn('.ad-palette__own .ad-logo')).toBe(true);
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
