/**
 * A node name that turns into a text field on double-click (canvas cards and frame titles, where
 * a single click selects) or on a single click (`singleClick`, the inspector header): Enter or
 * leaving the field saves, Escape cancels.
 *
 * `onClick`, when given, runs only for a single click (after the double-click delay), so a
 * double-click on a collapsed group's name renames it without also expanding it.
 */
import { useRef, useState, type MouseEvent } from 'react';
import { ErrorText } from '../ui';

const DOUBLE_CLICK_MS = 250;

export function EditableName({
  name,
  onSave,
  className,
  onClick,
  singleClick = false,
}: {
  name: string;
  onSave: (name: string) => Promise<unknown>;
  className?: string;
  onClick?: () => void;
  singleClick?: boolean;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(name);
  const [error, setError] = useState<unknown>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const done = useRef(false);

  const finish = async (save: boolean) => {
    if (done.current) return;
    done.current = true;
    setEditing(false);
    const value = draft.trim();
    if (!save || !value || value === name) return;
    try {
      setError(null);
      await onSave(value);
    } catch (err) {
      setError(err);
    }
  };

  if (editing) {
    return (
      <input
        className={`ad-editable-name__input nodrag nopan ${className ?? ''}`}
        aria-label="Name"
        autoFocus
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onFocus={(e) => e.target.select()}
        onClick={(e) => e.stopPropagation()}
        onDoubleClick={(e) => e.stopPropagation()}
        onMouseDown={(e) => e.stopPropagation()}
        onBlur={() => void finish(true)}
        onKeyDown={(e) => {
          e.stopPropagation();
          if (e.key === 'Enter') void finish(true);
          else if (e.key === 'Escape') void finish(false);
        }}
      />
    );
  }

  const startEditing = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    done.current = false;
    setDraft(name);
    setEditing(true);
  };

  if (singleClick) {
    return (
      <>
        <button type="button" className={`ad-editable-name ${className ?? ''}`} title="Click to rename" onClick={startEditing}>
          {name}
        </button>
        {error != null && <ErrorText error={error} />}
      </>
    );
  }

  const click = onClick
    ? (e: MouseEvent) => {
        e.stopPropagation();
        if (timer.current) clearTimeout(timer.current);
        timer.current = setTimeout(() => {
          timer.current = null;
          onClick();
        }, DOUBLE_CLICK_MS);
      }
    : undefined;

  return (
    <>
      <div
        className={className}
        title={`${name} (double-click to rename)`}
        onClick={click}
        onDoubleClick={(e) => {
          e.stopPropagation();
          startEditing();
        }}
      >
        {name}
      </div>
      {error != null && <ErrorText error={error} />}
    </>
  );
}
