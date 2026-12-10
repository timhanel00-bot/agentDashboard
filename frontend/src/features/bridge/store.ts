/** Bridge state per agent (PLAN.md 7.2), kept current by `bridge.state` events. */
import { create } from 'zustand';
import { api, ApiError, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';
import { onEvent } from '../../app/store';

export type AgentBridge = Schemas['AgentBridge'];
export type BridgeTargets = Schemas['BridgeTargets'];
export type TargetState = Schemas['TargetState'];
export type NewTarget = Schemas['NewTarget'];

interface BridgeStore {
  byAgent: Record<string, AgentBridge>;
  targets: BridgeTargets | null;
  load(agentId: string): Promise<void>;
  loadTargets(): Promise<void>;
  set(status: AgentBridge): void;
}

export const useBridge = create<BridgeStore>()((set) => ({
  byAgent: {},
  targets: null,
  async load(agentId) {
    const status = await unwrap(api.GET('/api/agents/{agent_id}/bridge', { params: { path: { agent_id: agentId } } }));
    set((s) => ({ byAgent: { ...s.byAgent, [agentId]: status } }));
  },
  async loadTargets() {
    const targets = await unwrap(api.GET('/api/bridge/targets'));
    set({ targets });
  },
  set(status) {
    set((s) => ({ byAgent: { ...s.byAgent, [status.agent]: status } }));
  },
}));

let wired = false;
export function wireBridgeEvents(): void {
  if (wired) return;
  wired = true;
  onEvent('bridge.state', (event) => useBridge.getState().set(event.data as AgentBridge));
}

/**
 * Tick (open) or untick (close) a target. Ticking enrolls the agent's computeMCP client (the
 * click is the approval); unticking revokes it. Returns `needsSetup` when the project must get
 * the client kit and Shield grant first (confirm, then call again with `setup`).
 */
export async function toggleTarget(
  agentId: string,
  target: string,
  on: boolean,
  setup = false,
): Promise<{ needsSetup: boolean }> {
  const path = { agent_id: agentId, target };
  try {
    const status = on
      ? await unwrap(api.POST('/api/agents/{agent_id}/bridge/{target}/open', { params: { path, query: { setup } } }))
      : await unwrap(api.POST('/api/agents/{agent_id}/bridge/{target}/close', { params: { path } }));
    useBridge.getState().set(status);
    return { needsSetup: false };
  } catch (e) {
    if (on && e instanceof ApiError && e.status === 409 && e.message.includes('"needs_setup":true')) {
      return { needsSetup: true };
    }
    throw e;
  }
}

/** Log a target in with the second factor typed into the panel; it is never stored. */
export async function submitFactor(agentId: string, target: string, factor: string): Promise<void> {
  const status = await unwrap(
    api.POST('/api/agents/{agent_id}/bridge/{target}/factor', {
      params: { path: { agent_id: agentId, target } },
      body: { factor },
    }),
  );
  useBridge.getState().set(status);
}

/** Install, configure and start the computeMCP gateway on this host (once per host). */
export async function setUpGateway(): Promise<void> {
  const targets = await unwrap(api.POST('/api/bridge/setup'));
  useBridge.setState({ targets });
}

/**
 * Add a compute target to the gateway; it connects when it is ticked for an agent. Returns
 * `needsRestart` when the gateway must restart first (confirm, then call with `restart_gateway`).
 */
export async function addTarget(target: NewTarget): Promise<{ needsRestart: boolean }> {
  try {
    const targets = await unwrap(api.POST('/api/bridge/targets', { body: target }));
    useBridge.setState({ targets });
    return { needsRestart: false };
  } catch (e) {
    if (e instanceof ApiError && e.status === 409 && e.message.includes('"needs_restart":true')) {
      return { needsRestart: true };
    }
    throw e;
  }
}

export async function removeTarget(target: string): Promise<void> {
  const targets = await unwrap(api.DELETE('/api/bridge/targets/{target}', { params: { path: { target } } }));
  useBridge.setState({ targets });
}

/** Host names of the user's SSH configuration. The dashboard reads the file only for this call. */
export async function readSshHosts(): Promise<string[]> {
  return (await unwrap(api.POST('/api/bridge/ssh-hosts'))).hosts;
}

export type ProjectBridgeResult = Schemas['ProjectBridgeResult'];

/** What the user confirms before the bridge is added to the project (PLAN.md 7.2). */
export const SETUP_CONFIRM_TEXT =
  "This gives the project's containers the computeMCP client and network access (Shield grant) to the gateway. It opens no connection by itself: each agent connects with its own access token, only to the targets ticked for it. " +
  'Containers that already exist get the bridge only after they are recreated.';

/** Added when the confirmation comes from one agent's panel or checkbox. */
export const RECREATE_TEXT =
  "This agent's container is recreated: now if it runs (the agent restarts and resumes its conversation), otherwise at its next start. Then the bridge opens.";

/**
 * Turn the bridge (client kit mount, Shield grant) of a dashboard-made project on or off. With `agentId` (the panel's
 * agent) that agent is restarted with a fresh container when it runs; the others get one at
 * their next start.
 */
export async function setProjectBridge(
  projectId: string,
  enabled: boolean,
  agentId?: string,
): Promise<ProjectBridgeResult> {
  const result = await unwrap(
    api.POST('/api/projects/{project_id}/bridge', {
      params: { path: { project_id: projectId } },
      body: { enabled, agent: agentId ?? null },
    }),
  );
  if (agentId) await useBridge.getState().load(agentId);
  return result;
}

/** Shown state with its age when it is not fresh, e.g. `Open · 40 s ago`. */
export function stateLabel(t: TargetState): string {
  const stale = t.observed !== t.state || (t.age_s ?? 0) > 15;
  if (!stale || t.age_s == null) return t.state;
  const age = t.age_s < 120 ? `${Math.round(t.age_s)} s` : `${Math.round(t.age_s / 60)} min`;
  return `${t.state} · ${age} ago`;
}

export const toneOf = (state: string): 'success' | 'warning' | 'neutral' =>
  state === 'Open' ? 'success' : state === 'Unavailable' ? 'warning' : 'neutral';
