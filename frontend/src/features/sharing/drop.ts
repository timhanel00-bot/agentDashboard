/**
 * Drops that share files (PLAN.md 11.7): a bundle from the palette, desktop files, or a dragged
 * path (text or a `file://` uri-list, e.g. from a terminal or a file manager). The canvas calls
 * these for the empty canvas (the level in view), a card (that agent or group) and the inside of
 * an open group frame (that group).
 */
import { views } from '../../app/registry';
import { useDashboard } from '../../app/store';
import { BUNDLE_MIME, looksLikePath } from './api';

export interface ShareTarget {
  level: 'project' | 'group' | 'task';
  target: string;
}

const PALETTE_PREFIX = 'application/x-agentdashboard-';

/** During dragover only the types are readable: is this something a share drop can take? */
export function isShareDrag(dt: DataTransfer): boolean {
  if (!views.get('share')) return false;
  const types = Array.from(dt.types);
  if (types.includes(BUNDLE_MIME) || types.includes('Files')) return true;
  if (types.some((t) => t.startsWith(PALETTE_PREFIX))) return false; // presets, blank agent
  return types.includes('text/uri-list') || types.includes('text/plain');
}

/** Open the share view for the drop; false when the drop carries nothing shareable. */
export function openShareDrop(dt: DataTransfer, where: ShareTarget): boolean {
  if (!views.get('share')) return false;
  const open = (params: Record<string, string>) => useDashboard.getState().openView('share', { ...where, ...params });
  const bundle = dt.getData(BUNDLE_MIME);
  if (bundle) {
    open({ bundle });
    return true;
  }
  const files = Array.from(dt.files ?? []);
  if (files.length) {
    // Folder contents are readable only through entries taken during the drop.
    const entries = Array.from(dt.items ?? [])
      .map((i) => i.webkitGetAsEntry?.())
      .filter(Boolean);
    open({ files: files as unknown as string, entries: entries as unknown as string });
    return true;
  }
  const text = dt.getData('text/uri-list') || dt.getData('text/plain');
  if (text && looksLikePath(text)) {
    open({ path: text });
    return true;
  }
  return false;
}

/** The target of a node card. */
export function nodeTarget(node: { id: string; kind: string }): ShareTarget {
  return { level: node.kind === 'group' ? 'group' : 'task', target: node.id };
}

/** The empty canvas or an open frame: that group, the group in view, or the project. */
export function scopeTarget(scope: string | null, inView: string | null): ShareTarget {
  const group = scope ?? inView;
  if (group) return { level: 'group', target: group };
  return { level: 'project', target: useDashboard.getState().projectId ?? '' };
}
