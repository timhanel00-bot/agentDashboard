/** Form fields of the dashboard-wide settings and of a project's overrides. */
import { useEffect, useState } from 'react';
import type { Schemas } from '../../api/types';
import { Field, Select, TextInput } from '../../ui';
import { useModelCatalogue } from '../models/catalogue';
import { ModelPicker, modelLabel, thinkingLabel } from '../models/ModelPicker';

export type Settings = Schemas['Settings-Output'];
export type Overrides = Schemas['SettingsOverrides-Output'];

export const NO_OVERRIDES: Overrides = {
  autocompact_tokens: null,
  unrestricted: null,
  agent_cli: null,
  model: null,
  thinking: null,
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
      <ModelPicker
        value={{
          agent_cli: value.agent_cli ?? general.agent_cli,
          model: value.agent_cli ? value.model : general.model,
          thinking: value.thinking ?? general.thinking ?? null,
        }}
        cliDefault={false}
        modelInherit={{
          inherited: value.agent_cli === null,
          label: `${modelLabel(catalogue, general.agent_cli, general.model)} (dashboard)`,
          onInherit: () => onChange({ ...value, agent_cli: null, model: null }),
        }}
        thinkingInherit={{
          inherited: value.thinking === null,
          label: `${thinkingLabel(general.thinking ?? null)} (dashboard)`,
          onInherit: () => onChange({ ...value, thinking: null }),
        }}
        onChange={(c) =>
          onChange({
            ...value,
            ...((c.agent_cli !== undefined || c.model !== undefined) && {
              agent_cli: c.agent_cli ?? value.agent_cli ?? general.agent_cli,
              model: c.model !== undefined ? c.model : value.agent_cli ? value.model : general.model,
            }),
            ...(c.thinking !== undefined && { thinking: c.thinking }),
          })
        }
        hint="For the project's agents that inherit them, unless their group sets its own."
      />
    </>
  );
}
