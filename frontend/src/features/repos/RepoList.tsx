/** The repos of the project, grouped by level, with their branches and the publish form. */
import { useEffect, useId, useState } from 'react';
import type { GraphNode } from '../../api/types';
import { useDashboard } from '../../app/store';
import { Badge, Button, Checkbox, confirmAction, EmptyState, ErrorText, Row, Section, Spinner, Stack, TextInput } from '../../ui';
import { andReload, defaultTarget, reposApi, useRepos } from './api';
import { localApi } from '../localdev/api';
import { LinkedText } from './Requests';
import { RepoShares } from './Shares';
import { isSshUrl, SSH_HELP, SshKeyPicker } from './SshKeyPicker';
import { chooseToken, forgeHost, TokenPicker, useHostTokens } from './TokenPicker';
import type { TokenBody } from './TokenPicker';
import type { Branch, Branches, PublishRequest, Repo } from './types';

function when(iso: string | null): string {
  return iso ? new Date(iso).toLocaleString() : 'never';
}

/** The groups of the project, sorted by name. */
export function useGroups(): GraphNode[] {
  const nodes = useDashboard((s) => s.nodes);
  return Object.values(nodes)
    .filter((n) => n.kind === 'group')
    .sort((a, b) => a.name.localeCompare(b.name));
}

function PublishForm({ repo, branch, onDone }: { repo: Repo; branch: Branch; onDone: () => void }) {
  const [target, setTarget] = useState(defaultTarget(branch.name));
  const [force, setForce] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [result, setResult] = useState<PublishRequest | null>(null);
  return (
    <Stack gap={1}>
      <Row>
        <TextInput aria-label="Target branch" placeholder="target branch" value={target} onChange={(e) => setTarget(e.target.value)} />
        <Checkbox label="force" checked={force} onChange={setForce} />
        <Button
          size="sm"
          variant="primary"
          disabled={busy || !target.trim()}
          onClick={async () => {
            setBusy(true);
            setError(null);
            try {
              setResult(await andReload(() => reposApi.publish(repo.id, { branch: branch.name, target: target.trim(), force })));
            } catch (e) {
              setError(e);
            } finally {
              setBusy(false);
            }
          }}
        >
          Publish to {repo.push_project || repo.name}
        </Button>
        <Button size="sm" variant="ghost" onClick={onDone}>
          Close
        </Button>
      </Row>
      <ErrorText error={error} />
      {result && (
        <>
          <Row>
            <Badge tone={result.status === 'published' ? 'success' : result.status === 'failed' ? 'danger' : 'warning'}>{result.status}</Badge>
            {result.error && <span className="ad-error">{result.error}</span>}
          </Row>
          {result.output && <LinkedText text={result.output} />}
        </>
      )}
    </Stack>
  );
}

function ExportForm({ repo, branch, onDone }: { repo: Repo; branch: Branch; onDone: () => void }) {
  const [name, setName] = useState(defaultTarget(branch.name));
  const [force, setForce] = useState(false);
  const [open, setOpen] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState<string | null>(null);
  return (
    <Stack gap={1}>
      <Row>
        <TextInput aria-label="Local branch" placeholder="local branch" value={name} onChange={(e) => setName(e.target.value)} />
        <Checkbox label="force" checked={force} onChange={setForce} />
        <Checkbox label="open in Terminal" checked={open} onChange={setOpen} />
        <Button
          size="sm"
          variant="primary"
          disabled={busy || !name.trim()}
          onClick={async () => {
            setBusy(true);
            setError(null);
            try {
              const r = await andReload(() => localApi.exportBranch(repo.id, branch.name, { name: name.trim(), force, open }));
              setDone(`${r.branch} = ${r.sha.slice(0, 8)} in ${r.local_path}${r.opened ? ', opened' : ''}`);
            } catch (e) {
              setError(e);
            } finally {
              setBusy(false);
            }
          }}
        >
          Export to local
        </Button>
        <Button size="sm" variant="ghost" onClick={onDone}>
          Close
        </Button>
      </Row>
      <ErrorText error={error} />
      {done && <div className="sh-muted">Exported: {done}</div>}
    </Stack>
  );
}

function AgentBranchRow({ repo, branch }: { repo: Repo; branch: Branch }) {
  const agent = useDashboard((s) => (branch.agent ? (s.nodes[branch.agent] as GraphNode | undefined) : undefined));
  const [open, setOpen] = useState<'publish' | 'export' | null>(null);
  return (
    <li className="rp-branch" data-testid={`branch-${branch.name}`}>
      <Row>
        <code>{branch.name}</code>
        <span className="sh-muted">{agent?.name ?? branch.agent ?? ''}</span>
        <span className="rp-subject">{branch.subject}</span>
        <span className="sh-spacer" />
        {!open && (
          <>
            <Button size="sm" variant="ghost" onClick={() => setOpen('export')}>
              Export…
            </Button>
            <Button size="sm" onClick={() => setOpen('publish')}>
              Publish…
            </Button>
          </>
        )}
      </Row>
      {open === 'publish' && <PublishForm repo={repo} branch={branch} onDone={() => setOpen(null)} />}
      {open === 'export' && <ExportForm repo={repo} branch={branch} onDone={() => setOpen(null)} />}
    </li>
  );
}

function BranchList({ repo }: { repo: Repo }) {
  const version = useRepos((s) => s.version);
  const [branches, setBranches] = useState<Branches | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    let live = true;
    reposApi.branches(repo.id).then(
      (b) => live && (setBranches(b), setError(null)),
      (e: unknown) => live && setError(e),
    );
    return () => {
      live = false;
    };
  }, [repo.id, version]);
  if (error) return <ErrorText error={error} />;
  if (!branches) return <Spinner />;
  return (
    <div className="rp-branches">
      <div className="rp-subtitle">Upstream branches</div>
      {branches.upstream.length === 0 ? (
        <div className="sh-muted">None yet.</div>
      ) : (
        <ul className="sh-entries">
          {branches.upstream.map((b) => (
            <li key={b.ref}>
              <code>{b.name}</code> <span className="sh-muted">{b.sha.slice(0, 8)}</span> {b.subject}
            </li>
          ))}
        </ul>
      )}
      <div className="rp-subtitle">Agent branches</div>
      {branches.agents.length === 0 ? (
        <div className="sh-muted">No agent has handed in work yet.</div>
      ) : (
        <ul className="sh-entries">
          {branches.agents.map((b) => (
            <AgentBranchRow key={b.ref} repo={repo} branch={b} />
          ))}
        </ul>
      )}
    </div>
  );
}

function ProtectedEditor({ repo, save }: { repo: Repo; save: (protectedBranches: string[]) => void }) {
  const [draft, setDraft] = useState('');
  const add = () => {
    const value = draft.trim();
    if (!value || repo.protected.includes(value)) return;
    save([...repo.protected, value]);
    setDraft('');
  };
  return (
    <Row className="rp-protected">
      <span className="sh-muted">Protected branches:</span>
      {repo.protected.length === 0 && <span className="sh-muted">none</span>}
      {repo.protected.map((p) => (
        <Badge key={p}>
          {p}{' '}
          <button type="button" className="rp-chip-x" aria-label={`Unprotect ${p}`} onClick={() => save(repo.protected.filter((x) => x !== p))}>
            ✕
          </button>
        </Badge>
      ))}
      <TextInput
        aria-label={`Protect a branch of ${repo.name}`}
        className="rp-protect-input"
        placeholder="main, release/*"
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => e.key === 'Enter' && add()}
      />
      <Button size="sm" variant="ghost" disabled={!draft.trim()} onClick={add}>
        Add
      </Button>
    </Row>
  );
}

function ProjectEditor({ repo, field, label, placeholder, save, busy }: {
  repo: Repo;
  field: 'ci_project' | 'change_project';
  label: string;
  placeholder: string;
  save: (project: string | null) => void;
  busy: boolean;
}) {
  const current = repo[field] ?? '';
  const [draft, setDraft] = useState(current);
  useEffect(() => setDraft(current), [current]);
  return (
    <Row>
      <span className="sh-muted">{label}:</span>
      <TextInput
        aria-label={`${label} of ${repo.name}`}
        placeholder={placeholder}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => e.key === 'Enter' && save(draft.trim() || null)}
      />
      <Button size="sm" variant="ghost" disabled={busy || draft.trim() === current} onClick={() => save(draft.trim() || null)}>
        Save
      </Button>
    </Row>
  );
}

/** Whom the host acts as for this repo; the logins of the stored tokens are offered. */
function AccountEditor({ repo, save, busy }: { repo: Repo; save: (account: string | null) => void; busy: boolean }) {
  const list = useId();
  const tokens = useHostTokens(forgeHost(repo.url), repo.forge_account);
  const logins = [...new Set(tokens.flatMap((t) => t.login ?? []))];
  const [draft, setDraft] = useState(repo.forge_account ?? '');
  useEffect(() => setDraft(repo.forge_account ?? ''), [repo.forge_account]);
  return (
    <Row>
      <span className="sh-muted">Act as:</span>
      <TextInput
        aria-label={`Account of ${repo.name}`}
        list={list}
        title={
          isSshUrl(repo.url)
            ? 'For CI and pull requests. Over SSH the key decides who pushes; use an https URL to push as this account too.'
            : 'For pushes, CI and pull requests.'
        }
        placeholder={`account on the forge (empty: ${tokens.find((t) => t.default)?.login ?? 'the default one'})`}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => e.key === 'Enter' && save(draft.trim() || null)}
      />
      <datalist id={list}>
        {logins.map((login) => (
          <option key={login} value={login} />
        ))}
      </datalist>
      <Button size="sm" variant="ghost" disabled={busy || draft.trim() === (repo.forge_account ?? '')} onClick={() => save(draft.trim() || null)}>
        Save
      </Button>
    </Row>
  );
}

function TokenEditor({ repo, save, busy }: { repo: Repo; save: (body: TokenBody) => Promise<boolean>; busy: boolean }) {
  const host = forgeHost(repo.url);
  const tokens = useHostTokens(host, repo.forge_token);
  const current = tokens.find((t) => t.id === repo.forge_token)?.label ?? '';
  const [draft, setDraft] = useState({ name: current, secret: '' });
  useEffect(() => setDraft({ name: current, secret: '' }), [current]);
  if (!host) return null;
  const choice = chooseToken(tokens, draft);
  const same = (choice.body.forge_token ?? null) === (repo.forge_token ?? null) && !choice.body.new_token;
  const submit = () => {
    if (busy || same || choice.incomplete) return;
    void save(choice.body);
  };
  return (
    <Stack gap={1}>
      <Row>
        <span className="sh-muted">Token:</span>
        <form className="rp-token" onSubmit={(e) => (e.preventDefault(), submit())}>
          <TokenPicker host={host} tokens={tokens} draft={draft} onChange={setDraft} label={`Token of ${repo.name}`} />
          <Button size="sm" variant="ghost" type="submit" disabled={busy || same || choice.incomplete}>
            Save
          </Button>
        </form>
        {repo.forge_token && !current && tokens.length > 0 && <span className="sh-muted">its token was removed</span>}
      </Row>
      <span className="sh-muted">
        {isSshUrl(repo.url)
          ? 'For CI and pull requests. This URL is SSH: git fetches and pushes with an SSH key (below), NOT with this token.'
          : 'For git over https, CI and pull requests. Empty: the token of the account below, else the host’s default token for CI and pull requests and this machine’s credentials for git.'}{' '}
        Stored tokens are offered as you type; a new name asks for its secret and lands under Forge tokens.
      </span>
    </Stack>
  );
}

function UrlEditor({ repo, save, busy }: { repo: Repo; save: (url: string) => Promise<boolean>; busy: boolean }) {
  const [draft, setDraft] = useState(repo.url);
  useEffect(() => setDraft(repo.url), [repo.url]);
  const changed = draft.trim() !== repo.url && draft.trim() !== '';
  return (
    <Row>
      <span className="sh-muted">URL:</span>
      <TextInput
        aria-label={`URL of ${repo.name}`}
        className="sh-path"
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => e.key === 'Enter' && changed && void save(draft.trim())}
        title="The same repo by another URL, e.g. https:// instead of ssh://. A token of another host and an SSH key for a URL that is no longer SSH are dropped."
      />
      <Button size="sm" variant="ghost" disabled={busy || !changed} onClick={() => void save(draft.trim())}>
        Save
      </Button>
    </Row>
  );
}

function SshKeyEditor({ repo, save, busy }: { repo: Repo; save: (key: string | null) => Promise<boolean>; busy: boolean }) {
  if (!isSshUrl(repo.url)) return null;
  return (
    <Stack gap={1}>
      <Row>
        <span className="sh-muted">SSH key:</span>
        {busy ? (
          <span className="sh-muted">saving…</span>
        ) : (
          <SshKeyPicker url={repo.url} value={repo.ssh_key ?? null} label={`SSH key of ${repo.name}`}
            onChange={(key) => void save(key)} />
        )}
      </Row>
      <span className="sh-muted">{SSH_HELP}</span>
    </Stack>
  );
}

function LocalPathEditor({ repo, save, busy }: { repo: Repo; save: (path: string | null) => void; busy: boolean }) {
  const [draft, setDraft] = useState(repo.local_path ?? '');
  const [found, setFound] = useState<string[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => setDraft(repo.local_path ?? ''), [repo.local_path]);
  return (
    <Stack gap={1}>
      <Row>
        <span className="sh-muted">Local checkout:</span>
        <TextInput
          aria-label={`Local checkout of ${repo.name}`}
          placeholder="/home/you/src/repo (exports land here)"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && save(draft.trim() || null)}
        />
        <Button size="sm" variant="ghost" disabled={busy || draft.trim() === (repo.local_path ?? '')} onClick={() => save(draft.trim() || null)}>
          Save
        </Button>
        <Button
          size="sm"
          variant="ghost"
          disabled={busy}
          onClick={async () => {
            setError(null);
            try {
              setFound((await localApi.candidates(repo.id)).map((c) => c.path));
            } catch (e) {
              setError(e);
            }
          }}
        >
          Detect
        </Button>
        <Button
          size="sm"
          variant="ghost"
          disabled={busy}
          onClick={async () => {
            setError(null);
            try {
              await localApi.openRepo(repo.id);
            } catch (e) {
              setError(e);
            }
          }}
        >
          Open in Terminal
        </Button>
      </Row>
      {found && (
        <Row>
          {found.length === 0 && <span className="sh-muted">No checkout of this repo found.</span>}
          {found.map((p) => (
            <Button key={p} size="sm" variant="ghost" onClick={() => (setDraft(p), setFound(null), save(p))}>
              {p}
            </Button>
          ))}
        </Row>
      )}
      <ErrorText error={error} />
    </Stack>
  );
}

function RepoRow({ repo }: { repo: Repo }) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState(repo.name);
  useEffect(() => setName(repo.name), [repo.name]);
  const ci = repo.ci_project || repo.push_project;
  const changes = repo.change_project || ci;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await andReload(fn);
      return true;
    } catch (e) {
      setError(e);
      return false;
    } finally {
      setBusy(false);
    }
  };
  return (
    <li className="sh-row" data-testid={`repo-${repo.name}`}>
      <Row>
        <button type="button" className="rp-toggle" aria-expanded={open} onClick={() => setOpen(!open)} title="Show branches">
          {open ? '▾' : '▸'} <strong>{repo.name}</strong>
        </button>
        <Badge tone={repo.status === 'ready' ? 'success' : repo.status === 'error' ? 'danger' : 'warning'}>{repo.status}</Badge>
        <span className="sh-muted">default {repo.default_branch}</span>
        <span className="sh-spacer" />
        <Button
          size="sm"
          variant="ghost"
          disabled={busy || repo.status === 'cloning'}
          onClick={() =>
            void run(async () => {
              // A failed fetch answers the repo with `error` set: show it at once.
              const fresh = await reposApi.fetch(repo.id);
              useRepos.setState((s) => ({ repos: s.repos.map((r) => (r.id === fresh.id ? fresh : r)) }));
            })
          }
        >
          Fetch
        </Button>
        <Button
          size="sm"
          variant="ghost"
          disabled={busy}
          aria-label={`Remove ${repo.name}`}
          onClick={async () => {
            const ok = await confirmAction({
              title: `Remove ${repo.name}?`,
              body: 'Deletes the mirror on this machine, with the branches agents handed in. The repository on the forge is not touched.',
              confirmLabel: 'Remove',
              danger: true,
            });
            if (ok) void run(() => reposApi.remove(repo.id));
          }}
        >
          Remove
        </Button>
      </Row>
      {repo.error && (
        <div className="ad-error">
          {repo.status === 'error' ? 'Clone failed' : 'Last fetch failed'}: {repo.error.replace(/^(clone|fetch) failed: /, '')}
        </div>
      )}
      <div className="sh-muted">Last fetch: {when(repo.last_fetch_at)}</div>
      <Row>
        <TextInput aria-label={`Entry name of ${repo.name}`} value={name} onChange={(e) => setName(e.target.value)} />
        <Button size="sm" disabled={busy || !name.trim() || name.trim() === repo.name}
          onClick={() => void run(() => reposApi.update(repo.id, { name: name.trim() }))}>Rename</Button>
        <select aria-label={`Repository role of ${repo.name}`} value={repo.role} disabled={busy}
          onChange={(e) => void run(() => reposApi.update(repo.id, { role: e.target.value as Repo['role'] }))}>
          <option value="unclassified">Unclassified</option>
          <option value="owned">Owned</option>
          <option value="fork">Fork</option>
          <option value="upstream">Upstream</option>
        </select>
        {(repo.role === 'upstream' || (repo.role === 'unclassified' && repo.push_project)) &&
          <Badge tone="warning">Agent pushes and deletions blocked</Badge>}
      </Row>
      {repo.push_project && (
        <Row>
          <strong>Push {repo.push_project}</strong>
          <span>MR/PR {changes}</span><span>CI {ci}</span>
          {(ci !== repo.push_project || changes !== repo.push_project) && <Badge tone="warning">Projects differ</Badge>}
        </Row>
      )}
      {repo.routes.length > 0 && (
        <Stack gap={1}>
          {repo.routes.map((route) => (
            <code key={route.target}>{route.agent} · {route.source} → {repo.push_project || repo.name}:{route.target}</code>
          ))}
          <Button size="sm" disabled={busy} onClick={() => void run(() => reposApi.update(repo.id, { revoke_routes: true }))}>
            Revoke all approved routes
          </Button>
        </Stack>
      )}
      <UrlEditor repo={repo} busy={busy} save={(url) => run(() => reposApi.update(repo.id, { url }))} />
      <SshKeyEditor repo={repo} busy={busy} save={(key) => run(() => reposApi.update(repo.id, { ssh_key: key }))} />
      <ProtectedEditor repo={repo} save={(p) => void run(() => reposApi.update(repo.id, { protected: p }))} />
      <LocalPathEditor repo={repo} busy={busy} save={(p) => void run(() => reposApi.update(repo.id, { local_path: p }))} />
      <ProjectEditor repo={repo} busy={busy} field="ci_project" label="CI project"
        placeholder="owner/name whose CI runs count, e.g. a fork's upstream (empty: the URL's project)"
        save={(p) => void run(() => reposApi.update(repo.id, { ci_project: p }))} />
      <ProjectEditor repo={repo} busy={busy} field="change_project" label="Merge requests in"
        placeholder="owner/name where merge or pull requests are opened (empty: the CI project)"
        save={(p) => void run(() => reposApi.update(repo.id, { change_project: p }))} />
      <TokenEditor repo={repo} busy={busy} save={(body) => run(() => reposApi.update(repo.id, body))} />
      <AccountEditor repo={repo} busy={busy} save={(a) => void run(() => reposApi.update(repo.id, { forge_account: a }))} />
      <RepoShares repo={repo} />
      <ErrorText error={error} />
      {open && <BranchList repo={repo} />}
    </li>
  );
}

/** Repos by level: top level, then each group by name. `levels` limits which levels are shown. */
export function RepoList({ levels }: { levels?: (string | null)[] }) {
  const repos = useRepos((s) => s.repos);
  const groups = useGroups();
  const shown = (level: string | null) => !levels || levels.includes(level);
  const sections: { level: string | null; title: string }[] = [
    { level: null, title: 'Top level of the project' },
    ...groups.map((g) => ({ level: g.id, title: `Group ${g.name}` })),
  ].filter((s) => shown(s.level));
  // Repos whose group is gone still show, under their level id.
  const known = new Set(sections.map((s) => s.level));
  for (const r of repos) {
    if (!known.has(r.level) && shown(r.level)) {
      known.add(r.level);
      sections.push({ level: r.level, title: `Level ${r.level}` });
    }
  }
  return (
    <>
      {sections.map(({ level, title }) => {
        const items = repos.filter((r) => r.level === level);
        if (!items.length && level !== null) return null;
        return (
          <Section key={level ?? ''} title={title}>
            {items.length === 0 ? (
              <EmptyState>No repository at this level.</EmptyState>
            ) : (
              <ul className="sh-list">
                {items.map((r) => (
                  <RepoRow key={r.id} repo={r} />
                ))}
              </ul>
            )}
          </Section>
        );
      })}
    </>
  );
}
