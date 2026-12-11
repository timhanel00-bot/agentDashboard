/**
 * "What would Slurm get?": a request for one job, drawn into the node and rendered by the
 * gateway (`/preview`, which logs in nowhere and submits nothing). The request is kept per unit;
 * "Start shared job" sends exactly it.
 */
import { useEffect, useState } from 'react';
import { Spinner } from '../../ui';
import { Choices, Range, Stepper } from './controls';
import { NodeGraphic } from './NodeGraphic';
import {
  cleanRequest,
  memoryWords,
  MODES,
  MULTI_MODES,
  parseMemory,
  refusal,
  renderOptions,
  type Mode,
  type Preview,
  type Request,
  type Settings,
} from './slurm';
import { previewAllocation, useCompute } from './store';
import { Warning } from './Warning';

const NONE: Request = {};

export const MULTI_NODE = 'For the preview only: computeMCP plans a job on several nodes, but cannot run one yet.';

export function usePreview(unit: string, request: Request, enabled: boolean, version: unknown) {
  const [state, setState] = useState<{ preview: Preview | null; refused: { message: string; field: string } | null; busy: boolean }>({
    preview: null,
    refused: null,
    busy: false,
  });
  const key = JSON.stringify(cleanRequest(request));
  useEffect(() => {
    if (!enabled) return;
    let current = true;
    setState((s) => ({ ...s, busy: true }));
    const timer = setTimeout(() => {
      previewAllocation(unit, JSON.parse(key) as Request)
        .then((preview) => current && setState({ preview, refused: null, busy: false }))
        .catch((e: unknown) => current && setState((s) => ({ ...s, refused: refusal(e), busy: false })));
    }, 300);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [unit, key, enabled, version]);
  return state;
}

/** The request controls, the node they fill and the lines sbatch and srun get. */
export function WhatIf({
  unit,
  settings,
  version,
  compact = false,
}: {
  unit: string;
  /** The saved settings of the machine: the node's size and the manual options. */
  settings: Settings;
  /** Changes when the settings were saved: render again. */
  version?: unknown;
  compact?: boolean;
}) {
  const request = useCompute((s) => s.whatIf[unit]) ?? NONE;
  const setWhatIf = useCompute((s) => s.setWhatIf);
  const set = (change: Partial<Request>) => setWhatIf(unit, { ...request, ...change });
  const { preview, refused, busy } = usePreview(unit, request, settings.jobs, version);
  const plan = preview?.plan ?? null;
  const node = settings.node;
  const nodes = request.nodes ?? 1;
  const at = (field: string) => refused?.field === field;
  const modes = nodes > 1 ? MULTI_MODES : MODES;
  const fallbackMode = nodes > 1 ? (settings.allocation.multi_node ?? 'full') : (settings.allocation.single_node ?? 'gpu-proportional');
  const memoryMax = node.memory ? parseMemory(node.memory) : null;
  const memoryAsked = request.mem_per_node ? parseMemory(request.mem_per_node) : null;
  const manual = new Set(renderOptions(settings.sbatch));
  const manualSrun = new Set(renderOptions(settings.srun));
  const changed = Object.keys(cleanRequest(request)).length > 0;

  return (
    <div className="cx-whatif">
      <NodeGraphic node={node} plan={plan} busy={busy} onGpus={node.gpus ? (n) => set({ gpus_per_node: n }) : undefined} />
      <div className="cx-whatif__controls">
        <div className={`cx-whatif__line${at('nodes') ? ' cx-whatif__line--refused' : ''}`}>
          <span className="cx-whatif__name">Nodes</span>
          <Stepper
            label="Nodes"
            value={request.nodes}
            start={2}
            max={settings.allocation.max_nodes ?? 64}
            unset="1"
            invalid={at('nodes')}
            onChange={(n) =>
              set({
                nodes: n,
                mode: n && n > 1 && request.mode && !MULTI_MODES.some((m) => m.value === request.mode) ? null : request.mode,
              })
            }
          />
        </div>
        {nodes > 1 && <div className="cx-sheet__note cx-sheet__note--warn">{MULTI_NODE}</div>}
        {!node.gpus && (
          <div className={`cx-whatif__line${at('gpus_per_node') ? ' cx-whatif__line--refused' : ''}`}>
            <span className="cx-whatif__name">GPUs per node</span>
            <Stepper
              label="GPUs per node"
              value={request.gpus_per_node}
              max={64}
              unset="default"
              invalid={at('gpus_per_node')}
              onChange={(n) => set({ gpus_per_node: n })}
            />
          </div>
        )}
        <div className={at('cpus_per_node') ? 'cx-whatif__line--refused' : undefined}>
          <Range
            label="CPUs"
            min={1}
            max={node.cpus ?? 256}
            value={request.cpus_per_node ?? null}
            fallback={plan?.cpus_per_node ?? null}
            words={(n) => String(n)}
            onChange={(n) => set({ cpus_per_node: n })}
          />
        </div>
        <div className={at('mem_per_node') ? 'cx-whatif__line--refused' : undefined}>
          <Range
            label="Memory"
            min={1024}
            max={memoryMax ?? 2_097_152}
            step={1024}
            value={memoryAsked}
            fallback={plan?.memory_per_node_mib ?? null}
            words={memoryWords}
            onChange={(n) => set({ mem_per_node: n === null ? null : `${n}M` })}
          />
        </div>
        <div className={at('mode') ? 'cx-whatif__line--refused' : undefined}>
          <Choices<Mode>
            label="Mode of the request"
            items={modes.map((m) => ({ value: m.value, label: m.value === fallbackMode ? `${m.label} (default)` : m.label }))}
            value={request.mode ?? fallbackMode}
            onChange={(mode) => set({ mode: mode === fallbackMode ? null : mode })}
          />
        </div>
        {changed && (
          <button type="button" className="cx-link cx-whatif__reset" onClick={() => setWhatIf(unit, {})}>
            Back to the defaults
          </button>
        )}
      </div>
      <div className="cx-lines" aria-live="polite">
        {refused && refused.field && <div className="cx-lines__refused">The gateway refuses this: {refused.message}</div>}
        {refused && !refused.field && (
          <Warning
            what="The gateway cannot render a job with these settings."
            why={refused.message}
            machine={unit.split('.')[0]}
            table={`targets.${unit.split('.')[0]}.slurm`}
          />
        )}
        {preview && (
          <div className={refused ? 'cx-lines__stale' : undefined}>
            <Line name="sbatch" args={preview.sbatch} manual={manual} />
            <Line name="srun" args={preview.srun} manual={manualSrun} />
          </div>
        )}
        {!preview && busy && <Spinner />}
        {!compact && (
          <div className="cx-lines__legend">
            <span className="cx-arg cx-arg--calc">calculated</span> from the request, <span className="cx-arg">set</span> in the settings.
            Rendered by the gateway; nothing is submitted.
          </div>
        )}
      </div>
    </div>
  );
}

function Line({ name, args, manual }: { name: string; args: string[]; manual: Set<string> }) {
  return (
    <div className="cx-line">
      <span className="cx-line__name">{name}</span>
      <code className="cx-line__args">
        {args.length === 0 && <span className="cx-node__none">no options</span>}
        {args.map((arg, i) => (
          <span key={`${arg}-${i}`} className={`cx-arg${manual.has(arg) ? '' : ' cx-arg--calc'}`}>
            {arg}
          </span>
        ))}
      </code>
    </div>
  );
}
