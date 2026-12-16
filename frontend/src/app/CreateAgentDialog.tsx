/**
 * Create-agent dialog: core fields (name, runtime and its options, CLI, model, instructions)
 * followed by the sections features register with registerCreateAgentSection.
 */
import { useMemo, useState } from 'react';
import { api, unwrap } from '../api/client';
import type { GraphNode, RuntimeInfo } from '../api/types';
import {
  Button,
  Checkbox,
  Dialog,
  ErrorText,
  Field,
  Section,
  Select,
  Stack,
  TextArea,
  TextInput,
} from '../ui';
import { ModelPicker, modelLabel, thinkingLabel } from '../features/models/ModelPicker';
import { CLAUDE_API, useModelCatalogue } from '../features/models/catalogue';
import { inheritedFor, type Inherited } from '../features/models/thinking';
import { createAgentSections, useRegistry, type AgentDraft } from './registry';
import { useDashboard } from './store';

interface JsonSchemaProperty {
  type?: string;
  title?: string;
  description?: string;
  enum?: string[];
  default?: unknown;
}

/** Renders a flat JSON schema (string, number, boolean, enum) as form fields. */
export function SchemaFields({
  schema,
  value,
  onChange,
}: {
  schema: RuntimeInfo['options_schema'];
  value: Record<string, unknown>;
  onChange: (value: Record<string, unknown>) => void;
}) {
  const properties = (schema.properties ?? {}) as Record<string, JsonSchemaProperty>;
  return (
    <>
      {Object.entries(properties).map(([key, prop]) => {
        const current = value[key] ?? prop.default;
        const label = prop.title ?? key;
        const set = (v: unknown) => onChange({ ...value, [key]: v });
        if (prop.enum) {
          return (
            <Field key={key} label={label} hint={prop.description}>
              {(id) => (
                <Select
                  id={id}
                  value={String(current ?? '')}
                  onChange={(e) => set(e.target.value)}
                  options={[{ value: '', label: '—' }, ...prop.enum!.map((v) => ({ value: v, label: v }))]}
                />
              )}
            </Field>
          );
        }
        if (prop.type === 'boolean') {
          return <Checkbox key={key} label={label} checked={Boolean(current)} onChange={set} />;
        }
        return (
          <Field key={key} label={label} hint={prop.description}>
            {(id) => (
              <TextInput
                id={id}
                type={prop.type === 'number' || prop.type === 'integer' ? 'number' : 'text'}
                value={current === undefined || current === null ? '' : String(current)}
                onChange={(e) =>
                  set(prop.type === 'number' || prop.type === 'integer' ? Number(e.target.value) : e.target.value)
                }
              />
            )}
          </Field>
        );
      })}
    </>
  );
}

export interface DraftProps {
  draft: AgentDraft;
  update: (patch: Partial<AgentDraft>) => void;
}

export function RuntimeFields({ draft, update }: DraftProps) {
  const runtimes = useDashboard((s) => s.runtimes);
  const projectRuntime = useDashboard((s) => s.projects.find((p) => p.id === (draft.project ?? s.projectId))?.effective_runtime);
  const runtime = useMemo(() => runtimes.find((r) => r.name === draft.runtime), [runtimes, draft.runtime]);
  return (
    <details className="ad-advanced">
      <summary>Advanced: runtime</summary>
      <Field
        label="Runtime"
        hint={runtime ? runtime.detail || (runtime.isolated ? 'isolated' : 'not isolated') : "The project's runtime, set in the project settings"}
      >
        {(id) => (
          <Select
            id={id}
            value={draft.runtime ?? ''}
            onChange={(e) => update({ runtime: e.target.value || null, runtime_options: {} })}
            options={[
              { value: '', label: `As the project (${projectRuntime ?? 'default'})` },
              ...runtimes.map((r) => ({
                value: r.name,
                label: r.available ? r.label : `${r.label} (unavailable)`,
              })),
            ]}
          />
        )}
      </Field>
      {runtime && (
        <SchemaFields
          schema={runtime.options_schema}
          value={(draft.runtime_options ?? {}) as Record<string, unknown>}
          onChange={(runtime_options) => update({ runtime_options })}
        />
      )}
    </details>
  );
}

/** What a new agent at `parent` of `project` inherits, with where each part comes from. */
export function useInherited(project: string | null | undefined, parent: string | null | undefined): Inherited {
  const nodes = useDashboard((s) => s.nodes) as Record<string, GraphNode>;
  const settings = useDashboard((s) => s.projects.find((p) => p.id === project)?.effective_settings);
  return inheritedFor(
    nodes,
    parent,
    { agent_cli: settings?.agent_cli ?? 'claude', model: settings?.model ?? null, thinking: settings?.thinking ?? null },
  );
}

/** `inheritFrom`: name the source in words instead of the values (the preset dialog). */
export function ModelFields({ draft, update, inheritFrom }: DraftProps & { inheritFrom?: string }) {
  const catalogue = useModelCatalogue();
  const inherited = useInherited(draft.project, draft.parent);
  const modelInherited = draft.model_inherited !== false;
  const thinkingInherited = draft.thinking_inherited !== false;
  return (
    <ModelPicker
      value={{
        agent_cli: modelInherited ? inherited.agent_cli : (draft.agent_cli ?? 'claude'),
        model: modelInherited ? inherited.model : (draft.model ?? null),
        thinking: thinkingInherited ? inherited.thinking : (draft.thinking ?? null),
        effort: draft.effort ?? null,
      }}
      modelInherit={{
        inherited: modelInherited,
        label: inheritFrom ?? `${modelLabel(catalogue, inherited.agent_cli, inherited.model)} (${inherited.modelFrom})`,
        onInherit: () => update({ model_inherited: true }),
      }}
      thinkingInherit={{
        inherited: thinkingInherited,
        label: inheritFrom ?? `${thinkingLabel(inherited.thinking)} (${inherited.thinkingFrom})`,
        onInherit: () => update({ thinking_inherited: true, effort: null }),
      }}
      onChange={(choice) => update({
        ...((choice.agent_cli !== undefined || choice.model !== undefined) && {
          model_inherited: false,
          agent_cli: choice.agent_cli ?? (modelInherited ? inherited.agent_cli : draft.agent_cli),
          model: choice.model !== undefined ? choice.model : modelInherited ? inherited.model : draft.model,
        }),
        ...(choice.thinking !== undefined && { thinking_inherited: false, thinking: choice.thinking, effort: choice.effort ?? null }),
        ...(choice.agent_cli === CLAUDE_API && { runtime: 'terok', runtime_options: {} }),
      })}
    />
  );
}

export function emptyDraft(defaults: Record<string, unknown>): AgentDraft {
  // runtime null: the project's runtime (PLAN.md 11.3); another kind only under "Advanced".
  // The dialog may create an agent in another project than the one shown (Tasks board).
  const { projectId, projects } = useDashboard.getState();
  const project = (defaults.project as string | undefined) ?? projectId;
  const settings = projects.find((p) => p.id === project)?.effective_settings;
  // Provider, model and thinking level inherit unless a preset names them (`draftFromPreset`).
  const choice = {
    agent_cli: settings?.agent_cli ?? 'claude',
    model: settings?.model ?? null,
    thinking: settings?.thinking ?? null,
    model_inherited: true,
    thinking_inherited: true,
  };
  return { kind: 'agent', name: '', runtime: null, project, ...choice, role_instructions: '', ...defaults } as AgentDraft;
}

export function CreateAgentDialog() {
  const defaults = useDashboard((s) => s.createAgent.defaults);
  const close = useDashboard((s) => s.closeCreateAgent);
  const onCreated = useDashboard((s) => s.createAgent.onCreated);
  const select = useDashboard((s) => s.select);
  const sections = useRegistry(createAgentSections);
  const [draft, setDraft] = useState<AgentDraft>(() => emptyDraft(defaults));
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const update = (patch: Partial<AgentDraft>) => setDraft((d) => ({ ...d, ...patch }));

  const submit = async () => {
    const problem =
      (!draft.name.trim() && 'Name is required') ||
      sections.map((s) => s.validate?.(draft)).find(Boolean) ||
      null;
    if (problem) return setError(problem);
    setBusy(true);
    try {
      const body = draft.agent_cli === CLAUDE_API ? { ...draft, runtime: 'terok' } : draft;
      const node = await unwrap(api.POST('/api/nodes', { body }));
      if (node.project === useDashboard.getState().projectId) select(node.id);
      close();
      onCreated?.(node);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title="New agent"
      onClose={close}
      footer={
        <>
          <Button onClick={close}>Cancel</Button>
          <Button variant="primary" onClick={submit} disabled={busy}>
            Create
          </Button>
        </>
      }
    >
      <Stack>
        <Field label="Name">
          {(id) => (
            <TextInput id={id} autoFocus value={draft.name} onChange={(e) => update({ name: e.target.value })} />
          )}
        </Field>
        <RuntimeFields draft={draft} update={update} />
        <ModelFields draft={draft} update={update} />
        <Field label="Role instructions">
          {(id) => (
            <TextArea
              id={id}
              value={draft.role_instructions ?? ''}
              onChange={(e) => update({ role_instructions: e.target.value })}
            />
          )}
        </Field>
      </Stack>
      {sections.map(({ id, title, component: SectionBody }) => (
        <Section key={id} title={title}>
          <SectionBody draft={draft} update={update} />
        </Section>
      ))}
      <ErrorText error={error} />
    </Dialog>
  );
}
