import { fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { describe, expect, it } from 'vitest';
import { ResizeHandle } from './ResizeHandle';

function Harness({ onReset }: { onReset?: () => void }) {
  const [size, setSize] = useState(400);
  return (
    <ResizeHandle label="Resize" size={size} min={320} max={600} direction={-1} onChange={setSize} onReset={onReset} />
  );
}

describe('ResizeHandle', () => {
  it('drags and keys change the size within its limits', () => {
    render(<Harness />);
    const handle = screen.getByRole('separator', { name: 'Resize' });
    fireEvent.pointerDown(handle, { button: 0, clientX: 500, pointerId: 1 });
    fireEvent.pointerMove(handle, { clientX: 450, pointerId: 1 });
    expect(handle.getAttribute('aria-valuenow')).toBe('450');
    fireEvent.pointerMove(handle, { clientX: 100, pointerId: 1 });
    expect(handle.getAttribute('aria-valuenow')).toBe('600');
    fireEvent.pointerMove(handle, { clientX: 900, pointerId: 1 });
    expect(handle.getAttribute('aria-valuenow')).toBe('320');
    fireEvent.pointerUp(handle, { pointerId: 1 });
    fireEvent.pointerMove(handle, { clientX: 500, pointerId: 1 });
    expect(handle.getAttribute('aria-valuenow')).toBe('320');
    fireEvent.keyDown(handle, { key: 'ArrowLeft' });
    expect(handle.getAttribute('aria-valuenow')).toBe('336');
    fireEvent.keyDown(handle, { key: 'ArrowRight' });
    fireEvent.keyDown(handle, { key: 'ArrowRight' });
    expect(handle.getAttribute('aria-valuenow')).toBe('320');
  });

  it('double-click resets', () => {
    let reset = 0;
    render(<Harness onReset={() => reset++} />);
    fireEvent.doubleClick(screen.getByRole('separator'));
    expect(reset).toBe(1);
  });
});
