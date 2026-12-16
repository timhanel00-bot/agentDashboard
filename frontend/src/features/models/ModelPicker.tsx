/**
 * Provider, Model and Thinking level drop-downs (PLAN.md 11.11), used by the create dialog, the
 * inspector, the preset dialog and the dashboard and project settings. Model offers "CLI
 * default", the vendor's models and "Other…" (free text). Thinking offers one scale for every
 * vendor; the hint names the stage the chosen model gets for it. Each part can show an
 * "Inherited" choice: what a group, the project or the dashboard gives.
 * Changing the vendor resets the model to the CLI default; the thinking level stays.
 */
import { useState } from 'react';
import { Field, Select, TextInput } from '../../ui';
import { CLAUDE_API, effortsFor, useModelCatalogue, vendorIds, vendorOf, type ModelCatalogue } from './catalogue';
import { isLevel, LEVEL_LABELS, LEVELS, nativeFor, type Thinking } from './thinking';

export interface ModelChoice {
  agent_cli: string;
  model: string | null;
  thinking: Thinking | null;
  /** An agent's own stage outside the scale (Codex `ultra`); the effort it runs with. */
  effort?: string | null;
}

/** An "Inherited" choice: shown first; `inherited` selects it. */
export interface InheritChoice {
  inherited: boolean;
  /** What it gives, e.g. "Codex · gpt-6.2-astra (project)". */
  label: string;
  onInherit: () => void;
}

const OTHER = '__other__';
const INHERIT = '__inherit__';
const STAGE = 'stage:';

export function ModelPicker({
  value,
  onChange,
  catalogue: given,
  hint,
  providerAllowed,
  modelInherit,
  thinkingInherit,
  cliDefault = true,
  ownStages = false,
}: {
  value: ModelChoice;
  onChange: (change: Partial<ModelChoice>) => void;
  /** For tests; by default the catalogue is loaded from the backend. */
  catalogue?: ModelCatalogue | null;
  /** Shown under the Thinking level field, e.g. "applies at the next start". */
  hint?: string;
  providerAllowed?: (provider: string) => boolean;
  modelInherit?: InheritChoice;
  thinkingInherit?: InheritChoice;
  /** Offer "CLI default" as a thinking level (not where null means "inherit"). */
  cliDefault?: boolean;
  /** Offer the model's stages outside the scale too (one agent's own choice). */
  ownStages?: boolean;
}) {
  const loaded = useModelCatalogue();
  const catalogue = given === undefined ? loaded : given;
  const vendor = vendorOf(catalogue, value.agent_cli);
  const models = vendor?.models ?? [];
  const listed = !value.model || models.some((m) => m.id === value.model);
  const [otherChosen, setOtherChosen] = useState(false);
  const modelInherited = !!modelInherit?.inherited;
  const custom = !modelInherited && (otherChosen || !listed);
  const extra = ownStages ? effortsFor(vendor, value.model).filter((s) => !isLevel(s.id)) : [];
  const ownStage = !value.thinking && value.effort && !isLevel(value.effort) ? value.effort : null;
  if (ownStages && ownStage && !extra.some((s) => s.id === ownStage))
    extra.push({ id: ownStage, label: `${ownStage} (not listed)` });
  const thinkingInherited = !!thinkingInherit?.inherited;
  const thinkingValue = thinkingInherited ? INHERIT : (value.thinking ?? (ownStage ? STAGE + ownStage : ''));

  const vendorName = vendor?.name ?? value.agent_cli;
  const native = nativeFor(vendor, value.model, value.thinking);
  const nativeHint =
    modelInherited || thinkingInherited || !value.thinking || native === undefined
      ? undefined
      : native === null
        ? `${vendorName} offers no thinking stages for this model: the CLI decides.`
        : `${vendorName} gets “${native}”.`;
  const thinkingHint = [nativeHint, hint].filter(Boolean).join(' ') || undefined;

  return (
    <>
      <div className="ad-settings__pair">
        <Field label="Provider">
          {(id) => (
            <Select
              id={id}
              value={modelInherited ? INHERIT : value.agent_cli}
              onChange={(e) => {
                setOtherChosen(false);
                if (e.target.value === INHERIT) modelInherit?.onInherit();
                else onChange({ agent_cli: e.target.value, model: null });
              }}
              options={[
                ...(modelInherit ? [{ value: INHERIT, label: `Inherited: ${modelInherit.label}` }] : []),
                ...vendorIds(catalogue, value.agent_cli).filter((v) => !providerAllowed || providerAllowed(v)).map((v) => ({
                  value: v,
                  label: vendorOf(catalogue, v)?.name ?? (v === CLAUDE_API ? 'Claude API' : v),
                })),
              ]}
            />
          )}
        </Field>
        {!modelInherited && (
          <Field label="Model">
            {(id) => (
              <Select
                id={id}
                value={custom ? OTHER : (value.model ?? '')}
                onChange={(e) => {
                  const v = e.target.value;
                  setOtherChosen(v === OTHER);
                  if (v !== OTHER) onChange({ model: v || null });
                }}
                options={[
                  { value: '', label: 'CLI default' },
                  ...models.map((m) => ({ value: m.id, label: m.label })),
                  { value: OTHER, label: 'Other…' },
                ]}
              />
            )}
          </Field>
        )}
      </div>
      {custom && (
        <Field label="Model id" hint="Any model or alias the CLI accepts">
          {(id) => (
            <TextInput
              id={id}
              placeholder="CLI default"
              value={value.model ?? ''}
              onChange={(e) => onChange({ model: e.target.value.trim() || null })}
            />
          )}
        </Field>
      )}
      <Field label="Thinking level" hint={thinkingHint}>
        {(id) => (
          <Select
            id={id}
            value={thinkingValue}
            onChange={(e) => {
              const v = e.target.value;
              if (v === INHERIT) thinkingInherit?.onInherit();
              else if (v.startsWith(STAGE)) onChange({ thinking: null, effort: v.slice(STAGE.length) });
              else onChange({ thinking: isLevel(v) ? v : null, effort: null });
            }}
            options={[
              ...(thinkingInherit ? [{ value: INHERIT, label: `Inherited: ${thinkingInherit.label}` }] : []),
              ...(cliDefault ? [{ value: '', label: 'CLI default' }] : []),
              ...LEVELS.map((l) => ({ value: l, label: LEVEL_LABELS[l] })),
              ...extra.map((s) => ({ value: STAGE + s.id, label: `${s.label} (${vendorName} only)` })),
            ]}
          />
        )}
      </Field>
    </>
  );
}

/** "Codex · gpt-6.2-astra", "Claude Code · CLI default": a provider and model in words. */
export function modelLabel(catalogue: ModelCatalogue | null, agent_cli: string, model: string | null): string {
  const name = vendorOf(catalogue, agent_cli)?.name ?? (agent_cli === CLAUDE_API ? 'Claude API' : agent_cli);
  return `${name} · ${model ?? 'CLI default'}`;
}

export function thinkingLabel(thinking: Thinking | null): string {
  return thinking ? LEVEL_LABELS[thinking] : 'CLI default';
}
