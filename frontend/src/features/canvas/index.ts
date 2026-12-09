import { registerNodeAction, setCanvas } from '../../app/registry';
import { onEvent, useDashboard } from '../../app/store';
import { Canvas } from './Canvas';
import { useCanvas } from './canvasStore';
import { copyNodes, cutNodes, pasteClip, useClipboard } from './clipboard';
import { freeSlot } from './model';

setCanvas(Canvas);

// Start progress of slow runtimes (terok prints a line per step), shown on the starting card.
onEvent('runtime.progress', (event) => {
  const { agent, text } = event.data as { agent?: string; text?: string };
  if (agent && text) useCanvas.getState().setProgress(agent, text);
});

// Copy, cut and paste (PLAN.md 11.12), also on the keys Ctrl/Cmd+C, X and V on the canvas.
registerNodeAction({ id: 'copy', label: 'Copy', order: 900, kinds: ['agent', 'group'], run: (n) => copyNodes([n.id]) });
registerNodeAction({ id: 'cut', label: 'Cut', order: 901, kinds: ['agent', 'group'], run: (n) => cutNodes([n.id]) });

function registerPaste() {
  const clip = useClipboard.getState().clip;
  const what = clip ? (clip.names.length === 1 ? `"${clip.names[0]}"` : `${clip.names.length} nodes`) : '';
  registerNodeAction({
    id: 'paste',
    label: `Paste ${what}`,
    order: 902,
    kinds: ['agent', 'group'],
    // Re-registered whenever the clipboard changes, so the inspector shows it at once.
    when: () => useClipboard.getState().clip !== null,
    run: async (n) => {
      // Into a group's first free slot; next to an agent at its level.
      const nodes = Object.values(useDashboard.getState().nodes);
      await pasteClip(
        n.kind === 'group'
          ? { parent: n.id, position: freeSlot(nodes, n.id) }
          : { parent: n.parent ?? null, position: { x: n.position.x + 40, y: n.position.y + 40 } },
      );
    },
  });
}
registerPaste();
useClipboard.subscribe(registerPaste);
