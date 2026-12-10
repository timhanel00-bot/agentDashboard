/**
 * Project settings (from the gear on the open tab, PLAN.md 11.3): name, the runtime of the
 * project's agents and, for terok, which terok project they run in (one the dashboard creates
 * by itself, or an existing one adopted here), and deleting the project.
 */
import { useEffect, useState } from 'react';
import { api, unwrap } from '../api/client';
import type { Project } from '../api/types';
import { BackupSection } from '../features/backup/BackupSection';
import { SETUP_CONFIRM_TEXT, setProjectBridge, useBridge } from '../features/bridge/store';
import { OverrideFields, tokensProblem, type Overrides, type Settings } from '../features/settings/SettingsFields';
import { Badge, Button, Checkbox, ErrorText, Field, Section, Select, Stack, TextInput } from '../ui';
import { confirmAction } from '../ui/confirm';
import { renameProject } from './ProjectTabs';
import { useDashboard, type ViewParams } from './store';

function path(id: string) {
  return { params: { path: { project_id: id } } };
}

function replace(project: Project) {
  useDashboard.setState((s) => ({ projects: s.projects.map((p) => (p.id === project.id ? project : p)) }));
}

export function bindingText(project: Project): string {
  const b = project.runtime_binding;
  if (b.status === 'provisioning') return `Setting up: ${b.detail || 'working'}`;
  if (b.status === 'failed') return `Setting up failed: ${b.detail}. It is tried again at the next start.`;
  if (b.target && b.mode === 'adopted')
    return `${b.target}: an existing terok project, adopted. The dashboard never deletes it.`;
  if (b.target) return `${b.target}: created by the dashboard for this project, deleted with it.`;
  return 'Created automatically when the first agent starts, with an empty repository of its own.';
}

function TerokBinding({ project }: { project: Project }) {
  const [targets, setTargets] = useState<{ name: string; owned: boolean }[]>([]);
  const [choice, setChoice] = useState('');
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    void unwrap(api.GET('/api/projects/{project_id}/binding-targets', path(project.id)))
      .then(setTargets)
      .catch(setError);
  }, [project.id]);
  const bind = async (target: string | null) => {
    setError(null);
    setBusy(true);
    try {
      let result = await unwrap(
        api.POST('/api/projects/{project_id}/binding', { ...path(project.id), body: { target } }),
      );
      if (result.needs_confirmation) {
        const ok = await confirmAction({
          title: `Adopt terok project ${target}?`,
          body: result.text,
          confirmLabel: 'Adopt',
        });
        if (!ok) return;
        result = await unwrap(
          api.POST('/api/projects/{project_id}/binding', {
            ...path(project.id),
            body: { target, confirm: true },
          }),
        );
      }
      if (result.project) replace(result.project);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };
  const b = project.runtime_binding;
  return (
    <Section title="terok project">
      <Stack gap={2}>
        <div className="ad-project__binding" data-testid="project-binding">
          <Badge tone={b.status === 'failed' ? 'danger' : b.status === 'ready' ? 'success' : 'neutral'}>
            {b.status === 'none' ? 'automatic' : b.status}
          </Badge>{' '}
          {bindingText(project)}
        </div>
        <Field
          label="Adopt an existing terok project instead"
          hint="For agents that should work in that project's repository and push through its gate. Adding the shared folder mount to it is confirmed first."
        >
          {(id) => (
            <Select
              id={id}
              value={choice}
              onChange={(e) => setChoice(e.target.value)}
              options={[
                { value: '', label: targets.length ? '—' : 'no other terok projects' },
                ...targets.map((t) => ({ value: t.name, label: t.name })),
              ]}
            />
          )}
        </Field>
        <div className="ad-row">
          <Button size="sm" disabled={!choice || busy || choice === b.target} onClick={() => void bind(choice)}>
            Adopt
          </Button>
          {b.mode === 'adopted' && (
            <Button size="sm" disabled={busy} onClick={() => void bind(null)}>
              Use a project the dashboard creates
            </Button>
          )}
        </div>
        <ErrorText error={error} />
      </Stack>
    </Section>
  );
}

/** The compute bridge (PLAN.md 7.2, WP-E2): the project's mounts and the targets new agents get. */
function BridgeSettings({ project }: { project: Project }) {
  const targets = useBridge((s) => s.targets);
  const loadTargets = useBridge((s) => s.loadTargets);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  useEffect(() => {
    loadTargets().catch(setError);
  }, [loadTargets]);
  if (!targets?.available) return null;
  const b = project.runtime_binding;
  const adopted = b.mode === 'adopted';

  const setMounts = async (on: boolean) => {
    const ok = await confirmAction(
      on
        ? {
            title: 'Set up the bridge for this project?',
            body: `${SETUP_CONFIRM_TEXT} Running agents are recreated when they next start.`,
            confirmLabel: 'Set up the bridge',
          }
        : {
            title: 'Remove the bridge from this project?',
            body: 'The bridge mounts are removed from the terok project. Existing containers keep them until they are recreated, at their next start.',
            confirmLabel: 'Remove',
            danger: true,
          },
    );
    if (!ok) return;
    setBusy(true);
    setError(null);
    try {
      setNote((await setProjectBridge(project.id, on)).detail);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };
  const setDefaults = async (name: string, on: boolean) => {
    setError(null);
    const current = project.bridge_targets;
    const next = on ? [...current, name].sort() : current.filter((t) => t !== name);
    try {
      replace(
        await unwrap(api.PATCH('/api/projects/{project_id}', { ...path(project.id), body: { bridge_targets: next } })),
      );
    } catch (err) {
      setError(err);
    }
  };

  return (
    <Section title="Compute bridge">
      <Stack gap={2}>
        {adopted ? (
          <span className="ad-muted">
            This terok project was not created by the dashboard, so the dashboard does not change its mounts; the
            Bridge fold-out of an agent shows what to add by hand.
          </span>
        ) : (
          <Checkbox
            label="Bridge mounts in this project (every agent can use an open bridge)"
            checked={b.bridge}
            disabled={busy}
            onChange={(on) => void setMounts(on)}
          />
        )}
        {note && <span className="ad-muted">{note}</span>}
        {targets.targets.length > 0 && (
          <Field label="Open for new agents" hint="New agents of this project start with these targets ticked, also when made from a preset.">
            {() => (
              <div>
                {targets.targets.map((name) => (
                  <Checkbox
                    key={name}
                    label={name}
                    checked={project.bridge_targets.includes(name)}
                    onChange={(on) => void setDefaults(name, on)}
                  />
                ))}
              </div>
            )}
          </Field>
        )}
        <ErrorText error={error} />
      </Stack>
    </Section>
  );
}

/** The project's own values for the dashboard-wide settings. */
function Overriding({ project }: { project: Project }) {
  const [general, setGeneral] = useState<Settings | null>(null);
  const [value, setValue] = useState<Overrides>(project.settings);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    void unwrap(api.GET('/api/settings')).then(setGeneral, setError);
  }, []);
  const save = async (settings: Overrides) => {
    const problem = tokensProblem(settings.autocompact_tokens);
    setError(problem);
    if (problem) return;
    setValue(settings);
    try {
      replace(await unwrap(api.PATCH('/api/projects/{project_id}', { ...path(project.id), body: { settings } })));
    } catch (err) {
      setError(err);
    }
  };
  return (
    <Section title="Agents">
      <Stack gap={2}>
        {general && <OverrideFields value={value} general={general} onChange={(v) => void save(v)} />}
        <ErrorText error={error} />
      </Stack>
    </Section>
  );
}

export function ProjectSettings({ params, close }: { params: ViewParams; close: () => void }) {
  const project = useDashboard((s) => s.projects.find((p) => p.id === (params.project ?? s.projectId)));
  const runtimes = useDashboard((s) => s.runtimes);
  const count = useDashboard((s) => s.projects.length);
  const [name, setName] = useState(project?.name ?? '');
  const [error, setError] = useState<unknown>(null);
  useEffect(() => setName(project?.name ?? ''), [project?.name]);
  if (!project) return null;

  const setRuntime = async (runtime: string) => {
    setError(null);
    try {
      replace(await unwrap(api.PATCH('/api/projects/{project_id}', { ...path(project.id), body: { runtime } })));
      await useDashboard.getState().loadNetwork();
    } catch (err) {
      setError(err);
    }
  };
  const remove = async () => {
    setError(null);
    try {
      const preview = await unwrap(api.GET('/api/projects/{project_id}/delete-preview', path(project.id)));
      const parts = [
        `This stops and deletes its ${preview.agents} agent${preview.agents === 1 ? '' : 's'} and everything on its canvas, with their messages and transcripts.`,
      ];
      if (preview.runtime_cleanup) parts.push(`It also deletes ${preview.runtime_cleanup}.`);
      const ok = await confirmAction({
        title: `Delete project ${project.name}?`,
        body: parts.join(' '),
        confirmLabel: 'Delete project',
        danger: true,
      });
      if (!ok) return;
      close();
      await unwrap(api.DELETE('/api/projects/{project_id}', path(project.id)));
      const store = useDashboard.getState();
      const rest = store.projects.filter((p) => p.id !== project.id);
      useDashboard.setState({ projects: rest });
      if (store.projectId === project.id && rest[0]) await store.setProject(rest[0].id);
    } catch (err) {
      setError(err);
    }
  };
  const commitName = () => {
    const value = name.trim();
    if (value && value !== project.name) void renameProject(project.id, value).catch(setError);
  };

  return (
    <Stack>
      <Field label="Name">
        {(id) => (
          <TextInput
            id={id}
            value={name}
            maxLength={80}
            onChange={(e) => setName(e.target.value)}
            onBlur={commitName}
            onKeyDown={(e) => e.key === 'Enter' && commitName()}
          />
        )}
      </Field>
      <Field
        label="Runtime of the project's agents"
        hint="The fake runtime gives scripted replies, for trying things out. Agents that already have a task keep theirs."
      >
        {(id) => (
          <Select
            id={id}
            value={project.runtime ?? ''}
            onChange={(e) => void setRuntime(e.target.value)}
            options={[
              { value: '', label: `Default (${project.effective_runtime})` },
              ...runtimes.map((r) => ({ value: r.name, label: r.available ? r.label : `${r.label} (unavailable)` })),
            ]}
          />
        )}
      </Field>
      {project.effective_runtime === 'terok' && <TerokBinding project={project} />}
      {project.effective_runtime === 'terok' && <BridgeSettings project={project} />}
      <Overriding key={`settings-${project.id}`} project={project} />
      <BackupSection key={project.id} projectId={project.id} />
      <Section title="Delete">
        <Stack gap={2}>
          <Button variant="danger" size="sm" disabled={count <= 1} onClick={() => void remove()}>
            Delete project
          </Button>
          {count <= 1 && <span className="ad-muted">The last project cannot be deleted.</span>}
        </Stack>
      </Section>
      <ErrorText error={error} />
    </Stack>
  );
}
