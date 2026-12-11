/**
 * App shell. Regions: header (area switch, tools, connection, dashboard-wide buttons, theme),
 * palette (left), canvas (centre), inspector (right), the open area over the canvas and the open
 * tool view over that, each as a drawer or full screen.
 * Everything inside the regions comes from registries (registry.ts).
 */
import { useEffect } from 'react';
import { Badge, Button, Drawer, EmptyState, ErrorBoundary, Section } from '../ui';
import { clampSize, ResizeHandle, useElementWidth, useStoredSize } from '../ui/ResizeHandle';
import { CreateAgentDialog } from './CreateAgentDialog';
import { Inspector } from './Inspector';
import { ProjectTabs } from './ProjectTabs';
import { canvases, paletteSections, useRegistry, views, zoneOf, type ViewDef, type ViewZone } from './registry';
import { startEvents, useDashboard } from './store';
import { VaultIndicator } from './vault';
import './shell.css';

/** Where am I: the canvas or one of the areas (PLAN.md 11.18). Exactly one is active. */
function AreaSwitch({ areas }: { areas: ViewDef[] }) {
  const area = useDashboard((s) => s.area);
  const openArea = useDashboard((s) => s.openArea);
  const active = areas.some((v) => v.id === area?.id) ? area!.id : null;
  const items: { id: string | null; title: string; badge?: ViewDef['badge'] }[] = [
    { id: null, title: 'Canvas' },
    ...areas.map((v) => ({ id: v.id, title: v.title, badge: v.badge })),
  ];
  return (
    <nav className="ad-areas" aria-label="areas">
      {items.map(({ id, title, badge: Badge }) => (
        <button
          key={id ?? 'canvas'}
          type="button"
          className="ad-areas__item"
          aria-current={id === active ? 'page' : undefined}
          onClick={() => openArea(id)}
        >
          {title}
          {Badge && <Badge />}
        </button>
      ))}
    </nav>
  );
}

/** A tool or end button: opens the view over the area, or closes it when it is open. */
function ViewButton({ def }: { def: ViewDef }) {
  const view = useDashboard((s) => s.view);
  const openView = useDashboard((s) => s.openView);
  const closeView = useDashboard((s) => s.closeView);
  const open = view?.id === def.id;
  const Icon = def.icon;
  return (
    <Button
      size="sm"
      variant="ghost"
      className={open ? 'ad-shell__tool--open' : undefined}
      icon={Boolean(Icon)}
      aria-label={Icon ? def.title : undefined}
      aria-pressed={open}
      title={Icon ? def.title : undefined}
      onClick={() => (open ? closeView() : openView(def.id))}
    >
      {Icon ? <Icon size={16} /> : def.title}
      {def.badge && <def.badge />}
    </Button>
  );
}

function Header() {
  const allViews = useRegistry(views).filter((v) => v.nav !== false);
  const connection = useDashboard((s) => s.connection);
  const theme = useDashboard((s) => s.theme);
  const setTheme = useDashboard((s) => s.setTheme);
  const inZone = (zone: ViewZone) => allViews.filter((v) => zoneOf(v) === zone);
  return (
    <header className="ad-shell__header">
      <strong className="ad-shell__title">agentDashboard</strong>
      <AreaSwitch areas={inZone('area')} />
      <span className="ad-shell__divider" aria-hidden />
      <nav className="ad-row" aria-label="tools">
        {inZone('tools').map((v) => (
          <ViewButton key={v.id} def={v} />
        ))}
      </nav>
      <div className="ad-spacer" />
      <VaultIndicator />
      <Badge tone={connection === 'open' ? 'success' : 'warning'} title="event stream">
        {connection === 'open' ? 'live' : connection}
      </Badge>
      {inZone('end').map((v) => (
        <ViewButton key={v.id} def={v} />
      ))}
      <Button
        size="sm"
        variant="ghost"
        aria-label="toggle theme"
        onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
      >
        {theme === 'dark' ? 'Light' : 'Dark'}
      </Button>
    </header>
  );
}

function Palette({ measure }: { measure: (el: HTMLElement | null) => void }) {
  const sections = useRegistry(paletteSections);
  return (
    <aside className="ad-shell__palette" aria-label="palette" ref={measure}>
      {sections.map(({ id, title, component: Body }) => (
        <Section key={id} title={title}>
          <Body />
        </Section>
      ))}
    </aside>
  );
}

function CanvasRegion() {
  const [canvas] = useRegistry(canvases);
  if (!canvas) return <EmptyState>No canvas registered.</EmptyState>;
  const Canvas = canvas.component;
  return <Canvas />;
}

/** The open area over the canvas; its close button goes back to the canvas. */
function OpenArea() {
  const area = useDashboard((s) => s.area);
  const openArea = useDashboard((s) => s.openArea);
  const allViews = useRegistry(views);
  const def = area && allViews.find((v) => v.id === area.id);
  if (!area || !def) return null;
  const Body = def.component;
  const close = () => openArea(null);
  return (
    <Drawer title={def.title} onClose={close} closeLabel="Back to canvas" fullscreen={def.placement === 'fullscreen'}>
      <ErrorBoundary label={`${def.title} view`} resetKey={area}>
        <Body params={area.params} close={close} />
      </ErrorBoundary>
    </Drawer>
  );
}

/** The open tool, over the area; closing it returns to the area. */
function OpenView() {
  const view = useDashboard((s) => s.view);
  const closeView = useDashboard((s) => s.closeView);
  const allViews = useRegistry(views);
  const def = view && allViews.find((v) => v.id === view.id);
  if (!view || !def) return null;
  const Body = def.component;
  return (
    <Drawer title={def.title} onClose={closeView} fullscreen={def.placement === 'fullscreen'}>
      <ErrorBoundary label={`${def.title} view`} resetKey={view}>
        <Body params={view.params} close={closeView} />
      </ErrorBoundary>
    </Drawer>
  );
}

const INSPECTOR_KEY = 'ad-inspector-width';
const INSPECTOR_MIN = 320;
/** Canvas width the inspector always leaves free. */
const CANVAS_KEEP = 240;

export function Shell() {
  const [bodyRef, bodyWidth] = useElementWidth<HTMLDivElement>();
  const [paletteRef, paletteWidth] = useElementWidth<HTMLElement>();
  const [inspectorRef, inspectorWidth] = useElementWidth<HTMLElement>();
  const [storedWidth, setInspectorWidth, resetInspectorWidth] = useStoredSize(INSPECTOR_KEY);
  const maxInspector = (bodyWidth || window.innerWidth) - paletteWidth - CANVAS_KEEP;
  const width = storedWidth === null ? null : clampSize(storedWidth, INSPECTOR_MIN, maxInspector);
  const theme = useDashboard((s) => s.theme);
  const createOpen = useDashboard((s) => s.createAgent.open);
  const selectedId = useDashboard((s) => s.selectedId);
  const projectId = useDashboard((s) => s.projectId);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);
  useEffect(() => {
    startEvents();
    void useDashboard.getState().loadRuntimes().catch(console.error);
  }, []);
  return (
    <div className="ad-shell">
      <Header />
      <ProjectTabs />
      <div className="ad-shell__body" key={projectId ?? 'none'} ref={bodyRef}>
        <ErrorBoundary label="palette">
          <Palette measure={paletteRef} />
        </ErrorBoundary>
        <main className="ad-shell__canvas">
          <ErrorBoundary label="canvas">
            <CanvasRegion />
          </ErrorBoundary>
        </main>
        <aside
          className="ad-shell__inspector"
          aria-label="inspector"
          ref={inspectorRef}
          style={width === null ? undefined : { width }}
        >
          <ResizeHandle
            className="ad-shell__inspector-handle"
            label="Resize inspector"
            size={width ?? inspectorWidth}
            min={INSPECTOR_MIN}
            max={maxInspector}
            direction={-1}
            onChange={setInspectorWidth}
            onReset={resetInspectorWidth}
          />
          <ErrorBoundary label="inspector" resetKey={selectedId}>
            <Inspector />
          </ErrorBoundary>
        </aside>
      </div>
      <ErrorBoundary label="area">
        <OpenArea />
      </ErrorBoundary>
      <ErrorBoundary label="view">
        <OpenView />
      </ErrorBoundary>
      {createOpen && <CreateAgentDialog />}
    </div>
  );
}
