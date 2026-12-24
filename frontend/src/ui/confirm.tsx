/**
 * Promise-based confirmation in the app's own dialog:
 *
 *   if (!(await confirmAction({ title: 'Delete agent?', body: '...', confirmLabel: 'Delete', danger: true }))) return;
 *
 * The canvas mounts <ConfirmHost/>; without a mounted host it falls back to window.confirm.
 * The confirm button has focus, so Enter confirms and Escape cancels.
 */
import { useEffect, useRef, useSyncExternalStore, type ReactNode } from 'react';

export interface ConfirmRequest {
  title: ReactNode;
  body?: ReactNode;
  confirmLabel?: string;
  /** What the other button does ('Cancel'); empty: there is only the one button. */
  cancelLabel?: string;
  danger?: boolean;
}

interface Pending extends ConfirmRequest {
  resolve: (ok: boolean) => void;
}

let pending: Pending | null = null;
let hosts = 0;
const subscribers = new Set<() => void>();
const notify = () => subscribers.forEach((fn) => fn());

export function confirmAction(request: ConfirmRequest): Promise<boolean> {
  if (hosts === 0) {
    const text = [request.title, request.body].filter((x) => typeof x === 'string').join('\n\n');
    return Promise.resolve(window.confirm(text || 'Are you sure?'));
  }
  pending?.resolve(false);
  return new Promise((resolve) => {
    pending = { ...request, resolve };
    notify();
  });
}

function settle(ok: boolean) {
  const current = pending;
  pending = null;
  notify();
  current?.resolve(ok);
}

export function ConfirmHost() {
  const request = useSyncExternalStore(
    (fn) => {
      subscribers.add(fn);
      return () => subscribers.delete(fn);
    },
    () => pending,
  );
  const confirmRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    hosts += 1;
    return () => {
      hosts -= 1;
    };
  }, []);
  useEffect(() => {
    if (!request) return;
    confirmRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        settle(false);
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [request]);
  if (!request) return null;
  return (
    <div className="ad-overlay" onMouseDown={(e) => e.target === e.currentTarget && settle(false)}>
      <div className="ad-dialog ad-dialog--confirm" role="alertdialog" aria-modal="true" aria-label="Confirm">
        <div className="ad-dialog__header">
          <h2 className="ad-dialog__title">{request.title}</h2>
        </div>
        {request.body && <div className="ad-dialog__body">{request.body}</div>}
        <div className="ad-dialog__footer">
          {request.cancelLabel !== '' && (
            <button type="button" className="ad-btn" onClick={() => settle(false)}>
              {request.cancelLabel ?? 'Cancel'}
            </button>
          )}
          <button
            ref={confirmRef}
            type="button"
            className={request.danger ? 'ad-btn ad-btn--danger-solid' : 'ad-btn ad-btn--primary'}
            onClick={() => settle(true)}
          >
            {request.confirmLabel ?? 'Confirm'}
          </button>
        </div>
      </div>
    </div>
  );
}
