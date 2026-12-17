/** The preset dialog's form: the new agent it describes, plus what only a preset has. */
import type { Schemas } from '../../api/types';
import { emptyDraft } from '../../app/CreateAgentDialog';
import type { AgentDraft } from '../../app/registry';
import { draftFromPreset } from '../inspector/settings';
import { CLAUDE_API } from '../models/catalogue';
import type { PresetInfo } from './api';

export interface PresetDraft {
  /** The fields shared with the create dialog. */
  agent: AgentDraft;
  description: string;
  icon: string;
  colour: string;
  wake_interval_s: number;
  wake_prompt: string;
  wake_for_bridges: boolean;
  rank: PresetInfo['rank'];
  /** Null: no limit. */
  spawns: string[] | null;
  /** A new logo as a data URL, null: none; undefined: as saved. */
  logo?: string | null;
  /** Host files each new agent gets in its environment. */
  files: Schemas['PresetFileEntry'][];
}

export const MAX_LOGO_BYTES = 512 * 1024;

export function presetDraft(preset: PresetInfo | null): PresetDraft {
  const agent = emptyDraft(preset ? { ...draftFromPreset(preset), name: preset.name, bundles: preset.bundles } : {});
  return {
    agent,
    description: preset?.description ?? '',
    icon: preset?.icon ?? 'bot',
    colour: preset?.colour ?? 'slate',
    wake_interval_s: preset?.wake_interval_s ?? 0,
    wake_prompt: preset?.wake_prompt ?? '',
    wake_for_bridges: preset?.wake_for_bridges ?? false,
    rank: preset?.rank ?? null,
    spawns: preset?.spawns ?? null,
    files: preset?.files.map((f) => ({ ...f })) ?? [],
  };
}

/** Put the description above the role instructions, unless they already hold it. */
export function withDescription(instructions: string, description: string): string {
  const text = description.trim();
  if (!text || instructions.includes(text)) return instructions;
  return instructions.trim() ? `${text}\n\n${instructions}` : text;
}

/** The request that saves the draft; what the dialog does not show stays as in `preset`. */
export function presetBody({ agent, ...draft }: PresetDraft, preset: PresetInfo | null): Schemas['PresetWrite'] {
  // Provider and model, and thinking level, inherit unless named (`model_inherited` false).
  const ownModel = agent.model_inherited === false;
  const ownThinking = agent.thinking_inherited === false;
  const claudeApi = ownModel && agent.agent_cli === CLAUDE_API;
  return {
    ...(preset && { order: preset.order }),
    icon: draft.icon,
    colour: draft.colour,
    wake_interval_s: Math.max(0, Math.round(draft.wake_interval_s) || 0),
    wake_prompt: draft.wake_prompt,
    wake_for_bridges: draft.wake_for_bridges,
    rank: draft.rank,
    spawns: draft.spawns,
    name: agent.name.trim(),
    description: draft.description.trim(),
    instructions: agent.role_instructions ?? '',
    runtime: claudeApi ? 'terok' : (agent.runtime ?? null),
    runtime_options: agent.runtime_options ?? {},
    capabilities: agent.capabilities ?? [],
    skills: agent.skills ?? [],
    bundles: agent.bundles ?? [],
    files: draft.files.map((f) => ({ ...f, destination: f.destination?.trim() || null, run: f.run?.trim() ?? '' })),
    coordinator: agent.options?.coordinator ?? false,
    manager: agent.options?.manager ?? false,
    plan_mode: agent.options?.plan_mode ?? false,
    ...(ownModel && { agent_cli: agent.agent_cli, model: agent.model }),
    ...(ownThinking && { thinking: agent.thinking ?? null }),
    ...(draft.logo !== undefined && { logo: draft.logo && draft.logo.slice(draft.logo.indexOf(',') + 1) }),
  };
}

/** Read a chosen logo. The server checks what it really is; this only saves a useless upload. */
export function readLogo(file: File): Promise<string> {
  if (!/\.(png|svg)$/i.test(file.name)) return Promise.reject(new Error('The logo must be a PNG or SVG file.'));
  if (file.size > MAX_LOGO_BYTES) return Promise.reject(new Error(`The logo is larger than ${MAX_LOGO_BYTES / 1024} KiB.`));
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(new Error('The logo could not be read.'));
    reader.readAsDataURL(file);
  });
}

/** The first sentence of a text, and the rest ('' when there is none). */
export function splitSentence(text: string): [string, string] {
  const end = /[.!?](?=\s+[A-Z])/.exec(text);
  return end ? [text.slice(0, end.index + 1), text.slice(end.index + 1).trim()] : [text, ''];
}
