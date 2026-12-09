/** "Shared at": where a repo is shared besides its home level, and the form to share it. */
import { useEffect, useState } from 'react';
import type { GraphNode } from '../../api/types';
import { useDashboard } from '../../app/store';
import { Button, confirmAction, ErrorText, Field, Row, Select, Stack, TextInput } from '../../ui';
import { andReload, reposApi } from './api';
import type { Branch, Repo, RepoShare, ShareForm, ShareLevel } from './types';

const FORM_OPTIONS = [
  { value: 'checkout', label: 'Files of a branch (read-only working tree)' },
  { value: 'mirror', label: 'Git mirror (agents clone it and hand work in)' },
];

function useLevelName(level: ShareLevel): string {
  const node = useDashboard((s) => s.nodes[level.id] as GraphNode | undefined);
  if (level.kind === 'project') return 'project';
  return `${level.kind} ${node?.name ?? level.id}`;
}

function ShareRow({ repo, share }: { repo: Repo; share: RepoShare }) {
  const levelName = useLevelName(share.level);
  const creator = useDashboard((s) => (share.created_by ? (s.nodes[share.created_by] as GraphNode | undefined) : undefined));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  return (
    <li data-testid={`repo-share-${share.id}`}>
      <Row>
        <span>{levelName}</span>
        <span>{share.form === 'checkout' ? `files of ${share.ref ?? repo.default_branch}` : 'git mirror'}</span>
        <code className="sh-path">{share.path || share.name}</code>
        <span className="sh-muted">by {share.created_by ? (creator?.name ?? share.created_by) : 'you'}</span>
        <span className="sh-spacer" />
        <Button
          size="sm"
          variant="ghost"
          disabled={busy}
          aria-label={`Remove share ${share.name}`}
          onClick={async () => {
            const ok = await confirmAction({
              title: `Stop sharing ${repo.name} at ${levelName}?`,
              body: 'Agents at that level no longer see it there. The repository itself stays.',
              confirmLabel: 'Remove',
              danger: true,
            });
            if (!ok) return;
            setBusy(true);
            setError(null);
            try {
              await andReload(() => reposApi.unshare(share.id));
            } catch (e) {
              setError(e);
            } finally {
              setBusy(false);
            }
          }}
        >
          Remove
        </Button>
      </Row>
      <ErrorText error={error} />
    </li>
  );
}

function ShareForm({ repo, onDone }: { repo: Repo; onDone: () => void }) {
  const projectId = useDashboard((s) => s.projectId);
  const nodes = useDashboard((s) => s.nodes);
  const [level, setLevel] = useState(`project:${projectId ?? ''}`);
  const [form, setForm] = useState<ShareForm>('checkout');
  const [ref, setRef] = useState(repo.default_branch);
  const [name, setName] = useState('');
  const [upstream, setUpstream] = useState<Branch[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    let live = true;
    reposApi.branches(repo.id).then(
      (b) => live && setUpstream(b.upstream),
      () => undefined, // the default branch stays the only choice
    );
    return () => {
      live = false;
    };
  }, [repo.id]);

  const byName = (kind: GraphNode['kind']) =>
    Object.values(nodes)
      .filter((n) => n.kind === kind)
      .sort((a, b) => a.name.localeCompare(b.name));
  const levelOptions = [
    { value: `project:${projectId ?? ''}`, label: 'The whole project' },
    ...byName('group').map((g) => ({ value: `group:${g.id}`, label: `Group ${g.name}` })),
    ...byName('agent').map((a) => ({ value: `agent:${a.id}`, label: `Agent ${a.name}` })),
  ];
  const branchNames = [...new Set([repo.default_branch, ...(upstream ?? []).map((b) => b.name)])];

  async function share() {
    const [kind, ...rest] = level.split(':');
    setBusy(true);
    setError(null);
    try {
      await andReload(() =>
        reposApi.share(repo.id, {
          level: { kind: kind as ShareLevel['kind'], id: rest.join(':') },
          form,
          ref: form === 'checkout' && ref ? ref : null,
          name: name.trim() || null,
        }),
      );
      onDone();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Stack gap={1}>
      <Field label="Level">
        {(id) => <Select id={id} value={level} onChange={(e) => setLevel(e.target.value)} options={levelOptions} />}
      </Field>
      <Field label="Form">
        {(id) => <Select id={id} value={form} onChange={(e) => setForm(e.target.value as ShareForm)} options={FORM_OPTIONS} />}
      </Field>
      {form === 'checkout' && (
        <Field label="Branch">
          {(id) => (
            <Select id={id} value={ref} onChange={(e) => setRef(e.target.value)} options={branchNames.map((b) => ({ value: b, label: b }))} />
          )}
        </Field>
      )}
      <Field label="Folder name (optional)">
        {(id) => <TextInput id={id} placeholder={form === 'mirror' ? `${repo.name}.git` : repo.name} value={name} onChange={(e) => setName(e.target.value)} />}
      </Field>
      <ErrorText error={error} />
      <Row>
        <Button size="sm" variant="primary" disabled={busy || !projectId} onClick={() => void share()}>
          Share
        </Button>
        <Button size="sm" variant="ghost" onClick={onDone}>
          Cancel
        </Button>
      </Row>
    </Stack>
  );
}

export function RepoShares({ repo }: { repo: Repo }) {
  const [adding, setAdding] = useState(false);
  return (
    <div className="rp-shares">
      <Row>
        <span className="sh-muted">Shared at:</span>
        {repo.shares.length === 0 && <span className="sh-muted">only its own level</span>}
        <span className="sh-spacer" />
        {!adding && (
          <Button size="sm" variant="ghost" disabled={repo.status !== 'ready'} onClick={() => setAdding(true)}>
            Share…
          </Button>
        )}
      </Row>
      {repo.shares.length > 0 && (
        <ul className="sh-entries">
          {repo.shares.map((s) => (
            <ShareRow key={s.id} repo={repo} share={s} />
          ))}
        </ul>
      )}
      {adding && <ShareForm repo={repo} onDone={() => setAdding(false)} />}
    </div>
  );
}
