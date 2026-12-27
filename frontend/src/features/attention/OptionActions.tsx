/** On an attention item of kind `option`: switch the missing capability option on for the agent. */
import { useState } from 'react';
import { api, unwrap } from '../../api/client';
import type { GraphNode } from '../../api/types';
import { Button, ErrorText } from '../../ui';
import { toggleCapability } from '../inspector/CapabilityPicker';
import { MANAGER_CAPABILITIES } from '../inspector/settings';

export const optionIn = (summary: string): string | null => /\[option ([a-z.]+)\]$/.exec(summary)?.[1] ?? null;

export function OptionActions({ agent: node, summary }: { agent: GraphNode | undefined; summary: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const option = optionIn(summary);
  if (!option || node?.kind !== 'agent') return null;
  const held = node.options.manager ? MANAGER_CAPABILITIES : [];
  const switchOn = async () => {
    setBusy(true);
    setError(null);
    try {
      await unwrap(
        api.PATCH('/api/nodes/{node_id}', {
          params: { path: { node_id: node.id } },
          body: { capabilities: toggleCapability(node.capabilities, option, true, held).sort() },
        }),
      );
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div>
      <Button size="sm" variant="primary" disabled={busy} onClick={() => void switchOn()}>
        Switch on {option}
      </Button>
      <ErrorText error={error} />
    </div>
  );
}
