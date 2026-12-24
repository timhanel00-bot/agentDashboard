/**
 * "What would Slurm get?": a request for one job of a kind, drawn into the node and rendered by
 * the gateway (`/preview`, which logs in nowhere and submits nothing).
 */
import { useEffect, useState } from 'react';
import { Spinner } from '../../ui';
import { Range } from './controls';
import type { JobKind } from './kinds';
import { NodeGraphic } from './NodeGraphic';
import { cleanRequest, isCalculated, memoryWords, parseMemory, refusal, type Preview, type Request } from './slurm';
import { previewAllocation, useCompute } from './store';
import { Warning } from './Warning';

const NONE: Request = {};

function usePreview(unit: string, request: Request, version: unknown) {
  const [state, setState] = useState<{ preview: Preview | null; refused: { message: string; field: string } | null; busy: boolean }>({
    preview: null,
    refused: null,
    busy: false,
  });
  const key = JSON.stringify(cleanRequest(request));
  useEffect(() => {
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
  }, [unit, key, version]);
  return state;
}

/** The request controls, the node they fill and the lines sbatch and srun get. `kind` as it is
 * saved; `version` changes when it was saved again. */
export function WhatIf({ machine, kind, version }: { machine: string; kind: JobKind; version: string }) {
  const id = `${machine}/${kind.name}`;
  const unit = kind.default_unit || kind.units[0];
  const request = useCompute((s) => s.whatIf[id]) ?? NONE;
  const setWhatIf = useCompute((s) => s.setWhatIf);
  const set = (change: Partial<Request>) => setWhatIf(id, { ...request, ...change });
  const { preview, refused, busy } = usePreview(unit, { ...request, job_kind: kind.name }, version);
  const plan = preview?.plan ?? null;
  const gpu = kind.node_gpus > 0;
  const node = { cpus: kind.node_cpus, gpus: kind.node_gpus, memory: kind.node_memory_mib, title: gpu ? 'one node' : 'one job' };
  const line = (field: string) => (refused?.field === field ? 'cx-whatif__line--refused' : undefined);
  const changed = Object.keys(cleanRequest(request)).length > 0;

  return (
    <div className="cx-whatif">
      <NodeGraphic node={node} plan={plan} busy={busy} onGpus={gpu ? (n) => set({ gpus_per_node: n }) : undefined} />
      <div className="cx-whatif__controls">
        <div className={line('cpus_per_node')}>
          <Range
            label="CPUs"
            min={1}
            max={kind.node_cpus}
            value={request.cpus_per_node ?? null}
            fallback={plan?.cpus_per_node ?? null}
            words={(n) => String(n)}
            onChange={(n) => set({ cpus_per_node: n })}
          />
        </div>
        <div className={line('mem_per_node')}>
          <Range
            label="Memory"
            min={Math.min(1024, kind.node_memory_mib)}
            max={kind.node_memory_mib}
            step={1024}
            value={request.mem_per_node ? parseMemory(request.mem_per_node) : null}
            fallback={plan?.memory_per_node_mib ?? null}
            words={memoryWords}
            onChange={(n) => set({ mem_per_node: n === null ? null : `${n}M` })}
          />
        </div>
        {changed && (
          <button type="button" className="cx-link cx-whatif__reset" onClick={() => setWhatIf(id, {})}>
            Back to the defaults
          </button>
        )}
      </div>
      <div className="cx-lines" aria-live="polite">
        {refused && refused.field && <div className="cx-lines__refused">The gateway refuses this: {refused.message}</div>}
        {refused && !refused.field && (
          <Warning
            what="The gateway cannot render a job of this kind."
            why={refused.message}
            machine={machine}
            table={`targets.${machine}.queues.${kind.name}`}
          />
        )}
        {preview && (
          <div className={refused ? 'cx-lines__stale' : undefined}>
            <Line name="sbatch" args={preview.sbatch} />
            <Line name="srun" args={preview.srun} />
          </div>
        )}
        {!preview && busy && <Spinner />}
        <div className="cx-lines__legend">
          <span className="cx-arg cx-arg--calc">calculated</span> from the request, <span className="cx-arg">set</span> by the kind and the
          machine. Rendered by the gateway; nothing is submitted.
        </div>
      </div>
    </div>
  );
}

function Line({ name, args }: { name: string; args: string[] }) {
  return (
    <div className="cx-line">
      <span className="cx-line__name">{name}</span>
      <code className="cx-line__args">
        {args.length === 0 && <span className="cx-node__none">no options</span>}
        {args.map((arg, i) => (
          <span key={`${arg}-${i}`} className={`cx-arg${isCalculated(arg) ? ' cx-arg--calc' : ''}`}>
            {arg}
          </span>
        ))}
      </code>
    </div>
  );
}
