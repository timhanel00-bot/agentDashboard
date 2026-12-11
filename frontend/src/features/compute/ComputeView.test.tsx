import { render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { ComputeView } from './ComputeView';
import { topology } from './fixture';
import { useCompute } from './store';

afterEach(() => vi.unstubAllGlobals());

it('lists the units by machine, environments below their machine', async () => {
  const t = topology();
  vi.stubGlobal(
    'fetch',
    vi.fn(async (req: Request) => {
      const path = new URL(req.url).pathname;
      const body = path === '/api/compute/topology' ? t : path === '/api/bridge/targets' ? t.gateway : t.units;
      return new Response(JSON.stringify(body), { headers: { 'content-type': 'application/json' } });
    }),
  );
  useCompute.setState({ mode: 'list' });
  render(<ComputeView />);
  const rocm = await screen.findByTestId('bridge-hal.rocm');
  expect(rocm.closest('.ad-bridge__env')).toBeTruthy();
  expect(screen.getByTestId('bridge-hal').closest('.ad-bridge__env')).toBeNull();
  const order = [...document.querySelectorAll('[data-testid^="bridge-"]')].map((e) => e.getAttribute('data-testid'));
  expect(order).toEqual(['bridge-hal', 'bridge-hal.cuda', 'bridge-hal.rocm', 'bridge-rosi']);
  expect(screen.getByRole('radio', { name: 'List' }).getAttribute('aria-checked')).toBe('true');
});
