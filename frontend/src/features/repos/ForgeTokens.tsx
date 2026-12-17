/**
 * Forge tokens: named tokens per forge host, which one each repo uses, and as whom. A repo
 * uses its own token, else the host's default token, else what the machine has (environment,
 * GitHub CLI). In the Repos view for the project's repos; in the dashboard settings for all.
 */
import { useCallback, useEffect, useState } from 'react';
import { api, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';
import './forge-tokens.css';
import { Badge, Button, Checkbox, ErrorText, Field, Row, Select, Stack, TextInput, Topic } from '../../ui';

type Status = Schemas['ForgeStatus'];
type Token = Schemas['ForgeTokenInfo'];

const DEFAULT = '';

function useRun(onChange: (next: Status) => void) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const run = async (call: () => Promise<Status | void>) => {
    setBusy(true);
    setError(null);
    try {
      const next = await call();
      if (next) onChange(next);
      return true;
    } catch (err) {
      setError(err);
      return false;
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, run };
}

function whom(source: string | null | undefined, login: string | null | undefined): string {
  if (!source) return 'no token';
  return login ? `${source}, as ${login}` : source;
}

function TokenRow({ token, onChange, refresh }: { token: Token; onChange: (s: Status) => void; refresh: () => void }) {
  const { busy, error, run } = useRun(onChange);
  const [replacing, setReplacing] = useState(false);
  const [secret, setSecret] = useState('');
  const patch = (body: Schemas['ForgeTokenPatch']) =>
    unwrap(api.PATCH('/api/forge-tokens/{token_id}', { params: { path: { token_id: token.id } }, body }));
  return (
    <li aria-label={`Token ${token.label}`}>
      <Row>
        <strong>{token.label}</strong>
        {token.default && <Badge tone="accent" title="Used by the host's repos without a token of their own">host default</Badge>}
        <span className="ad-muted">{token.login ? `as ${token.login}` : 'login unknown'}</span>
        {!token.default && (
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => void run(() => patch({ default: true }))}>
            Make default
          </Button>
        )}
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => setReplacing((r) => !r)}>
          Replace secret
        </Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => void run(async () => {
          const next = await unwrap(api.DELETE('/api/forge-tokens/{token_id}', { params: { path: { token_id: token.id } } }));
          refresh();
          return next;
        })}>
          Remove
        </Button>
      </Row>
      {token.problem && <p role="alert"><Badge tone="warning">Warning</Badge> {token.problem}</p>}
      {replacing && (
        <form aria-label={`New secret for ${token.label}`} onSubmit={(event) => {
          event.preventDefault();
          if (secret.trim())
            void run(() => patch({ token: secret.trim() })).then((ok) => {
              if (ok) {
                setSecret('');
                setReplacing(false);
              }
            });
        }}>
          <Row>
            <TextInput aria-label="New secret" type="password" autoComplete="off" spellCheck={false}
              value={secret} onChange={(event) => setSecret(event.target.value)} />
            <Button size="sm" type="submit" variant="primary" disabled={busy || !secret.trim()}>Save</Button>
          </Row>
        </form>
      )}
      <ErrorText error={error} />
    </li>
  );
}

function AddToken({ status, onChange, refresh }: { status: Status; onChange: (s: Status) => void; refresh: () => void }) {
  const { busy, error, run } = useRun(onChange);
  const [label, setLabel] = useState('');
  const [secret, setSecret] = useState('');
  const [isDefault, setDefault] = useState(status.tokens.length === 0);
  const [repos, setRepos] = useState<string[]>([]);
  return (
    <form className="ad-settings" aria-label={`New token for ${status.host}`} onSubmit={(event) => {
      event.preventDefault();
      if (busy || !label.trim() || !secret.trim()) return;
      void run(() => unwrap(api.POST('/api/forges/{host}/tokens', {
        params: { path: { host: status.host } },
        body: { label: label.trim(), token: secret.trim(), default: isDefault, repos },
      }))).then((ok) => {
        if (!ok) return;
        setLabel('');
        setSecret('');
        setRepos([]);
        setDefault(false);
        if (repos.length) refresh();
      });
    }}>
      <Field label="Name">
        {(id) => <TextInput id={id} value={label} placeholder="e.g. bot, my account" onChange={(e) => setLabel(e.target.value)} />}
      </Field>
      <Field label="Secret">
        {(id) => (
          <TextInput id={id} type="password" autoComplete="off" spellCheck={false} placeholder="Personal access token"
            value={secret} onChange={(e) => setSecret(e.target.value)} />
        )}
      </Field>
      <Checkbox label="Default for this host (repos without a token of their own)" checked={isDefault} onChange={setDefault} />
      {status.access.length > 0 && (
        <div role="group" aria-label="Use it for">
          <span className="ad-muted">Use it for these repos:</span>
          {status.access.map((a) => (
            <Checkbox key={a.repo_id} label={a.name} checked={repos.includes(a.repo_id)}
              onChange={(on) => setRepos((all) => (on ? [...all, a.repo_id] : all.filter((r) => r !== a.repo_id)))} />
          ))}
        </div>
      )}
      <Row>
        <Button type="submit" variant="primary" disabled={busy || !label.trim() || !secret.trim()}>Add token</Button>
      </Row>
      <ErrorText error={error} />
    </form>
  );
}

function RepoTokens({ status, refresh }: { status: Status; refresh: () => void }) {
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  if (status.access.length === 0) return null;
  const options = [
    { value: DEFAULT, label: status.tokens.some((t) => t.default) ? 'Host default' : 'What the machine has' },
    ...status.tokens.map((t) => ({ value: t.id, label: t.label })),
  ];
  return (
    <div>
      <strong>Repos</strong>
      <ul className="forge-list" aria-label={`Repos on ${status.host}`}>
        {status.access.map((a) => (
          <li key={a.repo_id}>
            <Row>
              <span>{a.name}</span>
              <Select aria-label={`Token for ${a.name}`} options={options} value={a.token ?? DEFAULT} disabled={busy}
                onChange={(event) => {
                  setBusy(true);
                  setError(null);
                  unwrap(api.PATCH('/api/repos/{repo_id}', {
                    params: { path: { repo_id: a.repo_id } },
                    body: { forge_token: event.target.value || null },
                  })).then(refresh, setError).finally(() => setBusy(false));
                }} />
              <span className="ad-muted">uses {whom(a.source, a.login)}</span>
            </Row>
          </li>
        ))}
      </ul>
      <ErrorText error={error} />
    </div>
  );
}

function ForgeHost({ status, onChange, refresh }: { status: Status; onChange: (next: Status) => void; refresh: () => void }) {
  const [adding, setAdding] = useState(false);
  return (
    <section className="ad-settings" aria-label={`Tokens for ${status.host}`}>
      <Row>
        <strong>{status.host}</strong>
        <span className="ad-muted">{status.kind === 'gitlab' ? 'GitLab' : 'GitHub'}</span>
      </Row>
      {status.tokens.length > 0 ? (
        <ul className="forge-list">
          {status.tokens.map((t) => <TokenRow key={t.id} token={t} onChange={onChange} refresh={refresh} />)}
        </ul>
      ) : (
        <span className="ad-muted">No token entered for this host.</span>
      )}
      <p role="note" className="ad-muted">
        Without a dashboard token: {whom(status.fallback_source, status.fallback_login)}.
      </p>
      {!status.tokens.some((t) => t.default) && status.problem && status.access.length > 0 && (
        <p role="alert"><Badge tone="warning">Warning</Badge> {status.problem}</p>
      )}
      <RepoTokens status={status} refresh={refresh} />
      {adding ? (
        <AddToken status={status} onChange={(next) => { onChange(next); setAdding(false); }} refresh={refresh} />
      ) : (
        <Row><Button size="sm" onClick={() => setAdding(true)}>Add token</Button></Row>
      )}
    </section>
  );
}

/** The forge hosts of ``project``'s repos (all repos without one), their tokens and what each repo uses. */
export function ForgeAccess({ project }: { project?: string }) {
  const [hosts, setHosts] = useState<Status[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const load = useCallback(() => {
    void unwrap(api.GET('/api/forges', { params: { query: project ? { project } : {} } })).then(setHosts, setError);
  }, [project]);
  useEffect(load, [load]);
  // A change answers for one host with all its repos; in a project's view keep only the project's.
  const replace = (next: Status) =>
    setHosts((all) => (all ?? []).map((s) => {
      if (s.host !== next.host) return s;
      if (!project) return next;
      const mine = new Set(s.access.map((a) => a.repo_id));
      return { ...next, access: next.access.filter((a) => mine.has(a.repo_id)), repos: s.repos };
    }));
  return (
    <Stack gap={2}>
      <span className="ad-muted">
        The host reads CI, opens merge or pull requests and pushes with these tokens. A repo uses its own token, else
        its host&apos;s default, else what this machine has. Tokens stay in the dashboard&apos;s own state, never in a
        backup or an agent&apos;s folder, and are never shown again. GitLab merge requests need Merge request write on
        the project they are opened in.
      </span>
      {hosts?.length === 0 && <span className="ad-muted">No repo is on a forge yet.</span>}
      {hosts?.map((status) => <ForgeHost key={status.host} status={status} onChange={replace} refresh={load} />)}
      <ErrorText error={error} />
    </Stack>
  );
}

/** Dashboard settings: every forge host and token. */
export function ForgeTokens() {
  return (
    <Topic title="Forge tokens">
      <ForgeAccess />
    </Topic>
  );
}
