/**
 * Managers, coordinators and skill size (PLAN.md 11.6, 11.3) in the built app. Run on its own
 * port: `E2E_PORT=8753 E2E_HOME=<dir> npx playwright test e2e/roles.spec.ts` (from frontend/).
 */
import { expect, test } from '@playwright/test';

test('the orchestrator is a top-level manager, and the inspector says what that means', async ({ page }) => {
  await page.goto('/');
  const orchestrator = page
    .locator('.react-flow__node')
    .filter({ has: page.locator('.ad-node__name', { hasText: /^Orchestrator$/ }) });
  await orchestrator.click();
  const inspector = page.getByRole('complementary', { name: 'inspector' });
  await inspector.getByRole('tab', { name: 'Settings' }).click();
  await inspector.locator('summary', { hasText: 'Role' }).click();
  await expect(inspector.getByText(/Top-level manager, like the orchestrator/)).toBeVisible();
  await expect(inspector.getByRole('checkbox', { name: /Manager/ })).toBeChecked();
  await expect(inspector.getByText(/Only you can make a top-level manager/)).toBeVisible();
});

test('a manager inside a group gets the network-management role skill', async ({ request }) => {
  const group = await (await request.post('/api/nodes', { data: { kind: 'group', name: 'Team' } })).json();
  const lead = await (
    await request.post('/api/nodes', {
      data: { kind: 'agent', name: 'Lead', parent: group.id, runtime: 'fake', options: { manager: true } },
    })
  ).json();
  await request.post('/api/nodes', { data: { kind: 'agent', name: 'Helper', parent: group.id, runtime: 'fake' } });
  const skills = await (await request.get(`/api/effective-skills/${lead.id}`)).json();
  const management = skills.find((s: { name: string }) => s.name === 'network-management');
  expect(management.sources[0].name).toBe('manager role');
  // Leave the network as it was: the walk-through after this file starts from a fresh one.
  await request.delete(`/api/nodes/${group.id}`);
});

test('the Skills view shows size and marks skills above the soft limit', async ({ page, request }) => {
  // No built-in skill is above the limit (WP-C2 trimmed network-messaging): make one.
  const words = Array.from({ length: 650 }, (_, i) => `word${i}`).join(' ');
  const content = `---\nname: long-notes\ndescription: A deliberately long skill.\n---\n\n${words}\n`;
  expect((await request.post('/api/skills', { data: { name: 'long-notes', content } })).ok()).toBe(true);
  await page.goto('/');
  await page.getByRole('navigation').getByRole('button', { name: /^Skills/ }).click();
  const messaging = page.locator('li').filter({ hasText: 'network-messaging' }).first();
  await expect(messaging).toContainText(/words/);
  await expect(messaging).not.toContainText('over 600 words');
  const item = page.locator('li').filter({ hasText: 'long-notes' }).first();
  await expect(item).toContainText('over 600 words');
  await request.delete('/api/skills/long-notes');
});
