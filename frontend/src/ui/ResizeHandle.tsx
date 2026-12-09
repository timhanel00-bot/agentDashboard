/**
 * A vertical drag handle that resizes a neighbouring panel (col-resize). Drags use pointer
 * capture, so they keep working over the canvas or an iframe and never select text. The handle
 * is a focusable separator: arrow keys move it, Home/End jump to the limits, double-click resets.
 */
import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react';
import './resize-handle.css';

export function clampSize(size: number, min: number, max: number): number {
  return Math.round(Math.min(Math.max(size, min), Math.max(min, max)));
}

export interface ResizeHandleProps {
  /** Current size in px of the panel this handle resizes. */
  size: number;
  onChange: (size: number) => void;
  min: number;
  max: number;
  /** +1 when moving the handle right grows the panel, -1 when moving it left does. */
  direction: 1 | -1;
  /** Double-click: back to the default size. */
  onReset?: () => void;
  label: string;
  /** Arrow-key step in px; Shift moves four times as far. */
  step?: number;
  className?: string;
}

export function ResizeHandle({
  size,
  onChange,
  min,
  max,
  direction,
  onReset,
  label,
  step = 16,
  className,
}: ResizeHandleProps) {
  const drag = useRef<{ x: number; size: number } | null>(null);
  const [dragging, setDragging] = useState(false);

  const end = useCallback(() => {
    drag.current = null;
    setDragging(false);
    document.body.classList.remove('ad-resizing');
  }, []);
  useEffect(() => end, [end]);

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    e.currentTarget.setPointerCapture?.(e.pointerId);
    drag.current = { x: e.clientX, size };
    setDragging(true);
    document.body.classList.add('ad-resizing');
  };
  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    const start = drag.current;
    if (!start) return;
    e.preventDefault();
    onChange(clampSize(start.size + direction * (e.clientX - start.x), min, max));
  };
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const by = e.shiftKey ? step * 4 : step;
    let next: number | null = null;
    if (e.key === 'ArrowLeft') next = size - direction * by;
    else if (e.key === 'ArrowRight') next = size + direction * by;
    else if (e.key === 'Home') next = min;
    else if (e.key === 'End') next = max;
    else if (e.key === 'Enter' && onReset) {
      e.preventDefault();
      onReset();
      return;
    }
    if (next === null) return;
    e.preventDefault();
    onChange(clampSize(next, min, max));
  };

  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      aria-valuenow={Math.round(size)}
      aria-valuemin={Math.round(min)}
      aria-valuemax={Math.round(Math.max(min, max))}
      tabIndex={0}
      title={`${label}: drag, or arrow keys; double-click resets`}
      className={['ad-resize-handle', dragging && 'ad-resize-handle--active', className].filter(Boolean).join(' ')}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={end}
      onPointerCancel={end}
      onLostPointerCapture={end}
      onDoubleClick={onReset}
      onKeyDown={onKeyDown}
    />
  );
}

/** A px size remembered in localStorage; `null` means "use the default". */
export function useStoredSize(key: string): [number | null, (size: number) => void, () => void] {
  const [size, setSize] = useState<number | null>(() => {
    const raw = Number(localStorage.getItem(key));
    return Number.isFinite(raw) && raw > 0 ? raw : null;
  });
  const set = useCallback(
    (next: number) => {
      setSize(next);
      localStorage.setItem(key, String(Math.round(next)));
    },
    [key],
  );
  const reset = useCallback(() => {
    setSize(null);
    localStorage.removeItem(key);
  }, [key]);
  return [size, set, reset];
}

/**
 * Callback ref plus the element's current width (0 until measured, or where ResizeObserver is
 * missing, as in jsdom).
 */
export function useElementWidth<T extends HTMLElement>(): [(el: T | null) => void, number] {
  const [el, setEl] = useState<T | null>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    if (!el || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(() => setWidth(el.getBoundingClientRect().width));
    observer.observe(el);
    return () => observer.disconnect();
  }, [el]);
  return [setEl, width];
}
