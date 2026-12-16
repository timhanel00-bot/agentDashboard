/** Publish requests: pending ones with Approve / Reject, finished ones with the forge output. */
import { type ReactNode, useEffect, useState } from 'react';
import type { GraphNode } from '../../api/types';
import { useDashboard } from '../../app/store';
import { Badge, Button, EmptyState, ErrorText, Row } from '../../ui';
import { andReload, reposApi, useRepos, wireReposEvents } from './api';
import type { PublishRequest, PublishStatus } from './types';

const STATUS_TONE: Record<PublishStatus, 'warning' | 'success' | 'neutral' | 'danger'> = {
  pending: 'warning',
  published: 'success',
  rejected: 'neutral',
  failed: 'danger',
};

/** Preformatted text whose http(s) links can be clicked. */
export function LinkedText({ text }: { text: string }) {
  const parts = text.split(/(https?:\/\/[^\s<>"')\]]+)/g);
  return (
    <pre className="rp-output">
      {parts.map((part, i) =>
        i % 2 === 1 ? (
          <a key={i} href={part} target="_blank" rel="noreferrer noopener">
            {part}
          </a>
        ) : (
          part
        ),
      )}
    </pre>
  );
}

const branchName = (ref: string) => ref.replace(/^refs\/heads\//, '');

/** Whether a branch matches one of the repo's protected globs (`*` and `?`, as fnmatch). */
function isProtected(globs: readonly string[] | undefined, branch: string): boolean {
  return (globs ?? []).some((glob) => {
    const re = glob.replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '.*').replace(/\?/g, '.');
    return new RegExp(`^${re}$`).test(branch);
  });
}

const count = (n: number) => `${n}${n >= 20 ? '+' : ''} commit${n === 1 ? '' : 's'}`;

/** What the push does to the target branch, as a badge. */
function PushBadge({ request }: { request: PublishRequest }) {
  switch (request.push) {
    case 'new':
      return <Badge tone="accent">New branch on the forge</Badge>;
    case 'fast_forward':
      return <Badge tone="success">Updates the branch (fast-forward)</Badge>;
    case 'force':
      return <Badge tone="danger">FORCE PUSH: overwrites {count(request.overwrites.length)}</Badge>;
    case 'diverged':
      return (
        <Badge tone="warning" title="The forge branch has commits this one lacks; without force the push is refused">
          Branch diverged: the push will be refused
        </Badge>
      );
    default:
      return request.force ? <Badge tone="danger">FORCE PUSH</Badge> : <Badge>Push</Badge>;
  }
}

/** Where a publish goes and what it does: repo, from, to, kind of push, commits. */
export function PublishDetails({ request }: { request: PublishRequest }) {
  const repo = useRepos((s) => s.repos.find((r) => r.id === request.repo_id));
  const project = request.forge_project;
  const overwrites = request.overwrites;
  const pending = request.status === 'pending';
  return (
    <div className="rp-publish" data-testid={`publish-${request.id}`}>
      <dl className="rp-publish__facts">
        <dt>Repo</dt>
        <dd>
          <strong>{repo?.name ?? request.repo_id}</strong>
          {project && <span className="sh-muted"> · {project}</span>}
        </dd>
        <dt>From</dt>
        <dd>
          <code>{branchName(request.source)}</code> <span className="sh-muted">(dashboard mirror)</span>
        </dd>
        <dt>To</dt>
        <dd>
          <code>{request.target}</code> <span className="sh-muted">on the forge</span>
          {isProtected(repo?.protected, request.target) && (
            <>
              {' '}
              <Badge tone="warning">protected</Badge>
            </>
          )}
        </dd>
        <dt>Push</dt>
        <dd className="rp-publish__kind">
          <PushBadge request={request} />
          <Badge title="Publishing only pushes the branch; a pull or merge request is a separate request">
            No pull request is opened
          </Badge>
        </dd>
      </dl>
      {pending && request.commits.length > 0 && (
        <>
          <div className="rp-subtitle">Pushes {count(request.commits.length)}</div>
          <ul className="rp-commits">
            {request.commits.map((c) => (
              <li key={c.sha}>
                <code>{c.sha.slice(0, 8)}</code> {c.subject}
              </li>
            ))}
          </ul>
        </>
      )}
      {pending && overwrites.length > 0 && (
        <>
          <div className="rp-subtitle rp-publish__lost">Removes from the forge branch</div>
          <ul className="rp-commits rp-publish__lost">
            {overwrites.map((c) => (
              <li key={c.sha}>
                <code>{c.sha.slice(0, 8)}</code> {c.subject}
              </li>
            ))}
          </ul>
        </>
      )}
      {request.reason && <div className="sh-muted">Reason: {request.reason}</div>}
    </div>
  );
}

function useAgentName(id: string | null): string {
  const node = useDashboard((s) => (id ? (s.nodes[id] as GraphNode | undefined) : undefined));
  if (!id) return 'you';
  return node?.name ?? id;
}

/** Approve and Reject for one pending request. */
export function DecideButtons({ request }: { request: PublishRequest }) {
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
        <Button size="sm" variant="primary" disabled={busy} onClick={() => void run(() => reposApi.approve(request.id))}>
          Approve
        </Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => void run(() => reposApi.reject(request.id))}>
          Reject
        </Button>
      </Row>
      <ErrorText error={error} />
    </>
  );
}

function RequestRow({ request }: { request: PublishRequest }) {
  const who = useAgentName(request.requested_by);
  const pending = request.status === 'pending';
  return (
    <li className="sh-row" data-testid={`request-${request.id}`}>
      <Row>
        <Badge tone={STATUS_TONE[request.status]}>{request.status}</Badge>
        <span className="sh-spacer" />
        <span className="sh-muted" title={request.created_at}>
          asked by {who} · {new Date(request.created_at).toLocaleString()}
        </span>
      </Row>
      <PublishDetails request={request} />
      {request.error && <div className="ad-error">{request.error}</div>}
      {request.output && <LinkedText text={request.output} />}
      {pending && <DecideButtons request={request} />}
    </li>
  );
}

export function RequestsSection({ recent = 10 }: { recent?: number }) {
  const requests = useRepos((s) => s.requests);
  const pending = requests.filter((r) => r.status === 'pending');
  const done = requests.filter((r) => r.status !== 'pending').slice(0, recent);
  return (
    <>
      {pending.length === 0 ? (
        <EmptyState>No publish request is waiting.</EmptyState>
      ) : (
        <ul className="sh-list" data-testid="pending-requests">
          {pending.map((r) => (
            <RequestRow key={r.id} request={r} />
          ))}
        </ul>
      )}
      {done.length > 0 && (
        <>
          <div className="rp-subtitle">Recent results</div>
          <ul className="sh-list" data-testid="recent-requests">
            {done.map((r) => (
              <RequestRow key={r.id} request={r} />
            ))}
          </ul>
        </>
      )}
    </>
  );
}

/**
 * On an attention item of kind `publish`: the request's details with Approve / Reject. They take
 * the place of the item's one-line summary, which shows only while the request is not (or no
 * longer) pending.
 */
export function PublishRequestActions({ itemId, summary }: { itemId: string; summary: ReactNode }) {
  const requests = useRepos((s) => s.requests);
  const loaded = useRepos((s) => s.loaded);
  useEffect(() => {
    wireReposEvents();
    if (!loaded) void useRepos.getState().load();
  }, [loaded]);
  const request = requests.find((r) => r.status === 'pending' && r.attention === itemId);
  if (!request) return <>{summary}</>;
  return (
    <div className="rp-attention">
      <PublishDetails request={request} />
      <DecideButtons request={request} />
    </div>
  );
}
