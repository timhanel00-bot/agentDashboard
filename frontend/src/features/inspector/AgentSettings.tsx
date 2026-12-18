/** Inspector "Settings" tab of an agent: every editable field, saved with one PATCH. */
import { useEffect, useMemo, useState } from 'react';
import { api, unwrap } from '../../api/client';
import { isAgent, type AgentNode, type GraphNode } from '../../api/types';
import { SchemaFields } from '../../app/CreateAgentDialog';
import { useDashboard } from '../../app/store';
import { Button, Checkbox, ErrorText, Field, Select, TextArea, TextInput, Topic } from '../../ui';
import { BridgeFoldout } from '../bridge/BridgeFoldout';
import { ScopeBridges } from '../bridge/ScopeBridges';
import { useAgentPresets, usePresets } from '../palette/presets';
import { ModelPicker, modelLabel, thinkingLabel } from '../models/ModelPicker';
import { useInherited } from '../../app/CreateAgentDialog';
import { applyModel, CLAUDE_API, useModelCatalogue } from '../models/catalogue';
import { CapabilityPicker } from './CapabilityPicker';
import { applyPlan, PlanModeField } from './planMode';
import {
  BASE_SKILLS,
  RANKS,
  draftOf,
  fillFromPreset,
  patchOf,
  reachText,
  roleOf,
  roleText,
  runtimeLock,
  scopeOf,
  validate,
  type AgentDraft,
} from './settings';

const LIVE = new Set(['starting', 'idle', 'working', 'waiting', 'blocked']);

export function AgentSettings({ node }: { node: GraphNode }) {
  if (!isAgent(node)) return null;
  return <AgentForm key={node.id} node={node} />;
}

function AgentForm({ node }: { node: AgentNode }) {
  const runtimes = useDashboard((s) => s.runtimes);
  const nodes = useDashboard((s) => s.nodes);
  const scope = useMemo(() => scopeOf(node.id, nodes), [node.id, nodes]);
  const presets = useAgentPresets();
  const { loaded: presetsLoaded, load: loadPresets } = usePresets();
  useEffect(() => {
    if (!presetsLoaded) void loadPresets();
  }, [presetsLoaded, loadPresets]);
  const [draft, setDraft] = useState<AgentDraft>(() => draftOf(node));
  const preset = presets.find((p) => p.id === draft.preset);
  const missing = preset?.skills.filter((s) => !BASE_SKILLS.includes(s) && !draft.skills.includes(s)) ?? [];
  const inherited = useInherited(node.project, node.parent);
  const catalogue = useModelCatalogue();
  const [error, setError] = useState<unknown>(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [modelNote, setModelNote] = useState<string | null>(null);
  const patch = useMemo(() => patchOf(node, draft), [node, draft]);
  const dirty = Object.keys(patch).length > 0;

  // Follow server-side changes while the user has not edited anything.
  const [baseline, setBaseline] = useState(node);
  if (baseline !== node) {
    setBaseline(node);
    if (!Object.keys(patchOf(baseline, draft)).length) setDraft(draftOf(node));
  }

  const update = (p: Partial<AgentDraft>) => {
    setSaved(false);
    setDraft((d) => ({ ...d, ...p }));
  };
  const runtime = runtimes.find((r) => r.name === draft.runtime);
  const live = LIVE.has(node.state);
  const switchProvider = live && draft.agent_cli !== (node.session_cli ?? node.agent_cli);
  const locked = runtimeLock(node, live);
  const role = roleOf(draft);

  const save = async () => {
    const problem = validate(draft);
    if (problem) return setError(problem);
    setError(null);
    setSaving(true);
    try {
      if (dirty)
        await unwrap(api.PATCH('/api/nodes/{node_id}', { params: { path: { node_id: node.id } }, body: patch }));
      setSaved(true);
      const notes = [
        await applyModel(node.id, live, patch, switchProvider),
        await applyPlan(node.id, live, (patch.options?.plan_mode ?? false) !== (node.options.plan_mode ?? false)),
      ].filter(Boolean);
      setModelNote(notes.length ? notes.join(' ') : null);
    } catch (err) {
      setError(err);
    } finally {
      setSaving(false);
    }
  };

  return (
    <form
      // A refused value in a closed topic could not be shown, and Save would seem to do nothing.
      onInvalidCapture={(e) => (e.target as HTMLElement).closest('details')?.setAttribute('open', '')}
      className="ad-settings"
      onSubmit={(e) => {
        e.preventDefault();
        if (!saving && (dirty || switchProvider)) void save();
      }}
      onKeyDown={(e) => {
        // Ctrl/Cmd+Enter saves from a text area too.
        if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !saving && (dirty || switchProvider)) {
          e.preventDefault();
          void save();
        }
      }}
    >
      <div className="ad-settings__body">
        <Topic title="Agent" open>
          <Field label="Name">
            {(id) => <TextInput id={id} value={draft.name} onChange={(e) => update({ name: e.target.value })} />}
          </Field>
          <Field label="Role instructions" hint="Prepended to the network and skill instructions on every start.">
            {(id) => (
              <TextArea
                id={id}
                rows={7}
                value={draft.role_instructions}
                onChange={(e) => update({ role_instructions: e.target.value })}
              />
            )}
          </Field>
          {missing.length > 0 && (
            <Button size="sm" variant="ghost" onClick={() => update({ skills: [...draft.skills, ...missing] })}>
              Add missing preset skills · {missing.join(', ')}
            </Button>
          )}
          <Field
            label="Turn into"
            hint="Fills in the role instructions, skills, capabilities and options of a preset. Nothing changes until you save; name, model, runtime and conversation stay."
          >
            {(id) => (
              <Select
                id={id}
                value=""
                onChange={(e) => {
                  const preset = presets.find((p) => p.id === e.target.value);
                  if (preset) update(fillFromPreset(draft, preset));
                }}
                options={[
                  { value: '', label: 'Choose a preset…' },
                  ...presets.map((p) => ({ value: p.id, label: p.id.includes(':') ? `${p.name} (Project)` : p.name })),
                ]}
              />
            )}
          </Field>
        </Topic>

        <Topic title="LLM Provider">
          <details className="ad-advanced">
            <summary>Advanced: runtime kind (the project settings decide where agents run)</summary>
          <Field label="Runtime" hint={locked ?? (runtime?.detail || undefined)}>
            {(id) => (
              <Select
                id={id}
                value={draft.runtime}
                disabled={locked !== null}
                onChange={(e) => update({ runtime: e.target.value, runtime_options: {} })}
                options={(runtimes.length ? runtimes : [{ name: draft.runtime, label: draft.runtime, available: true }]).map(
                  (r) => ({ value: r.name, label: r.available ? r.label : `${r.label} (unavailable)` }),
                )}
              />
            )}
          </Field>
          {runtime && (
            <SchemaFields
              schema={runtime.options_schema}
              value={draft.runtime_options}
              onChange={(runtime_options) => update({ runtime_options })}
            />
          )}
          </details>
          <ModelPicker
            value={{
              agent_cli: draft.model_inherited ? inherited.agent_cli : draft.agent_cli,
              model: draft.model_inherited ? inherited.model : draft.model || null,
              thinking: draft.thinking_inherited ? inherited.thinking : draft.thinking,
              effort: draft.effort || null,
            }}
            ownStages
            modelInherit={{
              inherited: draft.model_inherited,
              label: `${modelLabel(catalogue, inherited.agent_cli, inherited.model)} (${inherited.modelFrom})`,
              onInherit: () => update({ model_inherited: true, agent_cli: inherited.agent_cli, model: inherited.model ?? '' }),
            }}
            thinkingInherit={{
              inherited: draft.thinking_inherited,
              label: `${thinkingLabel(inherited.thinking)} (${inherited.thinkingFrom})`,
              onInherit: () => update({ thinking_inherited: true, thinking: inherited.thinking }),
            }}
            providerAllowed={locked && node.runtime !== 'terok' ? (id) => id !== CLAUDE_API : undefined}
            onChange={(c) =>
              update({
                ...((c.agent_cli !== undefined || c.model !== undefined) && { model_inherited: false }),
                ...(c.agent_cli !== undefined && { agent_cli: c.agent_cli }),
                ...(c.agent_cli === CLAUDE_API && draft.runtime !== 'terok' && { runtime: 'terok', runtime_options: {} }),
                ...(c.model !== undefined && { model: c.model ?? '' }),
                ...(c.thinking !== undefined && { thinking_inherited: false, thinking: c.thinking, effort: c.effort ?? '' }),
              })
            }
            hint={
              live
                ? switchProvider
                  ? 'Switching opens a new provider session when the agent is idle. Earlier chat stays visible.'
                  : locked ?? 'Applied to the running session when its CLI allows it, else at the next start.'
                : locked ?? undefined
            }
          />
          {modelNote && <p className="ad-muted ad-settings__role-note">{modelNote}</p>}
          <Checkbox
            label="Unrestricted (skip the CLI's permission prompts)"
            checked={draft.unrestricted}
            onChange={(unrestricted) => update({ unrestricted })}
          />
          <PlanModeField checked={draft.plan_mode} onChange={(plan_mode) => update({ plan_mode })} />
        </Topic>

        {node.runtime === 'terok' && (
          <Topic title="Bridges">
            <span className="ad-muted">Changes here apply at once, without Save.</span>
            <ScopeBridges scope={`node:${node.id}`} kind="task" />
            <strong>Open for this task</strong>
            <BridgeFoldout node={node} inSettings />
          </Topic>
        )}

        <Topic title="Wake timer">
          <Field label="Interval (seconds)" hint="0 turns the timer off. Wakes only while idle, never stacked.">
            {(id) => (
              <TextInput
                id={id}
                type="number"
                min={0}
                step={1}
                value={String(draft.wake_interval_s)}
                onChange={(e) => update({ wake_interval_s: e.target.value === '' ? 0 : Number(e.target.value) })}
              />
            )}
          </Field>
          {draft.wake_interval_s > 0 && (
            <Field label="Wake prompt">
              {(id) => (
                <TextArea id={id} rows={3} value={draft.wake_prompt} onChange={(e) => update({ wake_prompt: e.target.value })} />
              )}
            </Field>
          )}
          {draft.wake_interval_s > 0 && draft.capabilities.includes('bridges.spawn') && (
            <Checkbox
              label="Skip the wake while no bridge is open or asked for in its scope"
              checked={draft.wake_for_bridges}
              onChange={(wake_for_bridges) => update({ wake_for_bridges })}
            />
          )}
        </Topic>

        <Topic title="Session">
          <Checkbox
            label="Auto-compaction"
            checked={draft.autocompact_enabled}
            onChange={(autocompact_enabled) => update({ autocompact_enabled })}
          />
          {draft.autocompact_enabled && (
            <Field label="Compact above (% of context)">
              {(id) => (
                <TextInput
                  id={id}
                  type="number"
                  min={1}
                  max={100}
                  value={String(draft.autocompact_percent)}
                  onChange={(e) => update({ autocompact_percent: Number(e.target.value) })}
                />
              )}
            </Field>
          )}
        </Topic>

        <Topic title="Role">
          <Checkbox
            label={
              <span>
                Coordinator <span className="ad-muted">· may message every node in its scope, changes nothing</span>
              </span>
            }
            checked={draft.coordinator || draft.manager}
            disabled={draft.manager}
            onChange={(coordinator) => update({ coordinator })}
          />
          <Checkbox
            label={
              <span>
                Manager <span className="ad-muted">· also creates, edits, deletes, starts and stops nodes in its scope</span>
              </span>
            }
            checked={draft.manager}
            onChange={(manager) => update({ manager })}
          />
          {node.parent === null && (
            <Checkbox
              label={
                <span>
                  Reaches other projects{' '}
                  <span className="ad-muted">
                    · allows channels to other projects and, with repos.pr, fork-to-upstream requests
                  </span>
                </span>
              }
              checked={draft.cross_project}
              onChange={(cross_project) => update({ cross_project })}
            />
          )}
          <Field label="Rank" hint="Its place in the chain of command: who reaches it at once and who may ask it to fan out.">
            {(id) => (
              <Select
                id={id}
                value={draft.rank ?? ''}
                onChange={(e) => update({ rank: (e.target.value || null) as AgentDraft['rank'] })}
                options={RANKS}
              />
            )}
          </Field>
          {draft.spawns !== null ? (
            <Field label="May create only these presets" hint="Preset ids, separated by commas.">
              {(id) => (
                <div className="ad-row">
                  <TextInput
                    key={node.id}
                    id={id}
                    defaultValue={draft.spawns?.join(', ')}
                    onChange={(e) =>
                      update({ spawns: e.target.value.split(',').map((s) => s.trim()).filter(Boolean) })
                    }
                  />
                  <Button size="sm" onClick={() => update({ spawns: null })}>
                    Lift
                  </Button>
                </div>
              )}
            </Field>
          ) : (
            <Checkbox
              label={
                <span>
                  Limit which presets it may create <span className="ad-muted">· with `tasks.spawn`</span>
                </span>
              }
              checked={false}
              onChange={() => update({ spawns: ['worker'] })}
            />
          )}
          <p className="ad-settings__role" data-testid="role-text">
            {roleText(role, scope, draft.capabilities.includes('messages.scope'))} {reachText(scope)}
          </p>
          <p className="ad-muted ad-settings__role-note">
            You may switch these on and off for any agent. Agents: a coordinator or manager may make an agent a
            coordinator; only a manager may make one a manager, and only below its own level. Only you can make a
            top-level manager.
          </p>
        </Topic>

        <Topic title="Capabilities">
          <CapabilityPicker
            topLevel={node.parent === null}
            value={draft.capabilities}
            role={role}
            onChange={(capabilities) => update({ capabilities })}
          />
        </Topic>
      </div>

      <div className="ad-settings__footer" data-dirty={dirty || undefined}>
        <ErrorText error={error} />
        <div className="ad-row">
          <span className="ad-muted ad-settings__status">{dirty ? 'Unsaved changes' : saved ? 'Saved' : 'Up to date'}</span>
          <span className="ad-spacer" />
          <Button
            size="sm"
            disabled={!dirty || saving}
            onClick={() => {
              setDraft(draftOf(node));
              setError(null);
            }}
          >
            Revert
          </Button>
          <Button size="sm" variant="primary" type="submit" disabled={(!dirty && !switchProvider) || saving}>
            {switchProvider ? (dirty ? 'Save and switch provider' : 'Switch provider') : 'Save'}
          </Button>
        </div>
      </div>
    </form>
  );
}
