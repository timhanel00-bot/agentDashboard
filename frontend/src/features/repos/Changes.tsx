/**
 * Pull and merge requests agents ask to write (PLAN.md 11.16). The card shows everything that
 * would be sent, so that Approve means exactly that.
 */
import { useEffect, useState } from 'react';
import type { GraphNode } from '../../api/types';
import { useDashboard } from '../../app/store';
import { Badge, Button, EmptyState, ErrorText, Row } from '../../ui';
import { andReload, reposApi, useRepos, wireReposEvents } from './api';
import type { ChangeRequest } from './types';

const TONE: Record<ChangeRequest['status'], 'warning' | 'success' | 'neutral' | 'danger'> = {
  pending: 'warning',
  running: 'warning',
  done: 'success',
  rejected: 'neutral',
  failed: 'danger',
};

export function changeTitle(r: ChangeRequest): string {
  const github = r.forge === 'github';
  const ref = `${github ? '#' : '!'}${r.number}`;
  switch (r.action) {
    case 'open':
      return `Open a ${r.draft ? 'draft ' : ''}${github ? 'pull' : 'merge'} request`;
    case 'edit':
      return `Edit ${ref}`;
    case 'close':
      return `Close ${ref} without merging`;
    case 'comment':
      return `Comment on ${ref}`;
    case 'approve':
      return `Approve ${ref}`;
    case 'automerge':
      return `Switch on auto-merge for ${ref}`;
    case 'merge':
      return `Merge ${ref}`;
  }
}

function Text({ label, text, was }: { label: string; text: string; was?: string }) {
  return (
    <div>
      <div className="sh-muted">{label}</div>
      {was !== undefined && (
        <details className="ad-advanced">
          <summary>Now on the forge</summary>
          <pre className="rp-output">{was || '(empty)'}</pre>
        </details>
      )}
      <pre className="rp-output rp-change-text">{text || '(empty)'}</pre>
    </div>
  );
}

/** Everything the request would send. */
export function ChangeDetails({ request: r }: { request: ChangeRequest }) {
  const before = r.before;
  const changed = (now: string | null, old?: string) => now !== null && now !== old;
  return (
    <>
      <div>
        <code>{r.project}</code>{' '}
        {r.action === 'open' ? (
          <>
            <code>{r.source_project === r.project ? r.source : `${r.source_project}:${r.source}`}</code> to <code>{r.target}</code>
          </>
        ) : (
          before && (
            <a href={before.web_url} target="_blank" rel="noreferrer noopener">
              {before.title}
            </a>
          )
        )}{' '}
        as <strong>{r.account}</strong>
      </div>
      {r.action === 'open' && <Text label="Title" text={r.title ?? ''} />}
      {r.action === 'open' && <Text label="Description" text={r.body ?? ''} />}
      {r.action === 'edit' && changed(r.title, before?.title) && <Text label="New title" text={r.title ?? ''} was={before?.title} />}
      {r.action === 'edit' && changed(r.target, before?.target) && <Text label="New target" text={r.target ?? ''} was={before?.target} />}
      {r.action === 'edit' && changed(r.body, before?.body) && <Text label="New description" text={r.body ?? ''} was={before?.body} />}
      {(r.action === 'comment' || (r.action === 'approve' && r.body)) && <Text label="Text" text={r.body ?? ''} />}
      {(r.action === 'merge' || r.action === 'automerge') && before && (
        <div>
          {r.method === 'merge' ? 'Merge commit' : r.method === 'squash' ? 'Squash' : 'Rebase'} of <code>{before.source}</code> into{' '}
          <code>{before.target}</code>
        </div>
      )}
      {r.action === 'automerge' && <div className="sh-muted">Merges at once if all checks have already passed.</div>}
      {r.sha && r.action !== 'comment' && r.action !== 'edit' && (
        <div className="sh-muted">
          Commit <code>{r.sha.slice(0, 12)}</code>; refused if the branch moves before you decide.
        </div>
      )}
      {r.reason && <div className="sh-muted">Reason: {r.reason}</div>}
    </>
  );
}

function Decide({ request }: { request: ChangeRequest }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await andReload(fn);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <Row>
        <Button size="sm" variant="primary" disabled={busy} onClick={() => void run(() => reposApi.approveChange(request.id))}>
          {request.action === 'approve' ? 'Allow' : changeTitle(request)}
        </Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => void run(() => reposApi.rejectChange(request.id))}>
          Reject
        </Button>
      </Row>
      <ErrorText error={error} />
    </>
  );
}

function ChangeRow({ request: r }: { request: ChangeRequest }) {
  const asker = useDashboard((s) => (r.requested_by ? (s.nodes[r.requested_by] as GraphNode | undefined) : undefined));
  return (
    <li className="sh-row" data-testid={`change-${r.id}`}>
      <Row>
        <strong>{changeTitle(r)}</strong>
        <Badge tone={TONE[r.status]}>{r.status}</Badge>
        <span className="sh-spacer" />
        <span className="sh-muted" title={r.created_at}>
          asked by {asker?.name ?? r.requested_by} · {new Date(r.created_at).toLocaleString()}
        </span>
      </Row>
      {r.status === 'pending' ? <ChangeDetails request={r} /> : <div className="sh-muted">{r.title ?? r.before?.title}</div>}
      {r.error && <div className="ad-error">{r.error}</div>}
      {r.url && (
        <a href={r.url} target="_blank" rel="noreferrer noopener">
          {r.url}
        </a>
      )}
      {r.status === 'pending' && <Decide request={r} />}
    </li>
  );
}

export function ChangesSection({ recent = 10 }: { recent?: number }) {
  const changes = useRepos((s) => s.changes);
  const pending = changes.filter((r) => r.status === 'pending');
  const rest = changes.filter((r) => r.status !== 'pending').slice(0, recent);
  if (!changes.length) return <EmptyState>No pull or merge request is waiting for you.</EmptyState>;
  return (
    <ul className="sh-list" data-testid="change-requests">
      {[...pending, ...rest].map((r) => (
        <ChangeRow key={r.id} request={r} />
      ))}
    </ul>
  );
}

/** On an attention item of kind `change`: what would be sent, with the buttons. */
export function ChangeRequestActions({ itemId }: { itemId: string }) {
  const request = useRepos((s) => s.changes.find((r) => r.status === 'pending' && r.attention === itemId));
  const loaded = useRepos((s) => s.loaded);
  useEffect(() => {
    wireReposEvents();
    if (!loaded) void useRepos.getState().load();
  }, [loaded]);
  if (!request) return null;
  return (
    <div className="rp-attention">
      <ChangeDetails request={request} />
      <Decide request={request} />
    </div>
  );
}
