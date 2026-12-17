/**
 * A preset from a configured node (PLAN.md 11.19): drag an agent onto the preset palette, or
 * "Save as preset" in its actions. The preset takes the node's setup, the parts that make it
 * a template: model and thinking level (or that they inherit), role, capabilities, skills,
 * options, its setup files and bundles. Its workspace, session and uploaded files stay.
 */
import { create } from 'zustand';
import { api, unwrap } from '../../api/client';
import type { AgentNode, Schemas } from '../../api/types';
import { emptyDraft } from '../../app/CreateAgentDialog';
import { BASE_SKILLS } from '../inspector/settings';
import { usePresets } from '../palette/presets';
import { presetDraft, type PresetDraft } from './draft';

export type PresetFileEntry = Schemas['PresetFileEntry'];

interface PresetFromNodeState {
  /** The agent the dialog is open for. */
  nodeId: string | null;
  /** An agent is dragged over the preset palette. */
  hover: boolean;
  open: (nodeId: string) => void;
  close: () => void;
  setHover: (hover: boolean) => void;
}

export const usePresetFromNode = create<PresetFromNodeState>()((set, get) => ({
  nodeId: null,
  hover: false,
  open: (nodeId) => set({ nodeId, hover: false }),
  close: () => set({ nodeId: null }),
  setHover: (hover) => {
    if (get().hover !== hover) set({ hover });
  },
}));

/** The pointer of a canvas drag is over the preset palette. */
export function overPresetPalette(e: MouseEvent | TouchEvent): boolean {
  const point = 'changedTouches' in e ? e.changedTouches[0] : e;
  if (!point) return false;
  return document.elementsFromPoint?.(point.clientX, point.clientY).some((el) => el.closest('[data-preset-drop]')) ?? false;
}

export interface NodeAsPreset {
  draft: PresetDraft;
  /** What the node has that the preset does not take, one line each. */
  left: string[];
}

export async function presetFromNode(node: AgentNode): Promise<NodeAsPreset> {
  const [embeds, shares] = await Promise.all([
    unwrap(api.GET('/api/agents/{agent_id}/embeds', { params: { path: { agent_id: node.id } } })),
    unwrap(api.GET('/api/shares', { params: { query: { project: node.project } } })),
  ]);
  const left: string[] = [];
  const files: PresetFileEntry[] = [];
  for (const e of embeds) {
    if (!e.setup) {
      left.push(`${e.name}: not part of the node's setup`);
    } else if (e.source_kind === 'upload') {
      left.push(`${e.name}: uploaded, only on this node (choose it as a host path to take it along)`);
    } else if (e.mode === 'link') {
      left.push(`${e.name}: a link (share the folder in a bundle to take it along)`);
    } else {
      files.push({
        path: e.source,
        mode: e.mode === 'clone' ? 'clone' : 'copy',
        destination: e.destination ?? null,
        fresh: e.fresh,
        run: e.run,
      });
    }
  }
  const bundles = new Set<string>();
  for (const s of shares) {
    if (s.level !== 'task' || s.target !== node.id) continue;
    if (s.bundle) bundles.add(s.bundle);
    else left.push(`${s.name}: shared with this node alone (put it in a bundle to take it along)`);
  }
  const base = usePresets.getState().presets.find((p) => p.id === node.preset) ?? null;
  const look = presetDraft(base);
  const agent = emptyDraft({
    project: node.project,
    name: node.name,
    role_instructions: node.role_instructions,
    runtime: node.runtime,
    runtime_options: { ...(node.runtime_options as Record<string, unknown>) },
    capabilities: [...node.capabilities].sort(),
    skills: node.skills.filter((s) => !BASE_SKILLS.includes(s)),
    bundles: [...bundles],
    options: { ...node.options },
    ...(node.model_inherited === false && { agent_cli: node.agent_cli, model: node.model, model_inherited: false }),
    ...(node.thinking_inherited === false && { thinking: node.thinking ?? null, thinking_inherited: false }),
  });
  return {
    draft: {
      ...look,
      agent,
      description: base?.description ?? '',
      wake_interval_s: node.options.wake_interval_s,
      wake_prompt: node.options.wake_prompt,
      wake_for_bridges: node.options.wake_for_bridges,
      rank: node.options.rank ?? null,
      spawns: node.options.spawns ?? null,
      files,
      logo: undefined,
    },
    left,
  };
}
