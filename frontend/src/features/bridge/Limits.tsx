/**
 * CPUs and memory a container may use: two ladders whose last step is "no limit", and the exact
 * value beside them. Used when adding a machine or an environment and when changing one.
 */
import { RotateCcw } from 'lucide-react';
import { useState, type ReactNode } from 'react';
import { CPU_STEPS, cpuWords, filled, MEMORY_STEPS, memoryMib, memoryText, typedMemory, type LimitValues } from './limits';

const GIB = 1024;

export function Limits({
  value,
  inherited,
  onChange,
  disabled,
}: {
  value: LimitValues;
  /** The machine's values, which an environment without its own gets; null: not an environment. */
  inherited: LimitValues | null;
  onChange: (value: LimitValues) => void;
  disabled?: boolean;
}) {
  const unset = (what: 'cpus' | 'memory') => {
    if (inherited && inherited[what] !== null) return 'as the machine';
    return "computeMCP's default";
  };
  return (
    <div className="ad-limits">
      <Ladder
        label="CPU cores"
        steps={CPU_STEPS.map((n) => ({ key: String(n), number: n, text: String(n) }))}
        value={value.cpus === null ? null : String(value.cpus)}
        number={value.cpus}
        under={inherited?.cpus ?? 1}
        words={cpuWords(value.cpus ?? inherited?.cpus ?? null)}
        unset={unset('cpus')}
        parse={(t) => (/^\d{1,6}$/.test(t.trim()) ? String(Number(t)) : null)}
        hint="a whole number, 0 for no limit"
        disabled={disabled}
        onChange={(v) => onChange({ ...value, cpus: v === null ? null : Number(v) })}
      />
      <Ladder
        label="Memory"
        unit="in GB"
        steps={MEMORY_STEPS.map((m) => ({ key: m, number: (memoryMib(m) ?? 0) / GIB, text: m.replace('G', '') }))}
        value={value.memory}
        number={value.memory === null ? null : (memoryMib(value.memory) ?? 0) / GIB}
        under={inherited?.memory != null ? (memoryMib(inherited.memory) ?? 0) / GIB : 20}
        words={memoryText(value.memory ?? inherited?.memory ?? null)}
        unset={unset('memory')}
        parse={typedMemory}
        hint="such as 96G, at least 256M, 0 for no limit"
        disabled={disabled}
        onChange={(memory) => onChange({ ...value, memory })}
      />
      <div className="ad-limits__note">On a machine you share, a limit keeps the container from taking what others need.</div>
    </div>
  );
}

interface Step {
  key: string;
  number: number;
  text: string;
}

function Ladder({
  label,
  unit,
  steps,
  value,
  number,
  under,
  words,
  unset,
  parse,
  hint,
  disabled,
  onChange,
}: {
  label: string;
  /** Of the numbers on the steps. */
  unit?: string;
  steps: Step[];
  value: string | null;
  number: number | null;
  /** What counts while nothing is set, shown faintly. */
  under: number;
  words: string;
  unset: string;
  parse: (text: string) => string | null;
  hint: string;
  disabled?: boolean;
  onChange: (value: string | null) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const numbers = steps.map((s) => s.number);
  const on = filled(number ?? under, numbers);
  const bad = draft !== null && draft.trim() !== '' && parse(draft) === null;
  const finish = () => {
    const next = draft === null ? null : parse(draft);
    if (next !== null) onChange(next);
    setDraft(null);
  };
  return (
    <div className={`ad-ladder${value === null ? ' ad-ladder--unset' : ''}`}>
      <div className="ad-ladder__head">
        <span className="ad-ladder__label">
          {label} {unit && <span className="ad-ladder__unset">{unit}</span>}
        </span>
        {value === null ? (
          <span className="ad-ladder__unset">{unset}</span>
        ) : (
          <button
            type="button"
            className="ad-ladder__reset"
            disabled={disabled}
            title={`Back to: ${unset}`}
            aria-label={`${label}: ${unset}`}
            onClick={() => onChange(null)}
          >
            <RotateCcw size={11} />
          </button>
        )}
        <input
          className={`ad-ladder__exact${bad ? ' ad-ladder__exact--bad' : ''}`}
          aria-label={`${label}, exact value`}
          aria-invalid={bad || undefined}
          title={`Type an exact value: ${hint}`}
          value={draft ?? words}
          disabled={disabled}
          onFocus={(e) => {
            setDraft(value === null || value === '0' ? '' : value);
            const input = e.target;
            requestAnimationFrame(() => input.select());
          }}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={finish}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              e.stopPropagation();
              e.currentTarget.blur();
            }
          }}
        />
      </div>
      <div className="ad-ladder__steps" role="radiogroup" aria-label={label}>
        {steps.map((step, i) => (
          <button
            key={step.key}
            type="button"
            role="radio"
            aria-checked={value === step.key}
            aria-label={step.number === 0 ? `${label}: no limit` : `${label}: ${step.key}`}
            className={`ad-ladder__step${i < on ? ' ad-ladder__step--on' : ''}${value === step.key ? ' ad-ladder__step--at' : ''}${
              step.number === 0 ? ' ad-ladder__step--all' : ''
            }`}
            disabled={disabled}
            onClick={() => onChange(step.key)}
          >
            {step.number === 0 ? 'no limit' : step.text}
          </button>
        ))}
      </div>
      {bad && <div className="ad-ladder__hint">{hint}</div>}
    </div>
  );
}

/** Why CPUs and memory cannot be set here, with what helps. */
export function LimitsLocked({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <div className="ad-limits__locked">
      <div>{children}</div>
      {action}
    </div>
  );
}
