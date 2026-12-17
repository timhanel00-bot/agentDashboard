/**
 * Sharing a host path (PLAN.md 11.7): share a folder at project level from the Files view and
 * find it on an agent. The folder is created by the test under E2E_HOME/sources.
 */
import { expect, test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';

test('share a path at project level; an agent sees it', async ({ page }) => {
  const source = path.join(process.env.E2E_HOME!, 'sources', 'e2e-data');
  fs.mkdirSync(source, { recursive: true });
  fs.writeFileSync(path.join(source, 'readme.txt'), 'shared by the e2e test\n');

  await page.goto('/');
  await page.getByRole('button', { name: /^Read-only shares/ }).click();
  const drawer = page.getByRole('complementary', { name: 'drawer' });
  await drawer.getByRole('button', { name: 'Share a host path read-only…' }).click();
  await drawer.getByLabel('Path on this computer').fill(`file://${source}`);
  await drawer.getByRole('button', { name: 'Continue' }).click();
  await expect(drawer.getByTestId('share-summary')).toContainText('hard links');
  await drawer.getByRole('button', { name: 'Share', exact: true }).click();

  await page.getByRole('button', { name: /^Read-only shares/ }).click();
  await expect(page.getByTestId('share-e2e-data')).toContainText('hard-linked');
  await page.getByRole('complementary', { name: 'drawer' }).getByRole('button', { name: 'Close' }).click();

  const orchestrator = page
    .locator('.react-flow__node')
    .filter({ has: page.locator('.ad-node__name', { hasText: /^Orchestrator$/ }) });
  await orchestrator.click();
  const inspector = page.getByRole('complementary', { name: 'inspector' });
  await inspector.getByRole('tab', { name: 'Read-only' }).click();
  await expect(inspector.getByTestId('effective-shares')).toContainText('e2e-data');
  await expect(inspector.getByTestId('effective-shares')).toContainText('links/project/e2e-data');
});
