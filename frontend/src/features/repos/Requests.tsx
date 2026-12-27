/** Publish requests: pending ones with Approve / Reject, finished ones with the forge output. */
import { type ReactNode, useState } from 'react';
import type { GraphNode } from '../../api/types';
import { useDashboard } from '../../app/store';
import { Badge, Button, EmptyState, ErrorText, Row } from '../../ui';
import { andReload, findRepo, reposApi, useItemRequest, useRepos } from './api';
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
  if (request.delete) return <Badge tone="danger">DELETE forge branch</Badge>;
  switch (request.push) {
    case 'new':
      return <Badge tone="warning">New branch on the forge · may recreate a deleted branch</Badge>;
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
  const repo = useRepos((s) => findRepo(s, request.repo_id));
  // Use only the saved route. An entry can change URL after an approval.
  const project = [request.forge_host, request.forge_project].filter(Boolean).join('/');
  const location = project || (request.destination_key ? repo?.name ?? request.repo_id : 'Project not recorded');
  const overwrites = request.overwrites;
  const pending = request.status === 'pending';
  return (
    <div className="rp-publish" data-testid={`publish-${request.id}`}>
      {pending && request.delete && (request.role === 'upstream' || request.role === 'unclassified') && (
        <div className="ad-error" role="alert">
          <strong>{request.role === 'upstream' ? 'Upstream repository' : 'Unclassified repository'}</strong>
          {' · '}Approving deletes this branch on the forge for everyone. Verify the project and branch below.
        </div>
      )}
      <dl className="rp-publish__facts">
        <dt>Repo</dt>
        <dd>
          <strong>{repo?.name ?? request.repo_id}</strong>
          {request.role && request.role !== 'unclassified' && <span> · {request.role}</span>}
        </dd>
        {!request.delete && (
          <>
            <dt>From</dt>
            <dd>
              <span className="sh-muted">Dashboard mirror · </span>
              <code>{location}:{branchName(request.source)}</code>
            </dd>
          </>
        )}
        <dt>{request.delete ? 'Delete' : 'To'}</dt>
        <dd>
          <span className="sh-muted">Forge · </span>
          <code>{location}:{request.target}</code>
          {isProtected(repo?.protected, request.target) && (
            <>
              {' '}
              <Badge tone="warning">protected</Badge>
            </>
          )}
        </dd>
        {request.account && <><dt>As</dt><dd><strong>{request.account}</strong></dd></>}
        {request.sha && <><dt>Commit</dt><dd><code>{request.sha.slice(0, 12)}</code></dd></>}
        {request.expected_sha && !request.delete && (
          <><dt>Expected tip</dt><dd><code>{request.expected_sha.slice(0, 12)}</code></dd></>
        )}
        <dt>Scope</dt>
        <dd>{request.scope === 'route' ? 'This route only' : 'This request only'}</dd>
        <dt>Action</dt>
        <dd className="rp-publish__kind">
          <PushBadge request={request} />
          {!request.delete && (
            <Badge title="Publishing only pushes the branch; a pull or merge request is a separate request">
              No pull request is opened
            </Badge>
          )}
        </dd>
      </dl>
      {pending && !request.delete && request.commits.length > 0 && (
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
  const repo = useRepos((s) => findRepo(s, request.repo_id));
  const legacy = !request.destination_key || request.expected_sha == null;
  const allowRoute = !legacy && repo && request.requested_by && !request.force && !request.delete &&
    ['new', 'fast_forward'].includes(request.push) && repo.default_branch !== request.target &&
    !isProtected(repo.protected, request.target);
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
      {legacy && <p className="ad-error">This request lacks a pinned destination or branch state. Reject it and request a fresh push.</p>}
      <Row>
        <Button size="sm" variant="primary" disabled={busy || legacy} onClick={() => void run(() => reposApi.approve(request.id))}>
          {request.delete ? 'Delete branch once' : 'Approve once'}
        </Button>
        {allowRoute && (
          <Button size="sm" disabled={busy} onClick={() => void run(() => reposApi.approve(request.id, 'route'))}>
            Approve this route
          </Button>
        )}
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => void run(() => reposApi.reject(request.id))}>
          Reject
        </Button>
      </Row>
      {allowRoute && <p className="sh-muted">
        Route approval allows this agent to repeat fast-forward pushes from this source to this branch
        without asking. Force, recreation, deletion and merge requests need separate approval.
        Revoke in Repos.
      </p>}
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
        <Badge tone={STATUS_TONE[request.status]}>{request.delete && request.status === 'published' ? 'deleted' : request.status}</Badge>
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
  const request = useItemRequest('requests', itemId);
  if (!request) return <>{summary}</>;
  return (
    <div className="rp-attention">
      <PublishDetails request={request} />
      <DecideButtons request={request} />
    </div>
  );
}
