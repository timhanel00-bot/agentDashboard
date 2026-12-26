/** The agent programs (Claude Code, Codex, ...) and their updates, kept current by `terok.programs`. */
import { useEffect } from 'react';
import { create } from 'zustand';
import { api, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';
import { onEvent, useDashboard } from '../../app/store';

export type Program = Schemas['ProgramStatus'];
export type ProgramAction = 'update' | 'discard' | 'previous';

interface ProgramsState {
  programs: Program[] | null;
  set(programs: Program[]): void;
}

export const usePrograms = create<ProgramsState>()((set) => ({
  programs: null,
  set: (programs) => set({ programs }),
}));

/** Load them with every connection to the server, and follow the changes. */
export function useProgramsLoaded() {
  const connection = useDashboard((s) => s.connection);
  useEffect(() => {
    if (connection !== 'open') return;
    void unwrap(api.GET('/api/runtimes/terok/programs')).then(usePrograms.getState().set, () => undefined);
    const off = onEvent('terok.programs', (event) => usePrograms.getState().set(event.data as Program[]));
    return () => void off();
  }, [connection]);
}

export async function changeProgram(provider: string, action: ProgramAction) {
  usePrograms.getState().set(
    await unwrap(api.POST('/api/runtimes/terok/programs/{provider}/{action}', { params: { path: { provider, action } } })),
  );
}

export async function checkPrograms() {
  usePrograms.getState().set(await unwrap(api.POST('/api/runtimes/terok/programs/check')));
}
