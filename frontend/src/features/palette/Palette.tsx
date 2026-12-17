/**
 * Left palette: preset agents and a blank agent, dragged onto the canvas (PLAN 11.1), plus
 * "new group". Clicking an entry adds it beside the current scope's nodes instead.
 */
import { BookmarkPlus, Bot, FolderPlus, GripVertical, Pencil, Plus } from 'lucide-react';
import { useEffect, useRef, useState, type DragEvent, type KeyboardEvent } from 'react';
import { api, unwrap } from '../../api/client';
import type { GraphNode } from '../../api/types';
import { useDashboard, useServerEvent } from '../../app/store';
import { ErrorText, Spinner, Tabs } from '../../ui';
import { useCanvas } from '../canvas/canvasStore';
import { presetColour, PresetIcon } from '../canvas/icons';
import { childrenOf, freeSlot } from '../canvas/model';
import { usePresetFromNode } from '../presets/fromNode';
import { PresetDialog } from '../presets/PresetDialog';
import { PresetFromNode } from '../presets/PresetFromNode';
import { asksAtCreation, BLANK, BLANK_MIME, instantiatePreset, openCreateFromPreset, PRESET_MIME, usePresets, useProjectPresets, type Preset } from './presets';
import './palette.css';

/** A free spot to the right of the scope's nodes, for click-to-add. */
function freeSpot(scope: string | null): { x: number; y: number } {
  const nodes = Object.values(useDashboard.getState().nodes) as GraphNode[];
  if (scope) return freeSlot(nodes, scope);
  const here = childrenOf(nodes, scope);
  if (!here.length) return { x: 0, y: 0 };
  const maxX = Math.max(...here.map((n) => n.position.x));
  const minY = Math.min(...here.map((n) => n.position.y));
  return { x: Math.round(maxX + 280), y: Math.round(minY) };
}

export function startDrag(e: DragEvent, mime: string, value: string) {
  e.dataTransfer.setData(mime, value);
  e.dataTransfer.setData('text/plain', value);
  e.dataTransfer.effectAllowed = 'copyMove'; // onto the canvas, or within the palette's order
}

/** One draggable entry; the Tasks board lists presets with the same look. */
export function PaletteItem({
  title,
  description,
  icon,
  colour,
  hint = 'Drag onto the canvas, or click to add.',
  onDragStart,
  onActivate,
}: {
  title: string;
  description?: string;
  icon: React.ReactNode;
  colour?: string;
  hint?: string;
  onDragStart: (e: DragEvent) => void;
  onActivate: () => void;
}) {
  return (
    <button
      type="button"
      className="ad-palette__item"
      draggable
      onDragStart={onDragStart}
      onClick={onActivate}
      title={`${description ? description + '\n\n' : ''}${hint}`}
      style={{ '--item-accent': colour ?? 'var(--color-accent)' } as React.CSSProperties}
    >
      <span className="ad-palette__icon">{icon}</span>
      <span className="ad-palette__text">
        <span className="ad-palette__name">{title}</span>
        {description && <span className="ad-palette__desc">{description}</span>}
      </span>
      <GripVertical size={14} className="ad-palette__grip" aria-hidden />
    </button>
  );
}

export function AgentPalette() {
  const project = useDashboard((s) => s.projectId);
  const general = usePresets();
  const local = useProjectPresets();
  const { load } = general;
  const { load: loadProject } = local;
  useEffect(() => {
    if (!general.loaded) void load();
  }, [general.loaded, load]);
  useEffect(() => {
    if (project) void loadProject();
  }, [project, loadProject]);
  useServerEvent('preset', () => {
    void load();
    void loadProject();
  });

  return (
    <div className="ad-palette-tabs">
      <Tabs
        tabs={[
          { id: 'general', title: 'General', content: <PresetList key="general" library={general} /> },
          {
            id: 'project',
            title: 'Project',
            content: project && local.project === project ? <PresetList key={project} library={local} /> : <Spinner />,
          },
        ]}
      />
    </div>
  );
}

function PresetList({ library }: { library: ReturnType<typeof usePresets.getState> }) {
  const { presets, order, available, loaded, move, project } = library;
  const scope = useCanvas((s) => s.scope);
  const nodeOver = usePresetFromNode((s) => s.hover);
  const openCreateAgent = useDashboard((s) => s.openCreateAgent);
  const select = useDashboard((s) => s.select);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState<string | null>(null);
  /** The preset in the dialog; null: a new one, undefined: closed. */
  const [editing, setEditing] = useState<Preset | null>();
  /** The entry being dragged, and the one it would land in front of (null: at the end). */
  const [dragged, setDragged] = useState<string | null>(null);
  const [before, setBefore] = useState<string | null>();

  // The list scrolls on its own; it always starts at its top (Orchestrator, Manager, ...
  // must not be scrolled out of sight when the page loads).
  const listRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (listRef.current) listRef.current.scrollTop = 0;
    const aside = listRef.current?.closest('.ad-shell__palette');
    if (aside) aside.scrollTop = 0;
  }, [loaded]);

  const add = async (preset: Preset) => {
    setError(null);
    if (asksAtCreation(preset)) return openCreateFromPreset(preset, { parent: scope, position: freeSpot(scope) });
    setBusy(preset.id);
    try {
      const node = await instantiatePreset(preset.id, { parent: scope, position: freeSpot(scope) });
      select(node.id);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(null);
    }
  };

  const addGroup = async () => {
    setError(null);
    try {
      const node = await unwrap(
        api.POST('/api/nodes', {
          body: {
            kind: 'group',
            name: 'Group',
            parent: scope,
            position: freeSpot(scope),
            project: useDashboard.getState().projectId,
          },
        }),
      );
      select(node.id);
    } catch (err) {
      setError(err);
    }
  };

  const reorder = (id: string, target: string | null) => {
    setError(null);
    move(id, target).catch(setError);
  };
  const endDrag = () => {
    setDragged(null);
    setBefore(undefined);
  };
  /** Over the upper half of an entry: in front of it; over the lower half: behind it. */
  const overEntry = (e: DragEvent, id: string) => {
    if (!dragged) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    const box = e.currentTarget.getBoundingClientRect();
    setBefore(e.clientY < box.top + box.height / 2 ? id : (order[order.indexOf(id) + 1] ?? null));
  };
  /** Alt and an arrow key move the focused entry. */
  const onKey = (e: KeyboardEvent, id: string) => {
    if (!e.altKey || (e.key !== 'ArrowUp' && e.key !== 'ArrowDown')) return;
    e.preventDefault();
    const at = order.indexOf(id);
    if (e.key === 'ArrowUp' && at > 0) reorder(id, order[at - 1]!);
    if (e.key === 'ArrowDown' && at < order.length - 1) reorder(id, order[at + 2] ?? null);
  };

  const presetItem = (p: Preset) => (
      <PaletteItem
        title={p.name}
        description={p.description}
        colour={presetColour(p.colour)}
        icon={busy === p.id ? <Spinner /> : <PresetIcon name={p.icon} preset={p.id} logo={p.logo} />}
        hint="Drag onto the canvas, or click to add. Drag up or down to change the order."
        onDragStart={(e) => {
          startDrag(e, PRESET_MIME, p.id);
          setDragged(p.id);
        }}
        onActivate={() => void add(p)}
      />
  );
  const blank = (
    <PaletteItem
      title="Blank agent"
      description="Configure everything yourself"
      colour="var(--color-text-muted)"
      icon={<Bot size={16} strokeWidth={1.75} />}
      hint="Drag onto the canvas, or click to add. Drag up or down to change the order."
      onDragStart={(e) => {
        startDrag(e, BLANK_MIME, 'blank');
        setDragged(BLANK);
      }}
      onActivate={() => openCreateAgent({ parent: scope, position: freeSpot(scope) })}
    />
  );
  const byId = new Map(presets.map((p) => [p.id, p]));
  const entries = order.map((id) => {
    const preset = byId.get(id);
    return (
      <div
        key={id}
        role="listitem"
        className={`ad-palette__entry${preset ? ' ad-palette__entry--preset' : ''}${dragged === id ? ' ad-palette__entry--dragged' : ''}`}
        data-before={dragged && before === id ? '' : undefined}
        onDragOver={(e) => overEntry(e, id)}
        onKeyDown={(e) => onKey(e, id)}
      >
        {preset ? presetItem(preset) : blank}
        {preset && (
          <button type="button" className="ad-palette__edit" aria-label={`Edit preset ${preset.name}`} title="Edit this preset" onClick={() => setEditing(preset)}>
            <Pencil size={13} aria-hidden />
          </button>
        )}
      </div>
    );
  });

  return (
    <div className={`ad-palette${nodeOver ? ' ad-palette--take' : ''}`} data-preset-drop="">
      {project && available && !entries.length && !nodeOver ? (
        <div className="ad-palette__note">No project presets yet. Drag an agent here or choose Add preset.</div>
      ) : (
        <div className="ad-palette__hint">
          {nodeOver
            ? 'Drop to save this agent as a preset.'
            : 'Drag onto the canvas, or up and down to sort. Drop on an agent to group them. Drag an agent here to save it as a preset.'}
        </div>
      )}
      <div
        className="ad-palette__list"
        role="list"
        ref={listRef}
        data-last={dragged && before === null ? '' : undefined}
        onDragEnd={endDrag}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setBefore(undefined);
        }}
        onDrop={(e) => {
          if (!dragged || before === undefined) return;
          e.preventDefault();
          reorder(dragged, before);
          endDrag();
        }}
      >
        {entries}
      </div>
      {loaded && !available && (
        <div className="ad-palette__note">Presets appear here once the preset service is available.</div>
      )}
      <div className="ad-palette__actions">
        <button type="button" className="ad-palette__action" onClick={() => openCreateAgent({ parent: scope, position: freeSpot(scope) })}>
          <Plus size={14} /> New agent…
        </button>
        {available && (
          <button type="button" className="ad-palette__action" onClick={() => setEditing(null)}>
            <BookmarkPlus size={14} /> Add preset…
          </button>
        )}
        <button type="button" className="ad-palette__action" onClick={() => void addGroup()}>
          <FolderPlus size={14} /> New group
        </button>
      </div>
      <ErrorText error={error} />
      {editing !== undefined && <PresetDialog project={project} preset={editing} onClose={() => setEditing(undefined)} />}
      <PresetFromNode project={project} />
    </div>
  );
}
