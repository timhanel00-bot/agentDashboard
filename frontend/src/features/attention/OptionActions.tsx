/** On an attention item of kind `option`: switch the missing capability option on for the agent. */
import { useState } from 'react';
import { api, unwrap } from '../../api/client';
import type { GraphNode } from '../../api/types';
import { useDashboard } from '../../app/store';
import { Button, ErrorText } from '../../ui';
import { toggleCapability } from '../inspector/CapabilityPicker';

export const optionIn = (summary: string): string | null => /\[option ([a-z.]+)\]$/.exec(summary)?.[1] ?? null;

export function OptionActions({ agentId, summary }: { agentId: string; summary: string }) {
  const node = useDashboard((s) => s.nodes[agentId]) as GraphNode | undefined;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const option = optionIn(summary);
  if (!option || node?.kind !== 'agent') return null;
  const switchOn = async () => {
    setBusy(true);
    setError(null);
    try {
      await unwrap(
        api.PATCH('/api/nodes/{node_id}', {
          params: { path: { node_id: agentId } },
          body: { capabilities: toggleCapability(node.capabilities, option, true).sort() },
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
