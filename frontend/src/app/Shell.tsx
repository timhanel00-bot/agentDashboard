/**
 * App shell. Regions: header (nav to registered views, connection, theme), palette (left),
 * canvas (centre), inspector (right), and the open view as a drawer or full screen.
 * Everything inside the regions comes from registries (registry.ts).
 */
import { useEffect } from 'react';
import { Badge, Button, Drawer, EmptyState, ErrorBoundary, Section } from '../ui';
import { clampSize, ResizeHandle, useElementWidth, useStoredSize } from '../ui/ResizeHandle';
import { CreateAgentDialog } from './CreateAgentDialog';
import { Inspector } from './Inspector';
import { ProjectTabs } from './ProjectTabs';
import { canvases, paletteSections, useRegistry, views } from './registry';
import { startEvents, useDashboard } from './store';
import { VaultIndicator } from './vault';
import './shell.css';

function Header() {
  const allViews = useRegistry(views);
  const connection = useDashboard((s) => s.connection);
  const theme = useDashboard((s) => s.theme);
  const setTheme = useDashboard((s) => s.setTheme);
  const view = useDashboard((s) => s.view);
  const openView = useDashboard((s) => s.openView);
  const closeView = useDashboard((s) => s.closeView);
  return (
    <header className="ad-shell__header">
      <strong className="ad-shell__title">agentDashboard</strong>
      <nav className="ad-row">
        {allViews
          .filter((v) => v.nav !== false)
          .map((v) => (
            <Button
              key={v.id}
              size="sm"
              variant={view?.id === v.id ? 'primary' : 'ghost'}
              onClick={() => (view?.id === v.id ? closeView() : openView(v.id))}
            >
              {v.title}
              {v.badge && <v.badge />}
            </Button>
          ))}
      </nav>
      <div className="ad-spacer" />
      <VaultIndicator />
      <Badge tone={connection === 'open' ? 'success' : 'warning'} title="event stream">
        {connection === 'open' ? 'live' : connection}
      </Badge>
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
      <ErrorBoundary label="view">
        <OpenView />
      </ErrorBoundary>
      {createOpen && <CreateAgentDialog />}
    </div>
  );
}
