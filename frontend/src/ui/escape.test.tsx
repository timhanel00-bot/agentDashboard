import { fireEvent, render } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { Dialog, Drawer } from '.';

it('closes only the layer opened last on Escape', () => {
  const drawer = vi.fn();
  const dialog = vi.fn();
  const view = (open: boolean) => (
    <Drawer title="Below" onClose={() => drawer()}>
      {open && <Dialog title="Above" onClose={() => dialog()}>text</Dialog>}
    </Drawer>
  );
  const { rerender } = render(view(false));
  rerender(view(true));
  fireEvent.keyDown(window, { key: 'Escape' });
  expect([dialog.mock.calls.length, drawer.mock.calls.length]).toEqual([1, 0]);
  rerender(view(false));
  fireEvent.keyDown(window, { key: 'Escape' });
  expect([dialog.mock.calls.length, drawer.mock.calls.length]).toEqual([1, 1]);
});
