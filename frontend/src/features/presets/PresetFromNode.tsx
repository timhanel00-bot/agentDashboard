/** Opens the preset dialog for the agent dropped on the preset palette (PLAN.md 11.19). */
import { useEffect, useState } from 'react';
import { useDashboard } from '../../app/store';
import { ErrorText } from '../../ui';
import { presetFromNode, usePresetFromNode, type NodeAsPreset } from './fromNode';
import { PresetDialog } from './PresetDialog';

export function PresetFromNode({ project }: { project: string | null }) {
  const nodeId = usePresetFromNode((s) => s.nodeId);
  const close = usePresetFromNode((s) => s.close);
  const node = useDashboard((s) => (nodeId ? s.nodes[nodeId] : undefined));
  const [made, setMade] = useState<NodeAsPreset | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    setMade(null);
    setError(null);
    if (!node || node.kind !== 'agent') return;
    let live = true;
    presetFromNode(node).then(
      (m) => live && setMade(m),
      (e: unknown) => live && setError(e),
    );
    return () => {
      live = false;
    };
    // Only when another node is dropped: later changes of the node do not reset the form.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodeId]);

  if (!nodeId) return null;
  if (error) return <ErrorText error={error} />;
  if (!made || !node) return null;
  return <PresetDialog project={project} preset={null} initial={made.draft} from={node.name} left={made.left} onClose={close} />;
}
