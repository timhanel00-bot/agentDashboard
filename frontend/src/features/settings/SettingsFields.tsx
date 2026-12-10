/** Form fields of the dashboard-wide settings and of a project's overrides. */
import { useEffect, useState } from 'react';
import type { Schemas } from '../../api/types';
import { Checkbox, Field, Select, TextInput, Stack } from '../../ui';
import { useModelCatalogue, vendorOf } from '../models/catalogue';
import { useBridge } from '../bridge/store';
import { ModelPicker } from '../models/ModelPicker';

export type Settings = Schemas['Settings-Output'];
export type Overrides = Schemas['SettingsOverrides-Output'];

export const NO_OVERRIDES: Overrides = {
  autocompact_tokens: null,
  unrestricted: null,
  agent_cli: null,
  model: null,
  effort: null,
  bridge_targets: null,
};

export const formatTokens = (tokens: number) => (tokens ? `${tokens.toLocaleString('en-US')} tokens` : 'off');

const MIN_TOKENS = 10_000;

export function tokensProblem(tokens: number | null): string | null {
  return tokens !== null && tokens !== 0 && !(Number.isInteger(tokens) && tokens >= MIN_TOKENS)
    ? `The auto-compact limit must be 0 (off) or at least ${MIN_TOKENS} tokens.`
    : null;
}

/** A token limit, saved when the field is left. With `inherited`, an empty field means that value. */
export function TokensField({
  value,
  inherited,
  onCommit,
}: {
  value: number | null;
  inherited?: number;
  onCommit: (value: number | null) => void;
}) {
  const [text, setText] = useState(value === null ? '' : String(value));
  useEffect(() => setText(value === null ? '' : String(value)), [value]);
  const commit = () => {
    const next = text.trim() === '' ? null : Number(text);
    if (next === null && inherited === undefined) return setText(String(value));
    if (next !== value) onCommit(next);
  };
  const base = 'Agents are compacted after a turn that reaches this many tokens. 0 turns the limit off, otherwise at least 10000.';
  return (
    <Field
      label="Auto-compact at (tokens)"
      hint={inherited === undefined ? base : `${base} Empty: the dashboard setting (${formatTokens(inherited)}).`}
    >
      {(id) => (
        <TextInput
          id={id}
          type="number"
          min={0}
          step={10_000}
          value={text}
          placeholder={inherited === undefined ? undefined : String(inherited)}
          onChange={(e) => setText(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => e.key === 'Enter' && commit()}
        />
      )}
    </Field>
  );
}

/** The compute targets new agents start with. Names that are no longer configured stay visible while chosen. */
export function TargetsField({ value, onChange }: { value: string[]; onChange: (value: string[]) => void }) {
  const configured = useBridge((s) => s.targets?.targets);
  const loadTargets = useBridge((s) => s.loadTargets);
  useEffect(() => {
    // Without a gateway there is nothing to choose; the Compute bridge section says why.
    loadTargets().catch(() => undefined);
  }, [loadTargets]);
  const names = [...new Set([...(configured ?? []), ...value])].sort();
  if (!names.length) return <span className="ad-muted">No compute targets are set up yet (Dashboard settings, Compute bridge).</span>;
  return (
    <div role="group" aria-label="Compute targets of new agents">
      <Stack gap={1}>
      {names.map((name) => (
        <Checkbox
          key={name}
          label={name}
          checked={value.includes(name)}
          onChange={(on) => onChange(on ? [...value, name].sort() : value.filter((t) => t !== name))}
        />
      ))}
      </Stack>
    </div>
  );
}

export function OverrideFields({
  value,
  general,
  onChange,
}: {
  value: Overrides;
  general: Settings;
  onChange: (value: Overrides) => void;
}) {
  const catalogue = useModelCatalogue();
  const inheritedModel = [
    vendorOf(catalogue, general.agent_cli)?.name ?? general.agent_cli,
    general.model ?? 'CLI default',
    general.effort,
  ].filter(Boolean).join(', ');
  return (
    <>
      <TokensField
        value={value.autocompact_tokens}
        inherited={general.autocompact_tokens}
        onCommit={(autocompact_tokens) => onChange({ ...value, autocompact_tokens })}
      />
      <Field label="Tool approvals of new agents">
        {(id) => (
          <Select
            id={id}
            value={value.unrestricted === null ? '' : String(value.unrestricted)}
            onChange={(e) =>
              onChange({ ...value, unrestricted: e.target.value === '' ? null : e.target.value === 'true' })
            }
            options={[
              { value: '', label: `Dashboard setting (${general.unrestricted ? 'skip approvals' : 'ask'})` },
              { value: 'false', label: 'Ask' },
              { value: 'true', label: 'Skip approvals' },
            ]}
          />
        )}
      </Field>
      <Checkbox
        label={`New agents use the dashboard's provider and model (${inheritedModel})`}
        checked={value.agent_cli === null}
        onChange={(inherit) =>
          onChange({
            ...value,
            agent_cli: inherit ? null : general.agent_cli,
            model: inherit ? null : general.model,
            effort: inherit ? null : general.effort,
          })
        }
      />
      {value.agent_cli !== null && (
        <ModelPicker
          value={{ agent_cli: value.agent_cli, model: value.model, effort: value.effort }}
          onChange={(choice) => onChange({ ...value, ...choice })}
        />
      )}
      <Checkbox
        label={`New agents use the dashboard's compute targets (${general.bridge_targets.join(', ') || 'none'})`}
        checked={value.bridge_targets === null}
        onChange={(inherit) => onChange({ ...value, bridge_targets: inherit ? null : general.bridge_targets })}
      />
      {value.bridge_targets !== null && (
        <TargetsField value={value.bridge_targets} onChange={(bridge_targets) => onChange({ ...value, bridge_targets })} />
      )}
    </>
  );
}
