import { Settings } from 'lucide-react';
import { useEffect, useState } from 'react';
import { api, unwrap } from '../../api/client';
import { isAgent, type Schemas } from '../../api/types';
import { registerView } from '../../app/registry';
import { onEvent, useDashboard } from '../../app/store';
import { Button, Checkbox, ErrorText, Field, Select, Stack, TextInput, Topic } from '../../ui';
import { loadModels } from '../models/catalogue';
import { BackupSection } from '../backup/BackupSection';
import { ScopeBridges } from '../bridge/ScopeBridges';
import { GeneralSettings } from '../settings/GeneralSettings';
import { ClaudeApiSettings } from '../claude-api/ClaudeApiSettings';
import { ForgeTokens } from '../repos/ForgeTokens';
import { CliConfigEditor } from '../settings/CliConfigEditor';

/** OpenCode with a provider of terok's (key in terok's vault, `terok auth <id>`). */
const OPENCODE_PROVIDERS = ['blablador', 'kisski', 'openrouter', 'opper'] as const;
type SignInProvider = 'claude' | 'codex' | 'opencode' | (typeof OPENCODE_PROVIDERS)[number];

function supportsTerokSignIn(provider: string): provider is SignInProvider {
  return ['claude', 'codex', 'opencode', ...OPENCODE_PROVIDERS].includes(provider);
}

function Providers() {
  const [providers, setProviders] = useState<Schemas['Provider'][] | null>(null);
  const [picked, setProviderId] = useState<string | null>(null);
  const [standard, setStandard] = useState('claude');
  const [adding, setAdding] = useState(false);
  const [id, setId] = useState('');
  const [name, setName] = useState('');
  const [error, setError] = useState<unknown>(null);
  const [saving, setSaving] = useState(false);
  const project = useDashboard((state) => state.projects.find((item) => item.id === state.projectId));
  const terokAvailable = useDashboard((state) => state.runtimes.some((runtime) => runtime.name === 'terok' && runtime.available));
  // Until one is picked: the provider new agents of this project get.
  const providerId = picked ?? project?.settings.agent_cli ?? standard;
  const nodes = useDashboard((state) => state.nodes);
  const selectedNode = useDashboard((state) => state.selectedId);
  const projectBound = project?.effective_runtime === 'terok' && project.runtime_binding.status === 'ready';
  const [scope, setScope] = useState<'project' | 'host'>('project');
  const [authPending, setAuthPending] = useState(false);
  const [authStatus, setAuthStatus] = useState('');
  const [authError, setAuthError] = useState<unknown>(null);
  const [openCodeAgent, setOpenCodeAgent] = useState('');
  const [editingConfig, setEditingConfig] = useState(false);
  const tasks = Object.values(nodes).filter(isAgent).filter((agent) =>
    agent.project === project?.id && agent.runtime === 'terok' && agent.runtime_ref &&
    ['idle', 'working', 'waiting', 'blocked', 'error'].includes(agent.state),
  );
  const loginAgent = tasks.find((agent) => agent.id === openCodeAgent)
    ?? tasks.find((agent) => agent.id === selectedNode)
    ?? tasks.find((agent) => agent.agent_cli === 'opencode')
    ?? tasks[0];
  const canSignIn = terokAvailable && supportsTerokSignIn(providerId);
  const usesTask = providerId === 'opencode';

  useEffect(() => {
    void unwrap(api.GET('/api/providers')).then(setProviders, setError);
    void unwrap(api.GET('/api/settings')).then((s) => setStandard(s.agent_cli ?? 'claude'), () => undefined);
  }, []);

  const add = async () => {
    setSaving(true);
    setError(null);
    try {
      const provider = await unwrap(api.POST('/api/providers', { body: { id: id.trim(), name: name.trim() } }));
      setProviders((current) => [...(current ?? []), provider]);
      setProviderId(provider.id);
      setAdding(false);
      setAuthStatus('');
      setAuthError(null);
      setId('');
      setName('');
      void loadModels(true).catch(() => undefined);
    } catch (err) {
      setError(err);
    } finally {
      setSaving(false);
    }
  };

  const signIn = async (provider: SignInProvider) => {
    setAuthPending(true);
    setAuthStatus('');
    setAuthError(null);
    try {
      await unwrap(api.POST('/api/runtimes/terok/auth/{provider}', {
        params: { path: { provider } },
        body: provider === 'opencode'
          ? { project_id: project?.id, agent_id: loginAgent?.id }
          : { project_id: scope === 'project' && projectBound ? project.id : null },
      }));
      setAuthStatus('Sign-in terminal opened. Follow the prompts there.');
    } catch (err) {
      setAuthError(err);
    } finally {
      setAuthPending(false);
    }
  };

  return (
    <Topic title="LLM Providers">
      <details>
        <summary>Provider setup guide</summary>
        <ul>
          <li><strong>Claude Code and Codex.</strong> Select the provider and use <strong>Sign in</strong> to authenticate through Terok. Check the account in the sign-in flow, then restart the agent session. The model picker can include models that the signed-in account cannot use.</li>
          <li><strong>Claude API.</strong> Save an Anthropic API key here, then select Claude API for a new Terok task so the task gets its vault route.</li>
          <li><strong>OpenCode.</strong> Start a Terok agent and use its task to open the sign-in terminal. Credential scope follows the task’s Terok mounts.</li>
          <li><strong>Helmholtz Blablador, KISSKI, OpenRouter and Opper.</strong> OpenCode with that provider. <strong>Sign in</strong> opens <code>terok auth &lt;provider&gt;</code>, where you paste the provider’s API key; it stays in Terok’s vault. Tasks created afterwards get it. The model list comes from the provider at the first start.</li>
          <li><strong>Custom provider.</strong> Install and configure its ACP adapter and credentials in Terok first. <strong>Add provider</strong> registers a name in the picker. It expects <code>terok-&lt;id&gt;-acp</code> on the task’s <code>PATH</code>. Custom providers have no sign-in or API-key form here.</li>
        </ul>
      </details>
      <Field label="Provider">
        {(fieldId) => (
          <Select id={fieldId} value={providerId} disabled={!providers || authPending}
            options={(providers ?? []).map((provider) => ({ value: provider.id, label: provider.name }))}
            onChange={(event) => {
              setProviderId(event.target.value);
              setAuthStatus('');
              setAuthError(null);
            }}
          />
        )}
      </Field>
      {providerId === 'claude-api' && (
        <ClaudeApiSettings key={projectBound ? project.id : 'shared'} projectId={projectBound ? project.id : undefined} />
      )}
      {canSignIn && !usesTask && (
        <Field label="Sign-in scope">
          {(fieldId) => (
            <Select id={fieldId} value={projectBound ? scope : 'host'} onChange={(event) => setScope(event.target.value === 'project' ? 'project' : 'host')}
              options={[
                ...(projectBound ? [{ value: 'project', label: project.name }] : []),
                { value: 'host', label: 'Shared host credentials' },
              ]}
            />
          )}
        </Field>
      )}
      {canSignIn && usesTask && (
        <Field label="Task for sign-in" hint="This task opens the terminal. Credential scope follows its Terok mounts.">
          {(fieldId) => (
            <Select id={fieldId} value={loginAgent?.id ?? ''} disabled={!loginAgent}
              onChange={(event) => setOpenCodeAgent(event.target.value)}
              options={tasks.length ? tasks.map((agent) => ({ value: agent.id, label: agent.name }))
                : [{ value: '', label: 'Start a Terok agent in this project' }]}
            />
          )}
        </Field>
      )}
      <div className="ad-row">
        {canSignIn && (
          <Button size="sm" disabled={authPending || (usesTask && !loginAgent)} onClick={() => void signIn(providerId)}>
            Sign in
          </Button>
        )}
        {providerId === 'opencode' && (
          <Button size="sm" onClick={() => setEditingConfig(true)} title="Providers, models and keys of OpenCode in every task">
            Edit opencode.json
          </Button>
        )}
        {!adding && <Button size="sm" disabled={!providers || authPending} onClick={() => setAdding(true)}>Add custom provider</Button>}
      </div>
      {editingConfig && <CliConfigEditor cli="opencode" onClose={() => setEditingConfig(false)} />}
      {authStatus && <p role="status">{authStatus}</p>}
      <ErrorText error={authError} />
      {adding && <form className="ad-settings" onSubmit={(event) => {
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
          <Button type="submit" variant="primary" disabled={!providers || !id.trim() || !name.trim() || saving}>
            Add provider
          </Button>
          <Button type="button" disabled={saving} onClick={() => {
            setAdding(false);
            setError(null);
          }}>Cancel</Button>
        </div>
      </form>}
      <ErrorText error={error} />
    </Topic>
  );
}

type UpdateStatus = Schemas['UpdateStatus'];

/** Claude Code, Codex and the others inside the containers of the dashboard's terok projects. */
function AgentPrograms() {
  const available = useDashboard((state) => state.runtimes.some((runtime) => runtime.name === 'terok' && runtime.available));
  const [status, setStatus] = useState<UpdateStatus | null>(null);
  const [move, setMove] = useState(false);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    if (!available) return;
    void unwrap(api.GET('/api/runtimes/terok/update')).then(setStatus, setError);
    const off = onEvent('terok.update', (event) => setStatus(event.data as UpdateStatus));
    return () => void off();
  }, [available]);
  if (!available) return null;
  const running = status?.state === 'running';
  const update = async () => {
    setError(null);
    try {
      setStatus(await unwrap(api.POST('/api/runtimes/terok/update', { body: { move } })));
    } catch (err) {
      setError(err);
    }
  };
  return (
    <Topic title="Agent programs">
      <p>
        Builds the container images of all projects with the newest Claude Code, Codex and other agent programs. New agents use them;
        this takes several minutes, and agents go on working meanwhile.
      </p>
      <Checkbox
        label="Existing agents too, at their next start. They get a fresh container: /workspace and the chat stay, and the agent's own files elsewhere are copied into its workspace. Packages an agent installed are lost."
        checked={move}
        disabled={running}
        onChange={setMove}
      />
      <div className="ad-row">
        <Button size="sm" disabled={running} onClick={() => void update()}>
          {running ? 'Updating…' : 'Update agent programs'}
        </Button>
      </div>
      {running && <p role="status">{status.detail}</p>}
      {status?.state === 'done' && (
        <p role="status">
          Updated: {status.projects.join(', ')}.
          {status.moved > 0 && ` ${status.moved} existing agent${status.moved === 1 ? '' : 's'} move${status.moved === 1 ? 's' : ''} to it at the next start.`}
        </p>
      )}
      {status?.state === 'failed' && <ErrorText error={status.detail} />}
      <ErrorText error={error} />
    </Topic>
  );
}

export function DashboardSettings() {
  return (
    <Stack>
      <GeneralSettings />
      <Topic title="Bridges">
        <ScopeBridges scope="dashboard" kind="dashboard" />
      </Topic>
      <Providers />
      <AgentPrograms />
      <ForgeTokens />
      <BackupSection />
    </Stack>
  );
}

registerView({
  id: 'dashboard-settings',
  title: 'Dashboard settings',
  placement: 'drawer',
  zone: 'end',
  icon: Settings,
  order: 10,
  component: DashboardSettings,
});
