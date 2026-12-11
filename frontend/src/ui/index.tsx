/**
 * UI kit: the primitives every panel uses. Styling lives in ui.css (ad-* classes) on top of the
 * tokens in tokens.css. Prefer these over raw elements so all features look the same.
 */
import {
  Component,
  useEffect,
  useId,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
  type ReactNode,
  type SelectHTMLAttributes,
  type TextareaHTMLAttributes,
} from 'react';

function cx(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(' ');
}

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: 'default' | 'primary' | 'danger' | 'ghost';
  size?: 'md' | 'sm';
  icon?: boolean;
}

export function Button({ variant = 'default', size = 'md', icon, className, type, ...rest }: ButtonProps) {
  return (
    <button
      type={type ?? 'button'}
      className={cx(
        'ad-btn',
        variant !== 'default' && `ad-btn--${variant}`,
        size === 'sm' && 'ad-btn--sm',
        icon && 'ad-btn--icon',
        className,
      )}
      {...rest}
    />
  );
}

export function TextInput({ className, ...rest }: InputHTMLAttributes<HTMLInputElement>) {
  return <input className={cx('ad-input', className)} {...rest} />;
}

export function TextArea({ className, ...rest }: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea className={cx('ad-input', className)} {...rest} />;
}

export interface SelectOption {
  value: string;
  label: string;
}

export function Select({
  options,
  className,
  ...rest
}: SelectHTMLAttributes<HTMLSelectElement> & { options: SelectOption[] }) {
  return (
    <select className={cx('ad-input', className)} {...rest}>
      {options.map((o) => (
        <option key={o.value} value={o.value}>
          {o.label}
        </option>
      ))}
    </select>
  );
}

export function Checkbox({
  label,
  checked,
  onChange,
  disabled,
}: {
  label: ReactNode;
  checked: boolean;
  onChange: (checked: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <label className="ad-checkbox">
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(e) => onChange(e.target.checked)}
      />
      <span>{label}</span>
    </label>
  );
}

/** Label + control + optional hint. The control receives the generated id via render prop. */
export function Field({
  label,
  hint,
  children,
}: {
  label: ReactNode;
  hint?: ReactNode;
  children: ReactNode | ((id: string) => ReactNode);
}) {
  const id = useId();
  return (
    <div className="ad-field">
      <label className="ad-field__label" htmlFor={id}>
        {label}
      </label>
      {typeof children === 'function' ? children(id) : children}
      {hint && <div className="ad-field__hint">{hint}</div>}
    </div>
  );
}

export function Stack({ children, gap }: { children: ReactNode; gap?: number }) {
  return (
    <div className="ad-stack" style={gap !== undefined ? { gap: `var(--space-${gap})` } : undefined}>
      {children}
    </div>
  );
}

export function Row({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cx('ad-row', className)}>{children}</div>;
}

export function Spacer() {
  return <div className="ad-spacer" />;
}

export function Section({
  title,
  actions,
  children,
}: {
  title?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="ad-section">
      {(title || actions) && (
        <div className="ad-row">
          {title && <h3 className="ad-section__title">{title}</h3>}
          <Spacer />
          {actions}
        </div>
      )}
      {children}
    </section>
  );
}

/** One topic of a settings page: a drop-down that shows its title (and state) until opened. */
export function Topic({
  title,
  summary,
  open = false,
  children,
}: {
  title: ReactNode;
  summary?: ReactNode;
  open?: boolean;
  children: ReactNode;
}) {
  return (
    <details className="ad-topic" open={open}>
      <summary className="ad-topic__summary">
        <h3 className="ad-section__title">{title}</h3>
        {summary && <span className="ad-muted ad-topic__state">{summary}</span>}
      </summary>
      <div className="ad-topic__body">{children}</div>
    </details>
  );
}

export function Panel({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cx('ad-panel', className)}>{children}</div>;
}

export interface TabDef {
  id: string;
  title: ReactNode;
  content: ReactNode;
}

/** Controlled or uncontrolled tabs. Renders only the active panel. */
export function Tabs({
  tabs,
  active,
  onChange,
}: {
  tabs: TabDef[];
  active?: string;
  onChange?: (id: string) => void;
}) {
  const [own, setOwn] = useState(tabs[0]?.id);
  const current = tabs.find((t) => t.id === (active ?? own)) ?? tabs[0];
  if (!current) return <EmptyState>Nothing here.</EmptyState>;
  return (
    <div className="ad-tabs">
      <div className="ad-tabs__list" role="tablist">
        {tabs.map((t) => (
          <button
            key={t.id}
            role="tab"
            className="ad-tab"
            aria-selected={t.id === current.id}
            onClick={() => (onChange ? onChange(t.id) : setOwn(t.id))}
          >
            {t.title}
          </button>
        ))}
      </div>
      <div className="ad-tabs__panel" role="tabpanel">
        {current.content}
      </div>
    </div>
  );
}

export function Badge({
  children,
  tone = 'neutral',
  title,
}: {
  children: ReactNode;
  tone?: 'neutral' | 'accent' | 'danger' | 'warning' | 'success';
  title?: string;
}) {
  return (
    <span className={cx('ad-badge', tone !== 'neutral' && `ad-badge--${tone}`)} title={title}>
      {children}
    </span>
  );
}

/** Coloured dot + label for an agent state (colours from --state-* tokens). */
export function StateBadge({ state }: { state: string }) {
  return (
    <span className="ad-badge" data-state={state}>
      <span className="ad-dot" style={{ background: `var(--state-${state}, var(--color-text-faint))` }} />
      {state}
    </span>
  );
}

const openLayers: object[] = [];

/** Escape closes only what was opened last, so a dialog leaves the drawer below it open. */
function useEscape(onClose: () => void) {
  const close = useRef(onClose);
  useEffect(() => {
    close.current = onClose;
  }, [onClose]);
  useEffect(() => {
    openLayers.push(close);
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && openLayers.at(-1) === close) close.current();
    };
    window.addEventListener('keydown', handler);
    return () => {
      openLayers.splice(openLayers.indexOf(close), 1);
      window.removeEventListener('keydown', handler);
    };
  }, []);
}

export function Dialog({
  title,
  onClose,
  children,
  footer,
}: {
  title: ReactNode;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
}) {
  useEscape(onClose);
  return (
    <div className="ad-overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="ad-dialog" role="dialog" aria-modal="true">
        <div className="ad-dialog__header">
          <h2 className="ad-dialog__title">{title}</h2>
          <Spacer />
          <Button variant="ghost" icon aria-label="Close" onClick={onClose}>
            ✕
          </Button>
        </div>
        <div className="ad-dialog__body">{children}</div>
        {footer && <div className="ad-dialog__footer">{footer}</div>}
      </div>
    </div>
  );
}

export function Drawer({
  title,
  onClose,
  children,
  fullscreen,
  actions,
  closeLabel = 'Close',
}: {
  title: ReactNode;
  onClose: () => void;
  children: ReactNode;
  fullscreen?: boolean;
  actions?: ReactNode;
  /** Name and tooltip of the close button. */
  closeLabel?: string;
}) {
  useEscape(onClose);
  return (
    <aside className={cx('ad-drawer', fullscreen && 'ad-drawer--fullscreen')} aria-label="drawer">
      <div className="ad-drawer__header">
        <h2 className="ad-drawer__title">{title}</h2>
        <Spacer />
        {actions}
        <Button variant="ghost" icon aria-label={closeLabel} title={closeLabel} onClick={onClose}>
          ✕
        </Button>
      </div>
      <div className="ad-drawer__body">{children}</div>
    </aside>
  );
}

export function EmptyState({ children }: { children: ReactNode }) {
  return <div className="ad-empty">{children}</div>;
}

export function ErrorText({ error }: { error: unknown }) {
  if (!error) return null;
  return <div className="ad-error">{error instanceof Error ? error.message : String(error)}</div>;
}

/**
 * Keeps a failing panel from blanking the whole app: shows the error in place, with a retry.
 * `resetKey` (for example the open view or selected node) clears the error when it changes.
 */
export class ErrorBoundary extends Component<
  { children: ReactNode; label: string; resetKey?: unknown },
  { error: unknown; key: unknown }
> {
  state = { error: null as unknown, key: undefined as unknown };

  static getDerivedStateFromError(error: unknown) {
    return { error };
  }

  static getDerivedStateFromProps(props: { resetKey?: unknown }, state: { error: unknown; key: unknown }) {
    return props.resetKey === state.key ? null : { error: null, key: props.resetKey };
  }

  componentDidCatch(error: unknown) {
    console.error(`${this.props.label} failed`, error);
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="ad-empty" role="alert">
        <div>The {this.props.label} hit an error.</div>
        <ErrorText error={this.state.error} />
        <Button size="sm" onClick={() => this.setState({ error: null })}>
          Try again
        </Button>
      </div>
    );
  }
}

export function Spinner() {
  return <span className="ad-spinner" aria-label="loading" />;
}

export { ConfirmHost, confirmAction, type ConfirmRequest } from './confirm';
