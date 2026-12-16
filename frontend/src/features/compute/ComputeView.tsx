/** The Compute view: the Map (patch bay) or the List, loaded again whenever bridges change. */
import { List, Map as MapIcon } from 'lucide-react';
import { MotionConfig, motion } from 'motion/react';
import { useEffect } from 'react';
import { onEvent } from '../../app/store';
import { EmptyState, ErrorText, Spinner } from '../../ui';
import { BridgesView } from '../bridge/BridgesView';
import { useBridge } from '../bridge/store';
import { RequestsBanner, UpdateBanner } from './Banner';
import { ComputeMap } from './Map';
import { useCompute, type Layers, type Mode } from './store';

const MODES: { id: Mode; label: string; icon: typeof List }[] = [
  { id: 'map', label: 'Map', icon: MapIcon },
  { id: 'list', label: 'List', icon: List },
];

const LAYERS: { id: Layers; label: string; title: string }[] = [
  {
    id: 'rules',
    label: 'Rules',
    title: 'Where each environment is offered: cables and rails',
  },
  { id: 'live', label: 'Live', title: 'What is open for each task now' },
  { id: 'both', label: 'Both', title: 'Rules and live lines' },
];

export function ComputeView() {
  const mode = useCompute((s) => s.mode);
  const setMode = useCompute((s) => s.setMode);
  const layers = useCompute((s) => s.layers);
  const setLayers = useCompute((s) => s.setLayers);
  const topology = useCompute((s) => s.topology);
  const error = useCompute((s) => s.error);
  const load = useCompute((s) => s.load);
  const revision = useBridge((s) => s.revision);

  useEffect(() => {
    void load();
  }, [load, revision]);
  useEffect(() => {
    // Readings of open bridges arrive often: one reload for a burst of them.
    let timer: ReturnType<typeof setTimeout> | null = null;
    const off = onEvent('bridge.state', () => {
      if (timer) return;
      timer = setTimeout(() => {
        timer = null;
        void useCompute.getState().load();
      }, 400);
    });
    return () => {
      off();
      if (timer) clearTimeout(timer);
    };
  }, []);
  const managed = topology?.mandates.some((x) => x.access.length > 0);
  // Jobs change without an event: ask again while there are units that run jobs, more often
  // while one is on its way.
  const jobs = topology?.units.some((u) => u.jobs && u.configured) ?? false;
  const moving = topology?.jobs.some((j) => ['submitting', 'pending', 'starting', 'stopping'].includes(j.state)) ?? false;
  useEffect(() => {
    if (!jobs) return;
    const timer = setInterval(() => document.visibilityState === 'visible' && void useCompute.getState().load(), moving ? 5_000 : 20_000);
    return () => clearInterval(timer);
  }, [jobs, moving]);
  useEffect(() => () => useCompute.setState({ selection: null, hover: null, form: null, formH: 0, editor: null }), []);

  return (
    <MotionConfig reducedMotion="user">
      <div className="cx-view">
        <div className="cx-toolbar">
          <Segmented
            label="View"
            items={MODES.map((m) => ({
              id: m.id,
              label: m.label,
              icon: <m.icon size={13} />,
            }))}
            value={mode}
            onChange={setMode}
          />
          {mode === 'map' && <Segmented label="Layers" items={LAYERS} value={layers} onChange={setLayers} />}
          <div className="cx-toolbar__legend" aria-hidden={mode !== 'map'}>
            {mode === 'map' && (
              <>
                <span className="cx-legend cx-legend--cable">offer</span>
                <span className="cx-legend cx-legend--rail">inherited</span>
                <span className="cx-legend cx-legend--cap">left out</span>
                <span className="cx-legend cx-legend--live">open</span>
                {managed && <span className="cx-legend cx-legend--mandate">looks after it</span>}
              </>
            )}
          </div>
        </div>
        <ErrorText error={error} />
        <UpdateBanner gateway={topology?.gateway ?? null} machines={topology?.units.filter((u) => !u.parent && u.configured).length ?? 0} />
        <RequestsBanner />
        {mode === 'list' ? (
          <div className="cx-list">
            <BridgesView />
          </div>
        ) : topology ? (
          <ComputeMap topology={topology} />
        ) : error ? (
          <EmptyState>The compute topology could not be loaded.</EmptyState>
        ) : (
          <div className="cx-loading">
            <Spinner />
          </div>
        )}
      </div>
    </MotionConfig>
  );
}

function Segmented<T extends string>({
  label,
  items,
  value,
  onChange,
}: {
  label: string;
  items: { id: T; label: string; title?: string; icon?: React.ReactNode }[];
  value: T;
  onChange: (value: T) => void;
}) {
  return (
    <div className="cx-segmented" role="radiogroup" aria-label={label}>
      {items.map((item) => (
        <button
          key={item.id}
          type="button"
          role="radio"
          aria-checked={item.id === value}
          title={item.title}
          className={`cx-segmented__item${item.id === value ? ' cx-segmented__item--on' : ''}`}
          onClick={() => onChange(item.id)}
        >
          {item.id === value && (
            <motion.span
              layoutId={`cx-seg-${label}`}
              className="cx-segmented__thumb"
              transition={{ type: 'spring', stiffness: 500, damping: 38 }}
            />
          )}
          <span className="cx-segmented__label">
            {item.icon}
            {item.label}
          </span>
        </button>
      ))}
    </div>
  );
}
