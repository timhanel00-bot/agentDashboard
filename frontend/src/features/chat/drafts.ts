/**
 * Unsent prompts per agent. The composer unmounts whenever another node or view is selected;
 * the draft stays here (and in localStorage, so a reload keeps it too) until it is sent.
 */
import { create } from 'zustand';
import { persist } from 'zustand/middleware';

interface DraftsState {
  drafts: Record<string, string>;
  setDraft(agentId: string, text: string): void;
}

export const useDrafts = create<DraftsState>()(
  persist(
    (set) => ({
      drafts: {},
      setDraft(agentId, text) {
        set((s) => {
          const drafts = { ...s.drafts };
          if (text) drafts[agentId] = text;
          else delete drafts[agentId];
          return { drafts };
        });
      },
    }),
    { name: 'agent-dashboard.drafts' },
  ),
);
