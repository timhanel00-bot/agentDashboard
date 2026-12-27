/**
 * The model catalogue (PLAN.md 11.11): per vendor (agent CLI) its models and their effort stages,
 * from `GET /api/models`. The catalogue never lists the CLI default; the pickers add it and
 * "Other…" (free text).
 */
import { useEffect, useState } from 'react';
import { api, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';
import { onEvent } from '../../app/store';

export type ModelCatalogue = Schemas['ModelCatalogue'];
export type Vendor = Schemas['Vendor'];
export type CatalogueModel = Schemas['CatalogueModel'];
export type EffortStage = Schemas['EffortStage'];

/** Vendors offered even when the catalogue cannot be loaded. */
export const CLAUDE_API = 'claude-api';
export const KNOWN_VENDORS = ['claude', CLAUDE_API, 'codex', 'opencode', 'blablador', 'kisski', 'openrouter', 'opper'];

let pending: Promise<ModelCatalogue> | null = null;
const listeners = new Set<(catalogue: ModelCatalogue) => void>();

/** Load the catalogue once per page (again with `fresh`, e.g. after an agent reported models). */
export function loadModels(fresh = false): Promise<ModelCatalogue> {
  if (!pending || fresh) {
    const request = unwrap(api.GET('/api/models'));
    pending = request;
    void request.then(
      (catalogue) => {
        if (pending === request) listeners.forEach((listener) => listener(catalogue));
      },
      () => {
        if (pending === request) pending = null;
      },
    );
  }
  return pending;
}

// The session reports its models after it starts, including after an agent restart.
onEvent('models.updated', () => {
  pending = null;
  if (listeners.size) void loadModels().catch(() => undefined);
});

export function useModelCatalogue(): ModelCatalogue | null {
  const [catalogue, setCatalogue] = useState<ModelCatalogue | null>(null);
  useEffect(() => {
    let live = true;
    listeners.add(setCatalogue);
    const request = loadModels();
    request.then(
      (c) => live && pending === request && setCatalogue(c),
      () => undefined, // the pickers fall back to the known vendors and free text
    );
    return () => {
      live = false;
      listeners.delete(setCatalogue);
    };
  }, []);
  return catalogue;
}

/** Vendor ids to offer: the catalogue's, the known ones, and `current` (never lost). */
export function vendorIds(catalogue: ModelCatalogue | null, current: string): string[] {
  return [...new Set([...(catalogue?.vendors.map((v) => v.id) ?? []), ...KNOWN_VENDORS, current])];
}

export function vendorOf(catalogue: ModelCatalogue | null, id: string): Vendor | undefined {
  return catalogue?.vendors.find((v) => v.id === id);
}

/**
 * The effort stages to offer for `model` of `vendor`: the vendor's default stages for the CLI
 * default (null), the model's own when it is listed, else every stage the vendor's models know.
 */
export function effortsFor(vendor: Vendor | undefined, model: string | null): EffortStage[] {
  if (!vendor) return [];
  if (!model) return vendor.default_efforts;
  const listed = vendor.models.find((m) => m.id === model);
  if (listed) return listed.efforts;
  const all = new Map<string, EffortStage>();
  for (const m of vendor.models) for (const e of m.efforts) if (!all.has(e.id)) all.set(e.id, e);
  return [...all.values()];
}

/**
 * After a saved change of a running agent: switch its session to the stored model and effort.
 * Returns what happened in words, or null when model and effort did not change.
 */
export async function applyModel(
  agentId: string,
  live: boolean,
  patch: { agent_cli?: string | null; model?: string | null; effort?: string | null },
  switching: boolean,
): Promise<string | null> {
  const changed = switching || 'model' in patch || 'effort' in patch || 'agent_cli' in patch;
  if (!changed || !live) return null;
  try {
    const result = await unwrap(
      api.POST('/api/agents/{agent_id}/model/apply', { params: { path: { agent_id: agentId } } }),
    );
    loadModels(true).catch(() => undefined); // the session may have reported models
    return result.detail;
  } catch (error) {
    if (switching) throw error;
    return 'Model and effort apply at the next start.';
  }
}

/** "claude · opus · high", "codex · default": what an agent runs, for cards and headers. */
export function modelText(agent: { agent_cli: string; model?: string | null; effort?: string | null }): string {
  const provider = agent.agent_cli === CLAUDE_API ? 'Claude API' : agent.agent_cli;
  return [provider, agent.model || 'default', agent.effort].filter(Boolean).join(' · ');
}
