/**
 * The wires of the Map: one cord per machine from the hub (its login), one cable per stored offer
 * from an environment's port to a scope (the rule), and live lines to the tasks that have a unit
 * open. Plugs at the cable ends can be dragged to move or unplug an offer.
 */
import { AnimatePresence, motion } from 'motion/react';
import { Fragment, type PointerEvent as ReactPointerEvent } from 'react';
import { initials, unitColour } from '../bridge/units';
import { taskColour } from './slurm';
import type { Focus, Model } from './derive';
import { SPRING } from './Hub';
import type { CableLayout, Layout, Point } from './layout';
import type { Layers } from './store';
import { useCompute } from './store';

const DRAW = { duration: 0.7, ease: [0.2, 0, 0, 1] } as const;

/** Cords between the hub and the racks: what the shared login of each machine does. */
export function Cords({ layout, m, focus }: { layout: Layout; m: Model; focus: Focus | null }) {
  return (
    <svg className="cx-wires cx-wires--cords" width={layout.width} height={layout.height} aria-hidden>
      <AnimatePresence initial={false}>
        {layout.cords.map((cord) => {
          const machine = m.units[cord.id];
          const state = machine?.login || 'disconnected';
          const dim = focus !== null && !focus.machines.has(cord.id);
          return (
            <motion.g
              key={cord.id}
              className={`cx-cord cx-cord--${state}${dim ? ' cx-dim' : ''}`}
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
            >
              <motion.path className="cx-cord__jacket" initial={false} animate={{ d: cord.d }} transition={SPRING} />
              <motion.path
                className="cx-cord__core"
                initial={{ pathLength: 0, d: cord.d }}
                animate={{ d: cord.d, pathLength: 1 }}
                transition={{ ...SPRING, pathLength: DRAW }}
              />
              <motion.path className="cx-cord__flow" initial={false} animate={{ d: cord.d }} transition={SPRING} />
            </motion.g>
          );
        })}
      </AnimatePresence>
    </svg>
  );
}

/** Labels of the cords and the sockets on the hub, above everything else. */
export function CordLabels({ layout, focus }: { layout: Layout; focus: Focus | null }) {
  return (
    <>
      {layout.cords.map((cord, i) => {
        const start = cordStart(layout, i);
        const dim = focus !== null && !focus.machines.has(cord.id);
        return (
          <Fragment key={cord.id}>
            <motion.span
              className={`cx-socket${dim ? ' cx-dim' : ''}`}
              initial={false}
              animate={{ x: start.x - 6, y: start.y - 6 }}
              transition={SPRING}
            />
            <motion.span
              className={`cx-cord-label${dim ? ' cx-dim' : ''}`}
              initial={{ opacity: 0, x: cord.mid.x, y: cord.mid.y }}
              animate={{ opacity: 1, x: cord.mid.x, y: cord.mid.y }}
              transition={SPRING}
            >
              {cord.label}
            </motion.span>
          </Fragment>
        );
      })}
    </>
  );
}

function cordStart(layout: Layout, i: number): Point {
  const d = layout.cords[i].d.split(' ');
  return { x: Number(d[1]), y: Number(d[2]) };
}

export function Wires({
  layout,
  m,
  focus,
  layers,
  dragging,
}: {
  layout: Layout;
  m: Model;
  focus: Focus | null;
  layers: Layers;
  /** The cable being dragged: hidden at its old place. */
  dragging: string | null;
}) {
  const setHover = useCompute((s) => s.setHover);
  const rules = layers !== 'live';
  const live = layers !== 'rules';
  return (
    <svg className="cx-wires cx-wires--cables" width={layout.width} height={layout.height}>
      <AnimatePresence initial={false}>
        {rules &&
          layout.cables.map((cable) => {
            const dim = focus !== null && !(focus.units.has(cable.unit) && focus.scopes.has(cable.scope));
            const colour = unitColour(m.colours[cable.unit]);
            return (
              <motion.g
                key={cable.id}
                className={`cx-cable${dim ? ' cx-dim' : ''}${dragging === cable.id ? ' cx-cable--lifted' : ''}`}
                style={{ ['--cx-unit' as string]: colour }}
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0, transition: { duration: 0.25 } }}
                onPointerEnter={() => setHover({ kind: 'unit', id: cable.unit })}
                onPointerLeave={() => setHover(null)}
              >
                <motion.path className="cx-cable__jacket" initial={false} animate={{ d: cable.d }} transition={SPRING} />
                <motion.path
                  className="cx-cable__core"
                  initial={{ pathLength: 0, d: cable.d }}
                  animate={{ d: cable.d, pathLength: 1 }}
                  transition={{ ...SPRING, pathLength: DRAW }}
                />
                <motion.path className="cx-cable__hit" initial={false} animate={{ d: cable.d }} transition={SPRING} />
              </motion.g>
            );
          })}
        {live &&
          layout.lines.map((line) => {
            const dim = focus !== null && !(focus.units.has(line.unit) && focus.scopes.has(line.target));
            return (
              <motion.g
                key={line.id}
                className={`cx-live cx-live--${line.kind}${line.mandate ? ' cx-live--mandate' : ''}${dim ? ' cx-dim' : ''}`}
                style={{
                  ['--cx-unit' as string]: unitColour(m.colours[line.unit]),
                }}
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0 }}
              >
                <motion.path className="cx-live__glow" initial={false} animate={{ d: line.d }} transition={SPRING} />
                <motion.path className="cx-live__line" initial={false} animate={{ d: line.d }} transition={SPRING} />
              </motion.g>
            );
          })}
        {live &&
          layout.jobLines.map((line) => {
            const dim = focus !== null && !focus.scopes.has(`node:${line.task}`);
            return (
              <motion.path
                key={`job:${line.id}`}
                className={`cx-job-line${line.waiting ? ' cx-job-line--waiting' : ''}${dim ? ' cx-dim' : ''}`}
                style={{ ['--cx-job' as string]: taskColour(line.task) }}
                initial={{ opacity: 0, pathLength: 0, d: line.d }}
                animate={{ opacity: 1, pathLength: 1, d: line.d }}
                exit={{ opacity: 0 }}
                transition={{ ...SPRING, pathLength: DRAW }}
              />
            );
          })}
      </AnimatePresence>
    </svg>
  );
}

/** The plugs at the scope end of each cable: drag to move or unplug, click to select the unit. */
export function Plugs({
  layout,
  m,
  focus,
  layers,
  dragging,
  onPlug,
}: {
  layout: Layout;
  m: Model;
  focus: Focus | null;
  layers: Layers;
  dragging: string | null;
  onPlug: (cable: CableLayout, e: ReactPointerEvent) => void;
}) {
  if (layers === 'live') return null;
  return (
    <AnimatePresence initial={false}>
      {layout.cables.map((cable) => {
        const unit = m.units[cable.unit];
        const name = unit?.name ?? cable.unit;
        const scope = m.scopes[cable.scope]?.scope.name ?? cable.scope;
        const dim = focus !== null && !(focus.units.has(cable.unit) && focus.scopes.has(cable.scope));
        return (
          <motion.span
            key={cable.id}
            className={`cx-plug${dim ? ' cx-dim' : ''}${dragging === cable.id ? ' cx-plug--lifted' : ''}`}
            style={{
              ['--cx-unit' as string]: unitColour(m.colours[cable.unit]),
            }}
            role="button"
            tabIndex={-1}
            title={`${name} (${initials(name)}) is offered to ${scope}. Drag the plug to move it, or off the boxes to unplug it.`}
            aria-label={`Plug of ${name} in ${scope}`}
            initial={{
              opacity: 0,
              scale: 0.4,
              x: cable.plug.x - 7,
              y: cable.plug.y - 7,
            }}
            animate={{
              opacity: 1,
              scale: 1,
              x: cable.plug.x - 7,
              y: cable.plug.y - 7,
            }}
            exit={{ opacity: 0, scale: 0.4 }}
            transition={SPRING}
            onPointerDown={(e) => onPlug(cable, e)}
          />
        );
      })}
    </AnimatePresence>
  );
}

/** Live-line counts where a collapsed box stands for several tasks. */
export function LineCounts({ layout, layers }: { layout: Layout; layers: Layers }) {
  if (layers === 'rules') return null;
  return (
    <>
      {layout.lines
        .filter((l) => l.count > 1)
        .map((line) => {
          const parts = line.d.split(/[ ,]+/);
          const x = Number(parts.at(-2));
          const y = Number(parts.at(-1));
          return (
            <motion.span key={line.id} className="cx-line-count" initial={false} animate={{ x: x - 34, y: y - 24 }} transition={SPRING}>
              ×{line.count}
            </motion.span>
          );
        })}
    </>
  );
}
