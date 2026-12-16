/**
 * What agents holding `bridges.spawn` ask for (PLAN.md 7.2). The card shows exactly what would
 * happen, so that Approve means that and nothing else: the agent's capability is the first
 * factor, the user's approval the second.
 */
import { useEffect, useState } from 'react';
import type { GraphNode } from '../../api/types';
import { useDashboard } from '../../app/store';
import { Badge, Button, ErrorText, Row, TextInput } from '../../ui';
import { bridgeRequestsApi, pendingRequests, useBridgeRequests, wireBridgeRequests, type BridgeRequest } from './requests';

function useName(id: string): string {
  return useDashboard((s) => (s.nodes[id] as GraphNode | undefined)?.name ?? id);
}

function idleText(seconds: number): string {
  if (!seconds) return 'never';
  if (seconds % 86400 === 0) return `after ${seconds / 86400} d unused`;
  if (seconds % 3600 === 0) return `after ${seconds / 3600} h unused`;
  return `after ${seconds} s unused`;
}

export function requestTitle(r: BridgeRequest): string {
  if (r.action === 'open') return `Open ${r.target_name || r.target}`;
  if (r.action === 'manage') return `Let it manage ${r.machine_name || r.machine}`;
  if (r.action === 'create') return `New environment ${r.environment?.name ?? r.target}`;
  return `Remove ${r.target_name || r.target}`;
}

/** One approval for a machine: what it allows from then on, and what stays the user's. */
function Manage({ request: r, agent, machine }: { request: BridgeRequest; agent: string; machine: string }) {
  const nodes = useDashboard((s) => s.nodes);
  const inspects = useDashboard((s) => {
    const node = s.nodes[r.requested_by] as GraphNode | undefined;
    return node?.kind === 'agent' && node.capabilities.includes('bridges.inspect');
  });
  const agents = r.covers.map((id) => (nodes[id] as GraphNode | undefined)?.name ?? id);
  const today = r.units.length && agents.length ? ` (today ${r.units.join(', ')} for ${agents.join(', ')})` : ' (today: none)';
  return (
    <>
      <div>
        Manage the bridges of <strong>{machine}</strong> for {r.scope_name}, approved once. {agent} may then, without asking you again:
      </div>
      <ul className="ad-bridge-request__fields">
        <li>
          open and close every bridge of {machine} that you offer to agents in its scope, now or later
          <span className="ad-muted">{today}</span>
        </li>
        {inspects && <li>use them itself, to look at load and free space</li>}
        {r.slurm_jobs !== null && (
          <li>
            open units that run in Slurm jobs: each task may submit up to {r.slurm_jobs} private job{r.slurm_jobs === 1 ? '' : 's'}
          </li>
        )}
      </ul>
      <div>You still decide what is offered, and new or removed environments ask you every time.</div>
    </>
  );
}

/** Everything the request would do, in words. */
export function BridgeRequestDetails({ request: r }: { request: BridgeRequest }) {
  const asker = useName(r.requested_by);
  const forAgent = useName(r.for_agent);
  const nodes = useDashboard((s) => s.nodes);
  const machine = r.machine_name || r.machine;
  const env = r.environment;
  return (
    <div className="ad-bridge-request__details">
      <div>
        <strong>{asker}</strong> asks{r.for_agent !== r.requested_by && <> for <strong>{forAgent}</strong></>}:
      </div>
      {r.action === 'open' && (
        <div>
          Open the bridge <strong>{r.target_name || r.target}</strong> (<code>{r.target}</code>) on the machine {machine} for {forAgent}. It is
          offered there; only this task gets it open.
        </div>
      )}
      {r.action === 'open' && r.slurm_jobs !== null && (
        <div>
          It runs in Slurm jobs on the cluster: {forAgent} uses the unit&apos;s shared job and may submit up to {r.slurm_jobs} private job
          {r.slurm_jobs === 1 ? '' : 's'} of its own.
        </div>
      )}
      {r.action === 'manage' && <Manage request={r} agent={asker} machine={machine} />}
      {r.action === 'create' && env && (
        <>
          <div>
            A new environment <strong>{env.name}</strong> (<code>{r.target}</code>) on the machine {machine}:
          </div>
          <ul className="ad-bridge-request__fields">
            <li>
              Image: <code>{env.image ?? `as ${machine}`}</code>
            </li>
            <li>GPUs: {env.gpus ? env.gpus.join(', ') || 'none' : `as ${machine}`}</li>
            <li>Idle stop: {idleText(env.idle_stop)}</li>
          </ul>
          <div>
            The host adds it, offers it to {forAgent} only, and opens it for {forAgent}.
          </div>
        </>
      )}
      {r.action === 'delete' && (
        <div>
          Remove the environment <strong>{r.target_name || r.target}</strong> (<code>{r.target}</code>) on the machine {machine}, which an earlier
          request made for {forAgent}.
          {r.closes.length > 0 && <> It closes for {r.closes.map((id) => (nodes[id] as GraphNode | undefined)?.name ?? id).join(', ')}.</>} Its
          container and files stay on the host.
        </div>
      )}
      {r.reason && (
        <figure className="ad-bridge-request__reason">
          <figcaption className="ad-muted">Reason, in the agent&apos;s words</figcaption>
          <blockquote>{r.reason}</blockquote>
        </figure>
      )}
      <div className="ad-muted">
        {r.action === 'manage'
          ? 'Nothing happens before you approve. Revoke it at any time in the Compute view, on the machine or the agent.'
          : "Second factor: your approval. The agent's capability only lets it ask; nothing happens before you approve, and exactly this happens after."}
      </div>
    </div>
  );
}

/** Approve (with the machine's login factor when it needs one) or reject. */
function Decide({ request: r }: { request: BridgeRequest }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [factor, setFactor] = useState('');
  const machine = r.machine_name || r.machine;
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
      await useBridgeRequests.getState().load();
    } catch (e) {
      setError(e);
    } finally {
      setFactor(''); // used once, kept nowhere: also not in the form
      setBusy(false);
    }
  };
  return (
    <>
      {r.needs_factor && (
        <div className="ad-bridge-request__factor">
          <div className="ad-muted">
            {machine} asks for a password or one-time code at login. Type it to log in with your approval; it is passed on once and kept
            nowhere. Left empty, the agent&apos;s Bridge menu asks for it afterwards.
          </div>
          <TextInput
            type="password"
            autoComplete="one-time-code"
            aria-label={`Second factor for ${machine}`}
            placeholder="one-time code or password"
            value={factor}
            disabled={busy}
            onChange={(e) => setFactor(e.target.value)}
          />
        </div>
      )}
      <Row>
        <Button
          size="sm"
          variant="primary"
          disabled={busy}
          onClick={() => void run(() => bridgeRequestsApi.approve(r.id, r.needs_factor ? factor : undefined))}
        >
          Approve: {requestTitle(r)}
        </Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => void run(() => bridgeRequestsApi.reject(r.id))}>
          Reject
        </Button>
      </Row>
      <ErrorText error={error} />
    </>
  );
}

function useRequestsLoaded() {
  const loaded = useBridgeRequests((s) => s.loaded);
  useEffect(() => {
    wireBridgeRequests();
    if (!loaded) void useBridgeRequests.getState().load().catch(() => undefined);
  }, [loaded]);
}

/** On an attention item of kind `bridge`: what would happen, with the buttons. */
export function BridgeRequestActions({ itemId }: { itemId: string }) {
  useRequestsLoaded();
  const request = useBridgeRequests((s) => s.requests.find((r) => r.state === 'pending' && r.attention === itemId));
  if (!request) return null;
  return (
    <div className="ad-bridge-request">
      <BridgeRequestDetails request={request} />
      <Decide request={request} />
    </div>
  );
}

/** In an agent's Bridge fold-out: the requests that wait for the user about this agent. */
export function PendingBridgeRequests({ agentId }: { agentId: string }) {
  useRequestsLoaded();
  const requests = useBridgeRequests((s) => s.requests);
  const mine = pendingRequests(requests).filter((r) => r.for_agent === agentId || r.requested_by === agentId);
  if (!mine.length) return null;
  return (
    <div className="ad-bridge__note">
      {mine.map((r) => (
        <div key={r.id} className="ad-bridge__target">
          <Badge tone="warning">waits for you</Badge>
          <span>{requestTitle(r)}</span>
        </div>
      ))}
      <Button size="sm" variant="ghost" onClick={() => useDashboard.getState().openView('attention')}>
        Decide in Attention
      </Button>
    </div>
  );
}

/** How many requests wait in the shown project (the Compute view's banner). */
export function usePendingCount(): number {
  useRequestsLoaded();
  return useBridgeRequests((s) => pendingRequests(s.requests).length);
}
