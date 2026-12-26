/**
 * Dashboard settings → Forge accounts: per forge host the default account, the accounts there are
 * (stored tokens and logins of this machine) and the account of each repo.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { api, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';
import { Badge, Button, confirmAction, ErrorText, Field, Row, Select, Stack, TextInput, Topic } from '../../ui';
import { accountBody, accountOptions, accountValue, DEFAULT, NEW, reloadAccounts, tokenLabel } from './accounts';
import { AccountPicker } from './AccountPicker';
import './forge-accounts.css';

type Status = Schemas['ForgeStatus'];
type Token = Schemas['ForgeTokenInfo'];
type Access = Schemas['RepoAccess'];

type Run = (call: () => Promise<unknown>) => Promise<boolean>;

/** Runs a change, then shows the host's new status: the answer when it is one, else read again. */
function useRun(refresh: () => Promise<void>, show: (next: Status) => void): { busy: boolean; error: unknown; run: Run } {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const run: Run = async (call) => {
    setBusy(true);
    setError(null);
    try {
      const answer = await call();
      reloadAccounts();
      if (answer && typeof answer === 'object' && 'access' in answer) show(answer as Status);
      else await refresh();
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

const defaultValue = (s: Status): string =>
  accountValue({ token: s.tokens.find((t) => t.default)?.id, account: s.default_account });

function DefaultAccount({ status, busy, run }: { status: Status; busy: boolean; run: Run }) {
  const value = defaultValue(status);
  const machine = status.fallback_source
    ? `Whatever this machine uses: ${status.fallback_login ?? 'unknown login'} (${status.fallback_source})`
    : 'None';
  return (
    <Field label="Default account" hint="Every repo on this host acts as this account, unless it has its own.">
      {(id) => (
        <Select id={id} aria-label={`Default account for ${status.host}`} disabled={busy} value={value}
          options={[...accountOptions(status, value), { value: DEFAULT, label: machine }]}
          onChange={(e) => {
            const chosen = accountBody({ value: e.target.value, name: '', secret: '' });
            void run(() =>
              unwrap(api.PUT('/api/forges/{host}/default', {
                params: { path: { host: status.host } },
                body: { token: chosen?.forge_token ?? null, account: chosen?.forge_account ?? null },
              })),
            );
          }} />
      )}
    </Field>
  );
}

function TokenRow({ token, users, busy, run }: { token: Token; users: number; busy: boolean; run: Run }) {
  const [secret, setSecret] = useState<string | null>(null);
  const path = { params: { path: { token_id: token.id } } };
  const remove = async () => {
    const used = users === 1 ? '1 repo uses it and goes' : `${users} repos use it and go`;
    const ok = await confirmAction({
      title: `Remove the token ${token.label}?`,
      body: `The dashboard forgets its secret.${users ? ` ${used} back to the default account.` : ''}`,
      confirmLabel: 'Remove',
      danger: true,
    });
    if (ok) await run(() => unwrap(api.DELETE('/api/forge-tokens/{token_id}', path)));
  };
  return (
    <li aria-label={`Token ${token.label}`}>
      <Row>
        <span>{tokenLabel(token)}</span>
        {token.default && <Badge tone="accent">default</Badge>}
        <span className="ad-spacer" />
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => setSecret(secret === null ? '' : null)}>
          Replace token
        </Button>
        <Button size="sm" variant="ghost" disabled={busy} aria-label={`Remove token ${token.label}`} onClick={() => void remove()}>
          Remove
        </Button>
      </Row>
      {token.problem && <p role="alert"><Badge tone="warning">Warning</Badge> {token.problem}</p>}
      {secret !== null && (
        <form className="forge-form" aria-label={`New secret for ${token.label}`} onSubmit={(e) => {
          e.preventDefault();
          if (!secret.trim()) return;
          void run(() => unwrap(api.PATCH('/api/forge-tokens/{token_id}', { ...path, body: { token: secret.trim() } })))
            .then((ok) => ok && setSecret(null));
        }}>
          <TextInput aria-label="New secret" type="password" autoComplete="off" spellCheck={false}
            placeholder="new personal access token" value={secret} onChange={(e) => setSecret(e.target.value)} />
          <Button size="sm" type="submit" variant="primary" disabled={busy || !secret.trim()}>Save</Button>
        </form>
      )}
    </li>
  );
}

function AddToken({ status, busy, run, close }: { status: Status; busy: boolean; run: Run; close: () => void }) {
  const [name, setName] = useState('');
  const [secret, setSecret] = useState('');
  const ready = !busy && name.trim() && secret.trim();
  return (
    <form className="forge-form" aria-label={`New token for ${status.host}`} onSubmit={(e) => {
      e.preventDefault();
      if (!ready) return;
      void run(() => unwrap(api.POST('/api/forges/{host}/tokens', {
        params: { path: { host: status.host } },
        // It becomes the default only where nothing works yet; else the user chooses it above.
        body: { label: name.trim(), token: secret.trim(), default: status.source ? false : null },
      }))).then((ok) => ok && close());
    }}>
      <TextInput aria-label="Name" placeholder="name, e.g. bot" autoComplete="off" value={name} onChange={(e) => setName(e.target.value)} />
      <TextInput aria-label="Secret" type="password" autoComplete="off" spellCheck={false} placeholder="personal access token"
        value={secret} onChange={(e) => setSecret(e.target.value)} />
      <Button size="sm" type="submit" variant="primary" disabled={!ready}>Add</Button>
      <Button size="sm" variant="ghost" onClick={close}>Cancel</Button>
    </form>
  );
}

function RepoRow({ host, access, busy, run }: { host: string; access: Access; busy: boolean; run: Run }) {
  const current = accountValue(access);
  const [draft, setDraft] = useState({ value: current, name: '', secret: '' });
  useEffect(() => setDraft({ value: current, name: '', secret: '' }), [current]);
  const save = async (next: typeof draft) => {
    const body = accountBody(next);
    if (!body) return;
    const ok = await run(() => unwrap(api.PATCH('/api/repos/{repo_id}', { params: { path: { repo_id: access.repo_id } }, body })));
    if (!ok && next.value !== NEW) setDraft({ value: current, name: '', secret: '' });
  };
  return (
    <li>
      <form className="forge-repo" onSubmit={(e) => (e.preventDefault(), void save(draft))}>
        <span className="forge-repo__name">{access.name}</span>
        <AccountPicker host={host} draft={draft} disabled={busy} label={`Account of ${access.name}`} settings
          onChange={(next) => {
            setDraft(next);
            if (next.value !== NEW && next.value !== draft.value) void save(next);
          }} />
        {draft.value === NEW && <Button size="sm" type="submit" variant="primary" disabled={busy || !accountBody(draft)}>Save</Button>}
        {!access.source?.startsWith('no login') ? null : <Badge tone="warning">{access.source}</Badge>}
      </form>
    </li>
  );
}

function ForgeHost({ status, refresh, show }: { status: Status; refresh: () => Promise<void>; show: (next: Status) => void }) {
  const { busy, error, run } = useRun(refresh, show);
  const [adding, setAdding] = useState(false);
  const own = status.access.filter((a) => accountValue(a) !== DEFAULT).length;
  return (
    <section className="forge-host" aria-label={`Accounts for ${status.host}`}>
      <Row>
        <strong>{status.host}</strong>
        <span className="ad-muted">{status.kind === 'gitlab' ? 'GitLab' : 'GitHub'}</span>
      </Row>
      <DefaultAccount status={status} busy={busy} run={run} />
      {status.problem && <p role="alert"><Badge tone="warning">Warning</Badge> {status.problem}</p>}
      <div className="ad-field__label">Accounts</div>
      {status.tokens.length + status.accounts.length === 0 && <span className="ad-muted">None yet.</span>}
      <ul className="forge-list">
        {status.tokens.map((t) => (
          <TokenRow key={t.id} token={t} busy={busy} run={run} users={status.access.filter((a) => a.token === t.id).length} />
        ))}
        {status.accounts.map((login) => (
          <li key={login}>
            <Row>
              <span>{login} (GitHub CLI)</span>
              {status.default_account?.toLowerCase() === login.toLowerCase() && <Badge tone="accent">default</Badge>}
            </Row>
          </li>
        ))}
      </ul>
      {adding ? (
        <AddToken status={status} busy={busy} run={run} close={() => setAdding(false)} />
      ) : (
        <Row><Button size="sm" onClick={() => setAdding(true)}>Add account with a token</Button></Row>
      )}
      {status.access.length > 0 && (
        <details className="forge-repos">
          <summary>
            Repos ({status.access.length}){' '}
            <span className="ad-muted">{own ? `${own} with an account of their own` : 'all use the default account'}</span>
          </summary>
          <ul className="forge-list" aria-label={`Repos on ${status.host}`}>
            {status.access.map((a) => <RepoRow key={a.repo_id} host={status.host} access={a} busy={busy} run={run} />)}
          </ul>
        </details>
      )}
      <ErrorText error={error} />
    </section>
  );
}

/** `open`: the settings were opened for this topic; it unfolds and scrolls into view. */
export function ForgeAccounts({ open = false }: { open?: boolean }) {
  const [hosts, setHosts] = useState<Status[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const top = useRef<HTMLDivElement>(null);
  const load = useCallback(() => unwrap(api.GET('/api/forges')).then(setHosts, setError), []);
  useEffect(() => void load(), [load]);
  const show = (next: Status) => setHosts((all) => (all ?? []).map((s) => (s.host === next.host ? next : s)));
  const ready = hosts !== null;
  useEffect(() => {
    if (open && ready) top.current?.scrollIntoView?.({ block: 'start' });
  }, [open, ready]);
  const summary = hosts?.map((s) => `${s.host}: ${s.login ?? (s.source ? 'unknown login' : 'no account')}`).join(' · ');
  return (
    <div ref={top}>
      <Topic title="Forge accounts" summary={summary} open={open}>
        <Stack gap={3}>
          <span className="ad-muted">
            Whom the dashboard acts as on GitHub and GitLab: for pull requests and CI, and for pushes to https URLs when a
            repo has its own account. Pushes to SSH URLs use the repo&apos;s SSH key. Tokens are stored on this machine only
            and are never shown again.
          </span>
          {!hosts && !error && <span className="ad-muted">Asking the forges…</span>}
          {hosts?.length === 0 && <span className="ad-muted">No repo is on a forge yet.</span>}
          {hosts?.map((status) => <ForgeHost key={status.host} status={status} refresh={load} show={show} />)}
          <ErrorText error={error} />
        </Stack>
      </Topic>
    </div>
  );
}
