/**
 * Extension points. A feature registers itself from `src/features/<name>/index.ts(x)`, which the
 * shell imports automatically (see features.ts). Nobody edits shell code to add a feature.
 *
 *   registerInspectorTab({ id: 'chat', title: 'Chat', kinds: ['agent'], component: ChatTab });
 *   registerView({ id: 'messages', title: 'Messages', placement: 'drawer', component: Messages });
 *   registerView({ id: 'tasks', title: 'Tasks', placement: 'fullscreen', zone: 'area', component: Board });
 *   registerCreateAgentSection({ id: 'bridge', title: 'Bridge', component: BridgeSection });
 *   registerNodeAction({ id: 'open-chat', label: 'Open chat', kinds: ['agent'], run: ... });
 *   registerPaletteSection({ id: 'presets', title: 'Presets', component: PresetPalette });
 *   setCanvas(MyCanvas);
 *
 * Registering the same id again replaces the earlier entry (useful for HMR and for a feature
 * that supersedes a placeholder). Lists are sorted by `order` (default 100), then id.
 */
import { useSyncExternalStore, type ComponentType } from 'react';
import type { AgentCreate, GraphNode, NodeKind } from '../api/types';
import type { ViewParams } from './store';

export class Registry<T extends { id: string; order?: number }> {
  private items = new Map<string, T>();
  private version = 0;
  private subscribers = new Set<() => void>();

  register(item: T): () => void {
    this.items.set(item.id, item);
    this.bump();
    return () => {
      if (this.items.get(item.id) === item) {
        this.items.delete(item.id);
        this.bump();
      }
    };
  }

  get(id: string): T | undefined {
    return this.items.get(id);
  }

  list(): T[] {
    return [...this.items.values()].sort(
      (a, b) => (a.order ?? 100) - (b.order ?? 100) || a.id.localeCompare(b.id),
    );
  }

  subscribe = (fn: () => void): (() => void) => {
    this.subscribers.add(fn);
    return () => this.subscribers.delete(fn);
  };

  getVersion = (): number => this.version;

  private bump() {
    this.version += 1;
    this.subscribers.forEach((fn) => fn());
  }
}

/** Re-render when a registry changes; returns its sorted items. */
export function useRegistry<T extends { id: string; order?: number }>(registry: Registry<T>): T[] {
  useSyncExternalStore(registry.subscribe, registry.getVersion);
  return registry.list();
}

// ---------------------------------------------------------------- inspector tabs

export interface InspectorTab {
  id: string;
  title: string;
  order?: number;
  /** Node kinds the tab applies to. */
  kinds: NodeKind[];
  /** Optional finer filter, e.g. only terok agents. */
  when?: (node: GraphNode) => boolean;
  component: ComponentType<{ node: GraphNode }>;
}

export const inspectorTabs = new Registry<InspectorTab>();
export const registerInspectorTab = (tab: InspectorTab) => inspectorTabs.register(tab);

// ---------------------------------------------------------------- views (drawer / full screen)

/**
 * Where a view belongs in the header (PLAN.md 11.18). `area`: a part of the dashboard beside the
 * canvas, in the area switch; opening one closes the open tool. `tools` (default): a tool that
 * shows an aspect of the dashboard; it opens over the current area and closing it returns there.
 * `end`: about the whole dashboard, a button at the right end of the header (a tool otherwise).
 */
export type ViewZone = 'area' | 'tools' | 'end';

export interface ViewDef {
  id: string;
  title: string;
  order?: number;
  placement: 'drawer' | 'fullscreen';
  zone?: ViewZone;
  /** Show a button in the header nav (default true). Views opened only by actions set false. */
  nav?: boolean;
  /** Optional small component shown inside the header nav button, e.g. a count badge. */
  badge?: ComponentType;
  /** An icon instead of the title on the header button (the title becomes its name and tooltip). */
  icon?: ComponentType<{ size?: number }>;
  component: ComponentType<{ params: ViewParams; close: () => void }>;
}

export const zoneOf = (view: Pick<ViewDef, 'zone'> | undefined): ViewZone => view?.zone ?? 'tools';

export const views = new Registry<ViewDef>();
export const registerView = (view: ViewDef) => views.register(view);

// ---------------------------------------------------------------- create-agent dialog sections

/** The create request being edited in the dialog; sections change fields through `update`. */
export type AgentDraft = AgentCreate;

export interface CreateAgentSection {
  id: string;
  title: string;
  order?: number;
  component: ComponentType<{ draft: AgentDraft; update: (patch: Partial<AgentDraft>) => void }>;
  /** Also part of the preset dialog: the field is one a preset keeps. */
  presets?: boolean;
  /** Return an error message to block creation. */
  validate?: (draft: AgentDraft) => string | null;
}

export const createAgentSections = new Registry<CreateAgentSection>();
export const registerCreateAgentSection = (section: CreateAgentSection) =>
  createAgentSections.register(section);

// ---------------------------------------------------------------- node actions

export interface ActionContext {
  openView(id: string, params?: ViewParams): void;
  select(id: string | null): void;
}

export interface NodeAction {
  id: string;
  label: string;
  order?: number;
  kinds: NodeKind[];
  when?: (node: GraphNode) => boolean;
  danger?: boolean;
  run: (node: GraphNode, ctx: ActionContext) => void | Promise<void>;
}

export const nodeActions = new Registry<NodeAction>();
export const registerNodeAction = (action: NodeAction) => nodeActions.register(action);

export function actionsFor(node: GraphNode, actions: NodeAction[] = nodeActions.list()): NodeAction[] {
  return actions.filter((a) => a.kinds.includes(node.kind) && (!a.when || a.when(node)));
}

// ---------------------------------------------------------------- node fold-outs (on the canvas node)

/**
 * A collapsible panel that the canvas renders directly on a node, below its header. The canvas
 * (WP-A) draws the chevron and keeps the open state; the component is mounted only while open.
 */
export interface NodeFoldout {
  id: string;
  title: string;
  order?: number;
  kinds: NodeKind[];
  when?: (node: GraphNode) => boolean;
  component: ComponentType<{ node: GraphNode }>;
}

export const nodeFoldouts = new Registry<NodeFoldout>();
export const registerNodeFoldout = (foldout: NodeFoldout) => nodeFoldouts.register(foldout);

export function foldoutsFor(node: GraphNode, items: NodeFoldout[] = nodeFoldouts.list()): NodeFoldout[] {
  return items.filter((f) => f.kinds.includes(node.kind) && (!f.when || f.when(node)));
}

// ---------------------------------------------------------------- palette sections (left)

export interface PaletteSection {
  id: string;
  title: string;
  order?: number;
  component: ComponentType;
}

export const paletteSections = new Registry<PaletteSection>();
export const registerPaletteSection = (section: PaletteSection) => paletteSections.register(section);

// ---------------------------------------------------------------- canvas (single slot)

export interface CanvasDef {
  id: string;
  order?: number;
  component: ComponentType;
}

/** The centre region renders the canvas with the lowest order. WP-A replaces the placeholder. */
export const canvases = new Registry<CanvasDef>();
export const setCanvas = (component: ComponentType, id = 'canvas', order = 100) =>
  canvases.register({ id, order, component });
