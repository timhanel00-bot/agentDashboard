/**
 * Where a copied file or folder lands and what happens with it (PLAN.md 11.19): shared by the
 * Files tab's embed dialog and the preset dialog's files.
 */
import { Checkbox, Field, TextInput } from '../../ui';

export type SetupValue = { destination: string; fresh: boolean; run: string; setup: boolean };

export const NO_SETUP_OPTIONS: SetupValue = { destination: '', fresh: true, run: '', setup: true };

export function SetupOptions({
  value,
  onChange,
  fresh = true,
  setup = true,
}: {
  value: SetupValue;
  onChange: (next: SetupValue) => void;
  /** Offer "read anew for each agent" (host paths only). */
  fresh?: boolean;
  /** Offer "part of this node's setup" (nodes; a preset's files always are). */
  setup?: boolean;
}) {
  const set = (patch: Partial<SetupValue>) => onChange({ ...value, ...patch });
  return (
    <>
      <Field label="Put it at" hint="~/… is the agent's home, /workspace/… its workspace. A folder is merged into the folder there; empty: /workspace/embedded/.">
        {(id) => (
          <TextInput id={id} value={value.destination} placeholder="e.g. ~/.gitconfig, ~/.local, /workspace/tools" spellCheck={false}
            onChange={(e) => set({ destination: e.target.value })} />
        )}
      </Field>
      <Field label="Then run" hint="A shell command in the folder it landed in, as the agent's user; e.g. ./install.sh">
        {(id) => (
          <TextInput id={id} value={value.run} placeholder="optional" spellCheck={false} onChange={(e) => set({ run: e.target.value })} />
        )}
      </Field>
      {fresh && (
        <Checkbox label="Read it anew for each new agent (update the folder, e.g. git pull, and new agents get the update)"
          checked={value.fresh} onChange={(on) => set({ fresh: on })} />
      )}
      {setup && (
        <Checkbox label="Part of this node's setup: copies and presets made from it take it along"
          checked={value.setup} onChange={(on) => set({ setup: on })} />
      )}
    </>
  );
}
