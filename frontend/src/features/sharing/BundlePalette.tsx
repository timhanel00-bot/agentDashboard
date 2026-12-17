/**
 * Palette section "Read-only bundles": drag a bundle onto the canvas (the level in view), a card (that
 * agent or group) or into an open group, like a preset. Clicking shares it at the level in view.
 */
import { FolderOpen, GripVertical, Plus } from 'lucide-react';
import { useEffect, type DragEvent } from 'react';
import { useDashboard } from '../../app/store';
import { useCanvas } from '../canvas/canvasStore';
import { BUNDLE_MIME, useSharing, wireSharingEvents } from './api';

/** The level a click (or a drop on the empty canvas) shares at: the open group, or the project. */
export function levelInView(): { level: 'project' | 'group'; target: string } {
  const scope = useCanvas.getState().scope;
  if (scope) return { level: 'group', target: scope };
  return { level: 'project', target: useDashboard.getState().projectId ?? '' };
}

export function BundlePalette() {
  const bundles = useSharing((s) => s.bundles);
  const loaded = useSharing((s) => s.loaded);
  const openView = useDashboard((s) => s.openView);

  useEffect(() => {
    wireSharingEvents();
    if (!loaded) void useSharing.getState().load();
  }, [loaded]);

  const start = (e: DragEvent, id: string) => {
    e.dataTransfer.setData(BUNDLE_MIME, id);
    e.dataTransfer.effectAllowed = 'copy';
  };

  return (
    <div className="ad-palette">
      <div className="ad-palette__hint">Drop on the canvas, a card or an open group to share its files and folders read-only.</div>
      <div className="ad-palette__list" role="list" aria-label="Read-only bundles">
        {bundles.map((b) => (
          <button
            key={b.id}
            type="button"
            className="ad-palette__item"
            draggable
            data-bundle={b.id}
            onDragStart={(e) => start(e, b.id)}
            onClick={() => openView('share', { ...levelInView(), bundle: b.id })}
            title={`${b.description ? b.description + '\n\n' : ''}${b.entries.map((x) => x.path).join('\n')}\n\nDrag to share, or click to share at the level in view.`}
          >
            <span className="ad-palette__icon">
              <FolderOpen size={16} strokeWidth={1.75} />
            </span>
            <span className="ad-palette__text">
              <span className="ad-palette__name">{b.name}</span>
              <span className="ad-palette__desc">
                {b.entries.length} path{b.entries.length === 1 ? '' : 's'}
                {b.errors.length ? ' · has errors' : ''}
              </span>
            </span>
            <GripVertical size={14} className="ad-palette__grip" aria-hidden />
          </button>
        ))}
      </div>
      <div className="ad-palette__actions">
        <button type="button" className="ad-palette__action" onClick={() => openView('sharing', {})}>
          <Plus size={14} /> {bundles.length ? 'Files and bundles…' : 'New bundle…'}
        </button>
      </div>
    </div>
  );
}
