/** Settings for every project, a project's own values, and a backup that brings a project back. */
import { expect, test } from '@playwright/test';

const shots = process.env.E2E_SHOTS;

test('override a setting, export a project and restore it', async ({ page, request }) => {
  const shot = async (name: string) => {
    if (shots) await page.screenshot({ path: `${shots}/${name}.png` });
  };
  await page.goto('/');
  await page.getByRole('button', { name: 'New project' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Name').fill('saved');
  await dialog.getByText('Settings: as the dashboard').click();
  await dialog.getByLabel('Auto-compact at (tokens)').fill('80000');
  await shot('new-project');
  await dialog.getByRole('button', { name: 'Create project' }).click();
  await expect(page.getByRole('tab', { name: 'saved' })).toHaveAttribute('aria-selected', 'true');

  await page.getByRole('button', { name: 'project settings' }).click();
  await page.locator('summary', { hasText: 'Agents' }).click();
  await expect(page.getByLabel('Auto-compact at (tokens)')).toHaveValue('80000');
  await page.locator('summary', { hasText: 'Backup' }).click();
  await page.getByLabel(/^Workspaces/).check();
  await page.getByRole('button', { name: 'Export', exact: true }).click();
  await expect(page.getByText(/^Saved to .*saved_.*\.zip$/)).toBeVisible();
  await shot('project-backup');

  const name = page.getByLabel('Name', { exact: true });
  await name.fill('changed');
  await name.press('Enter');
  await expect(page.getByRole('tab', { name: 'changed' })).toBeVisible();
  await page.getByRole('button', { name: /, saved \(/ }).click();
  await page.getByRole('button', { name: 'Restore', exact: true }).click();
  await shot('restore-confirm');
  await page.getByRole('alertdialog').getByRole('button', { name: 'Restore' }).click();
  await expect(page.getByRole('tab', { name: 'saved' })).toBeVisible();

  // The other specs share this dashboard and expect one project.
  const projects = (await (await request.get('/api/projects')).json()) as { id: string; name: string }[];
  await request.delete(`/api/projects/${projects.find((p) => p.name === 'saved')!.id}`);
});
