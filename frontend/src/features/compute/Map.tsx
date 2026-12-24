/**
 * The Map: a patch bay. This computer's gateway on the left, the machines as racks of
 * environments in the middle, the scopes on the right; cords, cables and live lines between them.
 * Pull a cable from a port onto a scope to offer it there, drag a plug off to unplug it, drop an
 * image cartridge into a rack.
 */
import { AnimatePresence, motion } from 'motion/react';
import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react';
import { useDashboard } from '../../app/store';
import { setOffer } from '../bridge/store';
import { unitColour } from '../bridge/units';
import { CordLabels, Cords, LineCounts, Plugs, Wires } from './Cables';
import { dropEffect, focusOf, model, taskDots, within, type Topology } from './derive';
import { AddMachine } from './AddMachine';
import { FileEditor } from './FileEditor';
import { Hub } from './Hub';
import { cablePath, layout as computeLayout, type CableLayout, type Point } from './layout';
import { Rack } from './Machine';
import { ScopeBox, TaskPill } from './ScopeBox';
import type { KindPreset } from './kinds';
import { KindGhost } from './KindShelf';
import { CartridgeGhost, Shelf, type Cartridge } from './Shelf';
import { Sheet } from './Sheet';
import { blockOf } from './status';
import { useCompute } from './store';

/** Width of the side sheet (compute.css `.cx-sheet`). */
const SHEET_W = 400;

type Drag =
  | {
      kind: 'cable';
      unit: string;
      from: Point;
      cable: CableLayout | null;
      at: Point;
      over: string | null;
      moved: boolean;
      start: Point;
    }
  | {
      kind: 'image';
      image: Cartridge;
      client: Point;
      over: string | null;
      moved: boolean;
      start: Point;
    }
  | {
      kind: 'job-kind';
      preset: KindPreset;
      client: Point;
      over: string | null;
      moved: boolean;
      start: Point;
    };

/** The innermost drop target under the pointer (`data-drop` on boxes, pills, slots, modules)
 * that takes what is dragged: a job kind goes onto a unit, everything else past it. */
function dropAt(x: number, y: number, units = false): string | null {
  for (const el of document.elementsFromPoint(x, y)) {
    let at = (el as HTMLElement).closest?.('[data-drop]') ?? null;
    while (at) {
      const drop = at.getAttribute('data-drop') ?? '';
      if (drop && drop.startsWith('unit:') === units) return drop;
      at = at.parentElement?.closest('[data-drop]') ?? null;
    }
  }
  return null;
}

export function ComputeMap({ topology }: { topology: Topology }) {
  const projectId = useDashboard((s) => s.projectId);
  const collapsed = useCompute((s) => s.collapsed);
  const form = useCompute((s) => s.form);
  const formH = useCompute((s) => s.formH);
  const editor = useCompute((s) => s.editor);
  const hover = useCompute((s) => s.hover);
  const layers = useCompute((s) => s.layers);
  const selection = useCompute((s) => s.selection);
  const [drag, setDrag] = useState<Drag | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const stage = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const map = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = map.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(() => setWidth(el.clientWidth));
    observer.observe(el);
    setWidth(el.clientWidth);
    return () => observer.disconnect();
  }, []);
  // The side sheet takes the right edge: the map makes room for it.
  const room = Math.max(0, width - (selection ? SHEET_W : 0));

  const m = useMemo(() => model(topology), [topology]);
  const layout = useMemo(
    () =>
      computeLayout(
        topology,
        {
          collapsed,
          currentProject: projectId ? `project:${projectId}` : null,
          form: form?.machine ?? null,
          formH,
          width: room,
        },
        m,
      ),
    [topology, collapsed, projectId, form, formH, m, room],
  );
  const focus = useMemo(() => (drag ? null : focusOf(m, hover)), [m, hover, drag]);
  const dots = useMemo(() => Object.fromEntries(layout.tasks.map((t) => [t.id, taskDots(m, t.id)])), [layout, m]);

  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(null), 4000);
    return () => clearTimeout(timer);
  }, [notice]);

  const say = useCallback((error: unknown) => setNotice(error instanceof Error ? error.message : String(error)), []);

  const toStage = (clientX: number, clientY: number): Point => {
    const rect = stage.current?.getBoundingClientRect();
    return { x: clientX - (rect?.left ?? 0), y: clientY - (rect?.top ?? 0) };
  };

  const onPort = (unit: string, e: ReactPointerEvent) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const port = layout.racks.flatMap((r) => r.modules).find((mod) => mod.id === unit)?.port;
    if (!port) return;
    const start = { x: e.clientX, y: e.clientY };
    setDrag({
      kind: 'cable',
      unit,
      from: port,
      cable: null,
      at: toStage(e.clientX, e.clientY),
      over: null,
      moved: false,
      start,
    });
  };

  const onPlug = (cable: CableLayout, e: ReactPointerEvent) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const start = { x: e.clientX, y: e.clientY };
    setDrag({
      kind: 'cable',
      unit: cable.unit,
      from: cable.from,
      cable,
      at: cable.plug,
      over: `scope:${cable.scope}`,
      moved: false,
      start,
    });
  };

  const onPick = (image: Cartridge, e: ReactPointerEvent) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const start = { x: e.clientX, y: e.clientY };
    setDrag({
      kind: 'image',
      image,
      client: start,
      over: null,
      moved: false,
      start,
    });
  };

  const onPickKind = (preset: KindPreset, e: ReactPointerEvent) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const start = { x: e.clientX, y: e.clientY };
    setDrag({ kind: 'job-kind', preset, client: start, over: null, moved: false, start });
  };

  // While something is dragged: follow the pointer, and finish on release.
  const dragging = drag !== null;
  const latest = useRef(drag);
  latest.current = drag;
  useEffect(() => {
    if (!dragging) return;
    const move = (e: PointerEvent) => {
      const now = latest.current;
      if (!now) return;
      const moved = now.moved || Math.hypot(e.clientX - now.start.x, e.clientY - now.start.y) > 4;
      const over = dropAt(e.clientX, e.clientY, now.kind === 'job-kind');
      if (now.kind === 'job-kind') useCompute.getState().setKindOver(moved ? (over?.slice(5) ?? '') : null);
      if (now.kind === 'cable') setDrag({ ...now, at: toStage(e.clientX, e.clientY), over, moved });
      else
        setDrag({
          ...now,
          client: { x: e.clientX, y: e.clientY },
          over,
          moved,
        });
    };
    const up = (e: PointerEvent) => {
      const done = latest.current;
      setDrag(null);
      useCompute.getState().setKindOver(null);
      if (done) void finish(done, dropAt(e.clientX, e.clientY, done.kind === 'job-kind'));
    };
    const cancel = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      setDrag(null);
      useCompute.getState().setKindOver(null);
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
    window.addEventListener('keydown', cancel);
    return () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
      window.removeEventListener('keydown', cancel);
    };
    // finish and toStage read the current layout through refs and state setters only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dragging]);

  async function finish(done: Drag, over: string | null) {
    const store = useCompute.getState();
    if (done.kind === 'image') {
      const image = done.image.value;
      const blocked = (id: string) => blockOf(topology.gateway, m.groups.find((g) => g.id === id)?.machine ?? null, id);
      // A rack that cannot take it says why, with what helps, and shakes: never nothing.
      const place = (id: string) => {
        const block = blocked(id);
        if (!block) return store.openForm(id, image);
        store.refuse(id);
        setNotice(`No environment on ${m.groups.find((g) => g.id === id)?.machine?.name ?? id}: ${block.text}`);
      };
      if (!done.moved) {
        // A click: the selected machine, else the first one that takes environments, else the
        // first machine (which says why not); with no machine at all, a new machine.
        const chosen = store.selection?.kind === 'machine' ? store.selection.id : null;
        const target = chosen ?? m.groups.find((g) => !blocked(g.id))?.id ?? m.groups[0]?.id;
        if (target) place(target);
        else store.select({ kind: 'add-machine', id: 'new', image });
        return;
      }
      if (over?.startsWith('rack:')) place(over.slice(5));
      else if (over === 'machine' && topology.gateway.available) store.select({ kind: 'add-machine', id: 'new', image });
      return;
    }
    if (done.kind === 'job-kind') {
      // A click: the selected environment; a drop: the one under the pointer.
      const chosen = store.selection?.kind === 'unit' ? store.selection.id : null;
      const id = done.moved ? (over?.slice(5) ?? null) : chosen;
      const target = id ? m.units[id] : null;
      if (!target) {
        if (!done.moved) setNotice('Drag the job kind onto an environment of a machine that runs its containers in Slurm jobs.');
        return;
      }
      if (!target.jobs || !target.configured) {
        store.refuse(target.parent ?? target.id);
        setNotice(`${target.name} runs its container on the login host. Job kinds are for machines that run them in Slurm jobs (the machine's Slurm settings).`);
        return;
      }
      store.select({ kind: 'new-kind', id: target.id, preset: done.preset.id });
      return;
    }
    const unit = m.units[done.unit];
    const name = unit?.name ?? done.unit;
    if (!done.moved) {
      store.select({ kind: 'unit', id: done.unit });
      return;
    }
    const scope = over?.startsWith('scope:') ? over.slice(6) : null;
    try {
      if (!done.cable) {
        if (!scope) return;
        const effect = dropEffect(m, done.unit, scope);
        if (effect.kind === 'already') {
          setNotice(`${name} is already offered there, through ${m.scopes[effect.from]?.scope.name ?? effect.from}.`);
          return;
        }
        await setOffer(done.unit, name, scope, true);
        return;
      }
      const from = done.cable.scope;
      if (scope === from) return;
      if (!scope) {
        await setOffer(done.unit, name, from, false);
        return;
      }
      if (within(m, scope, from)) {
        setNotice(`${name} is already offered there, through ${m.scopes[from]?.scope.name ?? from}.`);
        return;
      }
      // Move: offer at the new place first, then take the old rule away if it is still there.
      await setOffer(done.unit, name, scope, true);
      const after = useCompute.getState();
      await after.load();
      const still = useCompute.getState().topology?.entries.some((e) => e.unit === done.unit && e.scope === from && e.offered);
      if (still) await setOffer(done.unit, name, from, false);
    } catch (error) {
      say(error);
    }
  }

  const cableDrag = drag?.kind === 'cable' && drag.moved ? drag : null;
  const overScope = cableDrag?.over?.startsWith('scope:') ? cableDrag.over.slice(6) : null;
  const dropState = (scope: string): 'can' | 'over' | 'already' | null => {
    if (!cableDrag) return null;
    const effect = dropEffect(m, cableDrag.unit, scope);
    if (overScope === scope)
      return effect.kind === 'offer' && !(cableDrag.cable && within(m, scope, cableDrag.cable.scope)) ? 'over' : 'already';
    return effect.kind === 'offer' ? 'can' : null;
  };
  const imageOver = drag?.kind === 'image' && drag.moved ? drag.over : null;
  const dimUnit = (unit: string) => focus !== null && !focus.units.has(unit);
  const dimMachine = (machine: string) => focus !== null && !focus.machines.has(machine);

  return (
    <div
      className={`cx-map${dragging ? ' cx-map--dragging' : ''}${drag?.kind === 'job-kind' && drag.moved ? ' cx-map--kind-drag' : ''}${selection ? ' cx-map--sheet' : ''}`}
      ref={map}
    >
      <div className="cx-scroll">
        <div className="cx-stage" ref={stage} style={{ width: layout.width, height: layout.height }}>
          <div className="cx-zone" style={{ left: layout.columns.hub }}>
            This computer
          </div>
          <div className="cx-zone" style={{ left: layout.columns.machines }}>
            Machines
          </div>
          <div className="cx-zone" style={{ left: layout.columns.scopes }}>
            Who may use them
          </div>
          <Cords layout={layout} m={m} focus={focus} />
          <AnimatePresence initial={false}>
            {layout.boxes.map((box) => (
              <ScopeBox
                key={box.id}
                box={box}
                m={m}
                railW={layout.railW}
                dim={focus !== null && !focus.scopes.has(box.id)}
                dimUnit={dimUnit}
                drop={dropState(box.id)}
                onError={say}
              />
            ))}
            {layout.tasks.map((task) => (
              <TaskPill
                key={task.id}
                task={task}
                m={m}
                dots={dots[task.id] ?? []}
                dim={focus !== null && !focus.scopes.has(task.scope)}
                drop={dropState(task.scope)}
              />
            ))}
          </AnimatePresence>
          <Wires layout={layout} m={m} focus={focus} layers={layers} dragging={cableDrag?.cable?.id ?? null} />
          <Hub rect={layout.hub} gateway={topology.gateway} m={m} />
          <AnimatePresence initial={false}>
            {m.groups.map((group) => {
              const rack = layout.racks.find((r) => r.id === group.id);
              return rack ? (
                <Rack
                  key={group.id}
                  group={group}
                  rack={rack}
                  gateway={topology.gateway}
                  colours={m.colours}
                  dimUnit={dimUnit}
                  dimMachine={dimMachine}
                  dragging={drag?.kind === 'image' && drag.moved}
                  over={imageOver === `rack:${group.id}`}
                  onPort={onPort}
                />
              ) : null;
            })}
          </AnimatePresence>
          <AddMachine
            rect={layout.add}
            hub={layout.hub}
            first={!m.groups.length}
            available={topology.gateway.available}
            dragging={drag?.kind === 'image' && drag.moved}
            over={imageOver === 'machine'}
          />
          <CordLabels layout={layout} focus={focus} />
          <Plugs layout={layout} m={m} focus={focus} layers={layers} dragging={cableDrag?.cable?.id ?? null} onPlug={onPlug} />
          <LineCounts layout={layout} layers={layers} />
          {cableDrag && (
            <svg className="cx-wires cx-wires--drag" width={layout.width} height={layout.height} aria-hidden>
              <g
                className="cx-cable cx-cable--drag"
                style={{
                  ['--cx-unit' as string]: unitColour(m.colours[cableDrag.unit]),
                }}
              >
                <path className="cx-cable__jacket" d={cablePath(cableDrag.from, cableDrag.at)} />
                <path className="cx-cable__core" d={cablePath(cableDrag.from, cableDrag.at)} />
              </g>
              <circle
                className="cx-drag-plug"
                cx={cableDrag.at.x}
                cy={cableDrag.at.y}
                r={7}
                style={{
                  ['--cx-unit' as string]: unitColour(m.colours[cableDrag.unit]),
                }}
              />
            </svg>
          )}
        </div>
      </div>
      <Shelf
        empty={!m.groups.length}
        away={form !== null}
        kinds={topology.units.some((u) => u.jobs && u.configured)}
        onPick={onPick}
        onPickKind={onPickKind}
      />
      {drag?.kind === 'image' && drag.moved && <CartridgeGhost image={drag.image} x={drag.client.x} y={drag.client.y} />}
      {drag?.kind === 'job-kind' && drag.moved && <KindGhost preset={drag.preset} x={drag.client.x} y={drag.client.y} />}
      <AnimatePresence>
        {notice && (
          <motion.div
            className="cx-notice"
            role="status"
            initial={{ opacity: 0, y: -8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -8 }}
          >
            {notice}
          </motion.div>
        )}
      </AnimatePresence>
      <AnimatePresence>{selection && <Sheet key="sheet" m={m} selection={selection} />}</AnimatePresence>
      <AnimatePresence>{editor && <FileEditor key="file" open={editor} />}</AnimatePresence>
    </div>
  );
}
