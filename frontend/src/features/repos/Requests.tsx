/** Publish requests: pending ones with Approve / Reject, finished ones with the forge output. */
import { useEffect, useState } from 'react';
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
  const repo = useRepos((s) => s.repos.find((r) => r.id === request.repo_id));
  const pending = request.status === 'pending';
  return (
    <li className="sh-row" data-testid={`request-${request.id}`}>
      <Row>
        <strong>{repo?.name ?? request.repo_id}</strong>
        <span>
          <code>{request.source}</code> to <code>{request.target}</code>
        </span>
        {request.force && <Badge tone="danger">forced</Badge>}
        <Badge tone={STATUS_TONE[request.status]}>{request.status}</Badge>
        <span className="sh-spacer" />
        <span className="sh-muted" title={request.created_at}>
          asked by {who} · {new Date(request.created_at).toLocaleString()}
        </span>
      </Row>
      {pending && request.commits.length > 0 && (
        <ul className="rp-commits">
          {request.commits.map((c) => (
            <li key={c.sha}>
              <code>{c.sha.slice(0, 8)}</code> {c.subject}
            </li>
          ))}
        </ul>
      )}
      {request.reason && <div className="sh-muted">Reason: {request.reason}</div>}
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

/** On an attention item of kind `publish`: Approve / Reject when the agent has a pending request. */
export function PublishRequestActions({ agentId }: { agentId: string }) {
  const requests = useRepos((s) => s.requests);
  const loaded = useRepos((s) => s.loaded);
  useEffect(() => {
    wireReposEvents();
    if (!loaded) void useRepos.getState().load();
  }, [loaded]);
  const request = requests.find((r) => r.status === 'pending' && r.requested_by === agentId);
  if (!request) return null;
  return (
    <div className="rp-attention">
      <div className="sh-muted">
        <code>{request.source}</code> to <code>{request.target}</code>
        {request.force ? ' (forced)' : ''}, {request.commits.length} commit(s)
      </div>
      {request.reason && <div className="sh-muted">Reason: {request.reason}</div>}
      <DecideButtons request={request} />
    </div>
  );
}
