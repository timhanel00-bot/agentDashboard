/** Bridges: the registry, what each scope is offered, and what each agent has open (PLAN.md 7.2). */
import { useEffect } from 'react';
import { create } from 'zustand';
import { api, ApiError, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';
import { confirmed } from '../../app/confirmed';
import { onEvent } from '../../app/store';
import { unitColours } from './units';

export type AgentBridge = Schemas['AgentBridge'];
export type BridgeTargets = Schemas['BridgeTargets'];
export type TargetState = Schemas['TargetState'];
export type NewTarget = Schemas['NewTarget'];
export type Bridge = Schemas['Bridge'];
export type ScopeRef = Schemas['ScopeRef'];
export type ScopeBridge = Schemas['ScopeBridge'];
export type ScopeState = Schemas['ScopeState'];

interface BridgeStore {
  byAgent: Record<string, AgentBridge>;
  targets: BridgeTargets | null;
  /** Grows whenever offers, names or open bridges changed: what is shown loads again. */
  revision: number;
  /** Palette slot of every unit (machines and environments), the same everywhere. */
  colours: Record<string, number>;
  /** The revision `colours` belongs to. */
  coloursAt: number;
  load(agentId: string): Promise<void>;
  loadTargets(): Promise<void>;
  set(status: AgentBridge): void;
}

export const useBridge = create<BridgeStore>()((set) => ({
  byAgent: {},
  targets: null,
  revision: 0,
  colours: {},
  coloursAt: -1,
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

const bump = () => useBridge.setState((s) => ({ revision: s.revision + 1 }));

let wired = false;
export function wireBridgeEvents(): void {
  if (wired) return;
  wired = true;
  onEvent('bridge.state', (event) => useBridge.getState().set(event.data as AgentBridge));
  onEvent('bridges.changed', () => bump());
}

/**
 * Open or close a bridge for one agent. Opening is always the user's own click, per agent; it
 * works for the running session. Returns `needsSetup` when the project or container must get the
 * client kit and Shield grant first (confirm, then call again with `setup`).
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
 * Add a bridge to the gateway; it connects when it is opened for an agent. Returns
 * `needsRestart` when the gateway must restart first (confirm, then call with `restart_gateway`).
 */
export async function addBridge(target: NewTarget): Promise<{ needsRestart: boolean }> {
  try {
    await unwrap(api.POST('/api/bridges', { body: target }));
    bump();
    return { needsRestart: false };
  } catch (e) {
    if (e instanceof ApiError && e.status === 409 && e.message.includes('"needs_restart":true')) {
      return { needsRestart: true };
    }
    throw e;
  }
}

const bridge = (id: string) => ({ params: { path: { bridge_id: id } } });

export async function loadBridges(): Promise<Bridge[]> {
  const bridges = await unwrap(api.GET('/api/bridges'));
  noteUnits(bridges.map((b) => b.id));
  return bridges;
}

/** Every unit id is known from a full list (the registry, a scope, the topology): colours follow. */
export function noteUnits(ids: string[]): void {
  const revision = useBridge.getState().revision;
  useBridge.setState({ colours: unitColours(ids), coloursAt: revision });
}

let fetchingColours: Promise<unknown> | null = null;

/** The palette slot of a unit; loads the list of units once per change when nothing did. */
export function useUnitColour(id: string): number | undefined {
  const colour = useBridge((s) => s.colours[id]);
  const stale = useBridge((s) => s.coloursAt !== s.revision);
  useEffect(() => {
    if (!stale || fetchingColours) return;
    fetchingColours = loadBridges()
      .catch(() => undefined)
      .finally(() => {
        fetchingColours = null;
      });
  }, [stale]);
  return colour;
}

export async function loadScope(scope: string) {
  const data = await unwrap(api.GET('/api/bridge/scope', { params: { query: { scope } } }));
  noteUnits(data.bridges.map((b) => b.id));
  return data;
}

export const loadScopeTree = (id: string) => unwrap(api.GET('/api/bridges/{bridge_id}/scopes', bridge(id)));

export async function removeBridge(id: string): Promise<void> {
  await unwrap(api.DELETE('/api/bridges/{bridge_id}', bridge(id)));
  bump();
}

export async function renameBridge(id: string, name: string): Promise<void> {
  await unwrap(api.PATCH('/api/bridges/{bridge_id}', { ...bridge(id), body: { name } }));
  bump();
}

/** Offer a bridge at a scope, or leave the scope out. Opens nothing. */
export async function setOffer(id: string, name: string, scope: string, offered: boolean): Promise<void> {
  const title = offered ? `Offer ${name} here?` : `Leave this out of ${name}?`;
  await confirmed(title, offered ? 'Offer' : 'Leave out', (confirm) =>
    unwrap(api.PUT('/api/bridges/{bridge_id}/offer', { ...bridge(id), body: { scope, offered, confirm } })),
  );
  bump();
}

/** A shell in the bridge's container, in a terminal window on this computer. */
export const openBridgeTerminal = (id: string) => unwrap(api.POST('/api/bridges/{bridge_id}/open-terminal', bridge(id)));

/** Host names of the user's SSH configuration. The dashboard reads the file only for this call. */
export async function readSshHosts(): Promise<string[]> {
  return (await unwrap(api.POST('/api/bridge/ssh-hosts'))).hosts;
}

export type ProjectBridgeResult = Schemas['ProjectBridgeResult'];

/** What the user confirms before the bridge is added to the project (PLAN.md 7.2). */
export const SETUP_CONFIRM_TEXT =
  "This gives the project's containers the computeMCP client and network access (Shield grant) to the gateway. It opens no connection by itself: each agent connects with its own access token, only to the bridges you open for it. " +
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
