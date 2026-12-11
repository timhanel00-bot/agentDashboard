/** Small controls of the Slurm settings: a number stepper, choice cards, a range with words. */
import { Minus, Plus, RotateCcw } from 'lucide-react';
import { useId, type ReactNode } from 'react';

/** − value +; null shows `unset` and the first step starts at `start`. */
export function Stepper({
  label,
  value,
  onChange,
  min = 1,
  max = 100_000,
  start = min,
  unset = 'not set',
  disabled,
  invalid,
}: {
  label: string;
  value: number | null | undefined;
  onChange: (value: number | null) => void;
  min?: number;
  max?: number;
  start?: number;
  unset?: string;
  disabled?: boolean;
  invalid?: boolean;
}) {
  const set = (n: number) => onChange(Math.min(max, Math.max(min, n)));
  return (
    <span className={`cx-stepper${invalid ? ' cx-stepper--invalid' : ''}`} role="group" aria-label={label}>
      <button
        type="button"
        aria-label={`${label}: less`}
        disabled={disabled || (value != null && value <= min)}
        onClick={() => (value == null ? set(start) : set(value - 1))}
      >
        <Minus size={12} />
      </button>
      <input
        aria-label={label}
        inputMode="numeric"
        value={value ?? ''}
        placeholder={unset}
        disabled={disabled}
        onChange={(e) => {
          const digits = e.target.value.replace(/\D/g, '');
          if (!digits) onChange(null);
          else set(Number(digits));
        }}
      />
      <button
        type="button"
        aria-label={`${label}: more`}
        disabled={disabled || (value != null && value >= max)}
        onClick={() => (value == null ? set(start) : set(value + 1))}
      >
        <Plus size={12} />
      </button>
      {value != null && (
        <button
          type="button"
          className="cx-stepper__reset"
          aria-label={`${label}: ${unset}`}
          title={unset}
          disabled={disabled}
          onClick={() => onChange(null)}
        >
          <RotateCcw size={11} />
        </button>
      )}
    </span>
  );
}

/** One choice out of a few, as cards with their meaning. */
export function Choices<T extends string>({
  label,
  items,
  value,
  onChange,
  disabled,
}: {
  label: string;
  items: { value: T; label: string; text?: string; icon?: ReactNode }[];
  value: T | null;
  onChange: (value: T) => void;
  disabled?: boolean;
}) {
  return (
    <div className="cx-choices" role="radiogroup" aria-label={label}>
      {items.map((item) => (
        <button
          key={item.value}
          type="button"
          role="radio"
          aria-checked={value === item.value}
          className={`cx-choice${value === item.value ? ' cx-choice--on' : ''}`}
          disabled={disabled}
          onClick={() => onChange(item.value)}
        >
          <span className="cx-choice__label">
            {item.icon}
            {item.label}
          </span>
          {item.text && <span className="cx-choice__text">{item.text}</span>}
        </button>
      ))}
    </div>
  );
}

/** A slider with the value in words and a way back to the default. */
export function Range({
  label,
  value,
  min,
  max,
  step = 1,
  fallback,
  words,
  onChange,
  disabled,
}: {
  label: string;
  value: number | null;
  min: number;
  max: number;
  step?: number;
  /** Shown while nothing is chosen. */
  fallback: number | null;
  words: (n: number) => string;
  onChange: (value: number | null) => void;
  disabled?: boolean;
}) {
  const id = useId();
  const shown = value ?? fallback;
  return (
    <div className={`cx-range${value === null ? ' cx-range--default' : ''}`}>
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        type="range"
        min={min}
        max={max}
        step={step}
        value={shown ?? min}
        // How much of the track is filled.
        style={{ ['--cx-at' as string]: `${max > min ? (((shown ?? min) - min) / (max - min)) * 100 : 0}%` }}
        disabled={disabled}
        onChange={(e) => onChange(Number(e.target.value))}
      />
      <span className="cx-range__value">
        {shown === null ? 'default' : words(shown)}
        {value === null && shown !== null && <em> default</em>}
      </span>
      {value !== null && (
        <button
          type="button"
          className="cx-icon-btn cx-icon-btn--small"
          aria-label={`${label}: default`}
          title="Back to the default"
          onClick={() => onChange(null)}
        >
          <RotateCcw size={11} />
        </button>
      )}
    </div>
  );
}

/** A labelled group of controls with one line that says what they are for. */
export function Group({ title, text, children }: { title: string; text?: ReactNode; children: ReactNode }) {
  return (
    <fieldset className="cx-group">
      <legend>{title}</legend>
      {text && <p className="cx-group__text">{text}</p>}
      {children}
    </fieldset>
  );
}
