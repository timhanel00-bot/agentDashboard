/** Capabilities in the create dialog: the same boxes as in the settings, for any new agent. */
import type { AgentDraft } from '../../app/registry';
import { CapabilityPicker } from './CapabilityPicker';
import { roleOf } from './settings';

export function CreateCapabilities({ draft, update }: { draft: AgentDraft; update: (patch: Partial<AgentDraft>) => void }) {
  const options = draft.options;
  return (
    <CapabilityPicker
      value={draft.capabilities ?? []}
      role={roleOf({ coordinator: options?.coordinator ?? false, manager: options?.manager ?? false })}
      onChange={(capabilities) => update({ capabilities: capabilities.sort() })}
    />
  );
}
