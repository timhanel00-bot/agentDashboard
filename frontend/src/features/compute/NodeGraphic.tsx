/**
 * One compute node as Slurm hands it out: a tile per GPU, a bar for the CPUs and one for the
 * memory, filled by what a request takes. Several nodes are cards behind it. The tiles can set
 * the GPU request.
 */
import { Lock } from 'lucide-react';
import { memoryWords, parseMemory, type Plan, type Settings } from './slurm';

const MAX_TILES = 16;

export function NodeGraphic({
  node,
  plan,
  busy = false,
  onGpus,
}: {
  node: Settings['node'];
  /** What the request takes; null shows the empty node. */
  plan: Plan | null;
  busy?: boolean;
  /** Clicking tile n asks for n GPUs (the chosen one again: the default). */
  onGpus?: (count: number | null) => void;
}) {
  const nodes = plan?.nodes ?? 1;
  const gpus = node.gpus ?? plan?.gpus_per_node ?? 0;
  const taken = plan?.gpus_per_node ?? 0;
  const memory = node.memory ? parseMemory(node.memory) : null;
  const asked = plan?.memory_per_node_mib ?? null;
  return (
    <div className={`cx-node${busy ? ' cx-node--busy' : ''}`}>
      {Array.from({ length: Math.min(nodes - 1, 3) }, (_, i) => (
        <div key={i} className="cx-node__behind" style={{ transform: `translate(${(i + 1) * 7}px, ${-(i + 1) * 6}px)`, zIndex: -1 - i }} />
      ))}
      <div className={`cx-node__card${plan?.exclusive ? ' cx-node__card--exclusive' : ''}`}>
        <div className="cx-node__head">
          <span className="cx-node__led" />
          <span className="cx-node__title">{nodes > 1 ? `${nodes} nodes` : 'one node'}</span>
          {plan?.exclusive && (
            <span className="cx-node__excl" title="Nobody else’s job runs on it">
              <Lock size={11} /> exclusive
            </span>
          )}
          {plan?.mode && <span className="cx-node__mode">{plan.mode}</span>}
        </div>
        <div className="cx-node__row">
          <span className="cx-node__label">GPUs</span>
          <span className="cx-node__tiles">
            {gpus === 0 && <span className="cx-node__none">none{node.gpus ? '' : ' set'}</span>}
            {Array.from({ length: Math.min(gpus, MAX_TILES) }, (_, i) => {
              const on = i < taken;
              const props = {
                className: `cx-gpu-tile${on ? ' cx-gpu-tile--on' : ''}`,
                style: { transitionDelay: `${i * 25}ms` },
              };
              return onGpus ? (
                <button
                  key={i}
                  type="button"
                  {...props}
                  aria-label={`${i + 1} GPU${i ? 's' : ''} per node`}
                  aria-pressed={on}
                  title={`Ask for ${i + 1} GPU${i ? 's' : ''} per node`}
                  onClick={() => onGpus(taken === i + 1 ? null : i + 1)}
                />
              ) : (
                <span key={i} {...props} />
              );
            })}
            {gpus > MAX_TILES && <span className="cx-node__none">+{gpus - MAX_TILES}</span>}
          </span>
          <span className="cx-node__value">{gpus ? (plan ? `${taken} of ${gpus}` : gpus) : ''}</span>
        </div>
        <Bar label="CPUs" taken={plan?.cpus_per_node ?? null} full={node.cpus ?? null} words={(n) => String(n)} />
        <Bar label="Memory" taken={asked} full={memory} words={memoryWords} />
      </div>
    </div>
  );
}

function Bar({ label, taken, full, words }: { label: string; taken: number | null; full: number | null; words: (n: number) => string }) {
  const share = full ? Math.min(1, (taken ?? 0) / full) : taken ? 0.5 : 0;
  const text = taken !== null ? (full ? `${words(taken)} of ${words(full)}` : words(taken)) : full ? words(full) : 'not set';
  return (
    <div className="cx-node__row">
      <span className="cx-node__label">{label}</span>
      <span className={`cx-node__bar${full ? '' : ' cx-node__bar--open'}`}>
        <span className="cx-node__fill" style={{ width: `${share * 100}%` }} />
      </span>
      <span className="cx-node__value">{text}</span>
    </div>
  );
}
