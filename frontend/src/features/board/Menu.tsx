/**
 * A small drop-down menu: the click and keyboard way to do what the board's drags do. The list
 * is drawn in a portal at the button, so a card's clipped overflow does not cut it off.
 */
import { MoreHorizontal } from 'lucide-react';
import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import { createPortal } from 'react-dom';

export type MenuEntry = { heading: string } | { id: string; label: string; onSelect: () => void; danger?: boolean };

/** Below the button when there is room, else above it; right edges aligned. */
function place(button: HTMLElement): CSSProperties {
  const rect = button.getBoundingClientRect();
  const right = Math.max(8, window.innerWidth - rect.right);
  const below = window.innerHeight - rect.bottom;
  return below > 240 || below > rect.top
    ? { top: rect.bottom + 4, right, maxHeight: Math.max(120, below - 12) }
    : { bottom: window.innerHeight - rect.top + 4, right, maxHeight: Math.max(120, rect.top - 12) };
}

export function Menu({
  label,
  entries,
  icon,
  className,
  title,
}: {
  label: string;
  entries: MenuEntry[];
  icon?: ReactNode;
  className?: string;
  title?: string;
}) {
  const [open, setOpen] = useState(false);
  const [style, setStyle] = useState<CSSProperties>({});
  const button = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (open && button.current) setStyle(place(button.current));
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const away = (e: PointerEvent) => {
      const target = e.target as Node;
      if (!list.current?.contains(target) && !button.current?.contains(target)) setOpen(false);
    };
    const key = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.stopPropagation(); // the view below stays open
      setOpen(false);
      button.current?.focus();
    };
    const close = () => setOpen(false);
    window.addEventListener('pointerdown', away);
    window.addEventListener('keydown', key, true);
    window.addEventListener('resize', close);
    list.current?.querySelector<HTMLElement>('[role="menuitem"]')?.focus();
    return () => {
      window.removeEventListener('pointerdown', away);
      window.removeEventListener('keydown', key, true);
      window.removeEventListener('resize', close);
    };
  }, [open]);
  return (
    <div className="tb-menu" onClick={(e) => e.stopPropagation()}>
      <button
        ref={button}
        type="button"
        className={className ?? 'tb-menu__button'}
        aria-label={label}
        title={title ?? label}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        {icon ?? <MoreHorizontal size={15} />}
      </button>
      {open &&
        createPortal(
          <div ref={list} className="tb-menu__list" role="menu" aria-label={label} style={style} onClick={(e) => e.stopPropagation()}>
            {entries.map((entry, i) =>
              'heading' in entry ? (
                <div key={`h${i}`} className="tb-menu__heading" role="presentation">
                  {entry.heading}
                </div>
              ) : (
                <button
                  key={entry.id}
                  type="button"
                  role="menuitem"
                  className={`tb-menu__item${entry.danger ? ' tb-menu__item--danger' : ''}`}
                  onClick={() => {
                    setOpen(false);
                    entry.onSelect();
                  }}
                >
                  {entry.label}
                </button>
              ),
            )}
          </div>,
          document.body,
        )}
    </div>
  );
}
