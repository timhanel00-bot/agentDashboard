/**
 * Provider, Model and Effort drop-downs (PLAN.md 11.11), used by the create dialog and the
 * inspector settings. Model offers "CLI default", the vendor's models and "Other…" (free text);
 * Effort offers "CLI default" and the stages of the chosen model, and is hidden when it has none.
 * Changing the vendor resets model and effort to the CLI default.
 */
import { useState } from 'react';
import { Field, Select, TextInput } from '../../ui';
import { CLAUDE_API, effortsFor, useModelCatalogue, vendorIds, vendorOf, type ModelCatalogue } from './catalogue';

export interface ModelChoice {
  agent_cli: string;
  model: string | null;
  effort: string | null;
}

const OTHER = '__other__';

export function ModelPicker({
  value,
  onChange,
  catalogue: given,
  hint,
  providerAllowed,
}: {
  value: ModelChoice;
  onChange: (change: Partial<ModelChoice>) => void;
  /** For tests; by default the catalogue is loaded from the backend. */
  catalogue?: ModelCatalogue | null;
  /** Shown under the Effort (or Model) field, e.g. "applies at the next start". */
  hint?: string;
  providerAllowed?: (provider: string) => boolean;
}) {
  const loaded = useModelCatalogue();
  const catalogue = given === undefined ? loaded : given;
  const vendor = vendorOf(catalogue, value.agent_cli);
  const models = vendor?.models ?? [];
  const listed = !value.model || models.some((m) => m.id === value.model);
  const [otherChosen, setOtherChosen] = useState(false);
  const custom = otherChosen || !listed;
  const efforts = effortsFor(vendor, value.model);
  const effortOptions = [...efforts];
  if (value.effort && !efforts.some((e) => e.id === value.effort))
    effortOptions.push({ id: value.effort, label: `${value.effort} (not listed)` });

  const chooseModel = (model: string | null) => {
    const stages = effortsFor(vendor, model);
    onChange({ model, effort: value.effort && stages.some((e) => e.id === value.effort) ? value.effort : null });
  };

  return (
    <>
      <div className="ad-settings__pair">
        <Field label="Provider">
          {(id) => (
            <Select
              id={id}
              value={value.agent_cli}
              onChange={(e) => {
                setOtherChosen(false);
                onChange({ agent_cli: e.target.value, model: null, effort: null });
              }}
              options={vendorIds(catalogue, value.agent_cli).filter((v) => !providerAllowed || providerAllowed(v)).map((v) => ({
                value: v,
                label: vendorOf(catalogue, v)?.name ?? (v === CLAUDE_API ? 'Claude API' : v),
              }))}
            />
          )}
        </Field>
        <Field label="Model" hint={effortOptions.length ? undefined : hint}>
          {(id) => (
            <Select
              id={id}
              value={custom ? OTHER : (value.model ?? '')}
              onChange={(e) => {
                const v = e.target.value;
                setOtherChosen(v === OTHER);
                if (v !== OTHER) chooseModel(v || null);
              }}
              options={[
                { value: '', label: 'CLI default' },
                ...models.map((m) => ({ value: m.id, label: m.label })),
                { value: OTHER, label: 'Other…' },
              ]}
            />
          )}
        </Field>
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
      {effortOptions.length > 0 && (
        <Field label="Effort" hint={hint}>
          {(id) => (
            <Select
              id={id}
              value={value.effort ?? ''}
              onChange={(e) => onChange({ effort: e.target.value || null })}
              options={[{ value: '', label: 'CLI default' }, ...effortOptions.map((e) => ({ value: e.id, label: e.label }))]}
            />
          )}
        </Field>
      )}
    </>
  );
}
