/** Dashboard settings: one line per provider with what it needs before agents can use it. */
import { useEffect, useState, type ReactNode } from 'react';
import { api, unwrap } from '../../api/client';
import { isAgent, type Schemas } from '../../api/types';
import { useDashboard } from '../../app/store';
import { Button, ErrorText, Field, Section, Select, Stack, TextInput } from '../../ui';
import { ClaudeApiSettings } from '../claude-api/ClaudeApiSettings';
import { loadModels } from '../models/catalogue';
import { CliConfigEditor } from './CliConfigEditor';

type Provider = Schemas['Provider'];

/** OpenCode with a provider of terok's (key in terok's vault, `terok auth <id>`). */
const OPENCODE_PROVIDERS = ['blablador', 'kisski', 'openrouter', 'opper'] as const;
type SignInProvider = 'claude' | 'codex' | 'opencode' | (typeof OPENCODE_PROVIDERS)[number];

const inOpenCode = (id: string) => (OPENCODE_PROVIDERS as readonly string[]).includes(id);

function supportsTerokSignIn(id: string): id is SignInProvider {
  return ['claude', 'codex', 'opencode'].includes(id) || inOpenCode(id);
}

function useBoundProject() {
  const project = useDashboard((state) => state.projects.find((item) => item.id === state.projectId));
  const bound = project?.effective_runtime === 'terok' && project.runtime_binding.status === 'ready';
  return { project, bound: bound ? project : undefined };
}

function SignIn({ provider }: { provider: SignInProvider }) {
  const { project, bound } = useBoundProject();
  const nodes = useDashboard((state) => state.nodes);
  const selectedNode = useDashboard((state) => state.selectedId);
  const [scope, setScope] = useState<'project' | 'host'>('project');
  const [pickedTask, setPickedTask] = useState('');
  const [pending, setPending] = useState(false);
  const [status, setStatus] = useState('');
  const [error, setError] = useState<unknown>(null);
  const usesTask = provider === 'opencode';
  const tasks = Object.values(nodes).filter(isAgent).filter((agent) =>
    agent.project === project?.id && agent.runtime === 'terok' && agent.runtime_ref &&
    ['idle', 'working', 'waiting', 'blocked', 'error'].includes(agent.state),
  );
  const task = tasks.find((agent) => agent.id === pickedTask)
    ?? tasks.find((agent) => agent.id === selectedNode)
    ?? tasks.find((agent) => agent.agent_cli === 'opencode')
    ?? tasks[0];

  const signIn = async () => {
    setPending(true);
    setStatus('');
    setError(null);
    try {
      await unwrap(api.POST('/api/runtimes/terok/auth/{provider}', {
        params: { path: { provider } },
        body: usesTask
          ? { project_id: project?.id, agent_id: task?.id }
          : { project_id: scope === 'project' && bound ? bound.id : null },
      }));
      setStatus('Sign-in terminal opened. Follow the prompts there.');
    } catch (err) {
      setError(err);
    } finally {
      setPending(false);
    }
  };

  return (
    <>
      {usesTask ? (
        <Field label="Task for sign-in" hint="This task opens the terminal. Credential scope follows its Terok mounts.">
          {(id) => (
            <Select id={id} value={task?.id ?? ''} disabled={!task} onChange={(event) => setPickedTask(event.target.value)}
              options={tasks.length ? tasks.map((agent) => ({ value: agent.id, label: agent.name }))
                : [{ value: '', label: 'Start a Terok agent in this project' }]}
            />
          )}
        </Field>
      ) : (
        <Field label="Sign-in scope">
          {(id) => (
            <Select id={id} value={bound ? scope : 'host'} onChange={(event) => setScope(event.target.value === 'project' ? 'project' : 'host')}
              options={[
                ...(bound ? [{ value: 'project', label: bound.name }] : []),
                { value: 'host', label: 'Shared host credentials' },
              ]}
            />
          )}
        </Field>
      )}
      <div className="ad-row">
        <Button size="sm" disabled={pending || (usesTask && !task)} onClick={() => void signIn()}>Sign in</Button>
      </div>
      {status && <p role="status">{status}</p>}
      <ErrorText error={error} />
    </>
  );
}

function guide(id: string): ReactNode {
  if (id === 'claude' || id === 'codex')
    return 'Check the account in the sign-in terminal, then restart the agents. The model list can include models that the account cannot use.';
  if (id === 'opencode') return 'The sign-in runs in a started Terok agent.';
  if (inOpenCode(id))
    return 'OpenCode with this provider. Paste its API key into the sign-in terminal; it stays in Terok’s vault. Agents created afterwards get it.';
  if (id === 'claude-api') return null; // its form explains itself
  return <>Has no sign-in here: set up its adapter <code>terok-{id}-acp</code> and its credentials in Terok.</>;
}

function ProviderLine({ provider }: { provider: Provider }) {
  const terok = useDashboard((state) => state.runtimes.some((runtime) => runtime.name === 'terok' && runtime.available));
  const { bound } = useBoundProject();
  const [open, setOpen] = useState(false);
  const [editingConfig, setEditingConfig] = useState(false);
  const { id, name } = provider;
  const text = guide(id);
  return (
    <details open={open} onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>{name}</summary>
      {open && (
        <Stack gap={2}>
          {text && <p className="ad-muted">{text}</p>}
          {id === 'claude-api' && <ClaudeApiSettings key={bound?.id ?? 'shared'} projectId={bound?.id} />}
          {terok && supportsTerokSignIn(id) && <SignIn provider={id} />}
          {id === 'opencode' && (
            <div className="ad-row">
              <Button size="sm" onClick={() => setEditingConfig(true)} title="Providers, models and keys of OpenCode in every task">
                Edit opencode.json
              </Button>
            </div>
          )}
          {editingConfig && <CliConfigEditor cli="opencode" onClose={() => setEditingConfig(false)} />}
        </Stack>
      )}
    </details>
  );
}

function AddProvider({ onAdded }: { onAdded: (provider: Provider) => void }) {
  const [adding, setAdding] = useState(false);
  const [id, setId] = useState('');
  const [name, setName] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const add = async () => {
    setSaving(true);
    setError(null);
    try {
      onAdded(await unwrap(api.POST('/api/providers', { body: { id: id.trim(), name: name.trim() } })));
      setAdding(false);
      setId('');
      setName('');
      void loadModels(true).catch(() => undefined);
    } catch (err) {
      setError(err);
    } finally {
      setSaving(false);
    }
  };
  if (!adding)
    return (
      <div className="ad-row">
        <Button size="sm" onClick={() => setAdding(true)}>Add custom provider</Button>
      </div>
    );
  return (
    <form className="ad-settings" onSubmit={(event) => {
      event.preventDefault();
      if (!saving) void add();
    }}>
      <p>Register an adapter that already works inside the Terok task.</p>
      <Field label="Provider ID" hint="Install terok-<id>-acp in the agent image before using a custom provider.">
        {(fieldId) => <TextInput id={fieldId} required pattern="[a-z][a-z0-9\-]{0,62}" value={id} onChange={(event) => setId(event.target.value)} />}
      </Field>
      <Field label="Display name">
        {(fieldId) => <TextInput id={fieldId} required maxLength={80} value={name} onChange={(event) => setName(event.target.value)} />}
      </Field>
      <div className="ad-row">
        <Button type="submit" variant="primary" disabled={!id.trim() || !name.trim() || saving}>Add provider</Button>
        <Button type="button" disabled={saving} onClick={() => {
          setAdding(false);
          setError(null);
        }}>Cancel</Button>
      </div>
      <ErrorText error={error} />
    </form>
  );
}

export function ProviderSetup() {
  const [providers, setProviders] = useState<Provider[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    void unwrap(api.GET('/api/providers')).then(setProviders, setError);
  }, []);
  return (
    <Section title="Sign-in and API keys">
      {providers?.map((provider) => <ProviderLine key={provider.id} provider={provider} />)}
      {providers && <AddProvider onAdded={(provider) => setProviders((now) => [...(now ?? []), provider])} />}
      <ErrorText error={error} />
    </Section>
  );
}
