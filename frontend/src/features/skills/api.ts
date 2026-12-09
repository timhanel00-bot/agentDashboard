/** Skill repository API (WP-D, PLAN 6.3 and 8) over the generated client, plus a small store. */
import { create } from 'zustand';
import { api, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';
import { onEvent } from '../../app/store';

export type Skill = Schemas['Skill'];
export type SkillDetail = Schemas['SkillDetail'];
export type SkillRevision = Schemas['SkillRevision'];
export type SkillFile = Schemas['SkillFile'];
export type SkillUser = Schemas['SkillUser'];
export type EffectiveSkill = Schemas['EffectiveSkill'];
export type ImportCandidate = Schemas['ImportCandidate'];
export type ImportOutcome = Schemas['ImportOutcome'];

const name = (n: string) => ({ params: { path: { name: n } } });

export const skillsApi = {
  list: () => unwrap(api.GET('/api/skills')),
  get: (n: string) => unwrap(api.GET('/api/skills/{name}', name(n))),
  create: (body: Schemas['SkillCreate']) => unwrap(api.POST('/api/skills', { body })),
  update: (n: string, body: Schemas['SkillUpdate']) =>
    unwrap(api.PUT('/api/skills/{name}', { ...name(n), body })),
  remove: (n: string) => unwrap(api.DELETE('/api/skills/{name}', name(n))),
  file: (n: string, path: string) =>
    unwrap(api.GET('/api/skills/{name}/file', { params: { path: { name: n }, query: { path } } })),
  history: (n: string) => unwrap(api.GET('/api/skills/{name}/history', name(n))),
  revision: (n: string, revision: string) =>
    unwrap(
      api.GET('/api/skills/{name}/history/{revision}', { params: { path: { name: n, revision } } }),
    ),
  revert: (n: string, revision: string, why = '') =>
    unwrap(api.POST('/api/skills/{name}/revert', { ...name(n), body: { revision, why } })),
  usage: (n: string) => unwrap(api.GET('/api/skills/{name}/usage', name(n))),
  effective: (nodeId: string) =>
    unwrap(api.GET('/api/effective-skills/{node_id}', { params: { path: { node_id: nodeId } } })),
  scan: (path: string) => unwrap(api.GET('/api/skills/import/scan', { params: { query: { path } } })),
  import: (body: Schemas['ImportRequest']) => unwrap(api.POST('/api/skills/import', { body })),
};

interface SkillsState {
  skills: Skill[];
  loaded: boolean;
  error: string | null;
  /** Bumped on every skill event so open views can refetch details. */
  version: number;
  refresh(): Promise<void>;
}

export const useSkills = create<SkillsState>((set) => ({
  skills: [],
  loaded: false,
  error: null,
  version: 0,
  async refresh() {
    try {
      const skills = await skillsApi.list();
      set((s) => ({ skills, loaded: true, error: null, version: s.version + 1 }));
    } catch (e) {
      set({ loaded: true, error: e instanceof Error ? e.message : String(e) });
    }
  },
}));

let wired = false;
/** Keep the list fresh: refetch on skill.* events (created, updated, deleted, synced). */
export function wireSkillEvents(): void {
  if (wired) return;
  wired = true;
  onEvent('skill', (event) => {
    if (event.type !== 'skill.synced') void useSkills.getState().refresh();
  });
}

/** A SKILL.md stub with valid frontmatter. */
export function skillStub(skillName: string, description: string): string {
  const desc = description.trim() || `Describe what ${skillName} does and when to use it.`;
  return `---\nname: ${skillName}\ndescription: ${desc}\n---\n\n# ${skillName}\n\nWrite the steps an agent follows here.\n`;
}

export const SKILL_NAME = /^[a-z0-9][a-z0-9-]{0,63}$/;
