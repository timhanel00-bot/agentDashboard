/**
 * "+ machine": the free place at the end of the machines column, where the new machine will
 * appear. Click it, or drop an image on it to start the form with that image.
 */
import { Plus, Server } from 'lucide-react';
import { motion } from 'motion/react';
import { IMAGES } from '../bridge/images';
import { SPRING } from './Hub';
import { tautPath, type Rect } from './layout';
import { useCompute } from './store';

export function AddMachine({
  rect,
  hub,
  first,
  available,
  dragging,
  over,
}: {
  rect: Rect;
  hub: Rect;
  /** No machine yet: the place says what a machine is, with a faint cord to the gateway. */
  first: boolean;
  available: boolean;
  /** An image is dragged. */
  dragging: boolean;
  /** It is over this place. */
  over: boolean;
}) {
  const select = useCompute((s) => s.select);
  const selected = useCompute((s) => s.selection?.kind === 'add-machine');
  const cord = tautPath({ x: hub.x + hub.w, y: hub.y + 84 }, { x: rect.x, y: rect.y + rect.h / 2 });
  return (
    <>
      {first && (
        <svg className="cx-wires cx-add__cord" width={rect.x} height={rect.y + rect.h} aria-hidden>
          <path d={cord} />
        </svg>
      )}
      <motion.button
        type="button"
        className={`cx-add${first ? ' cx-add--first' : ''}${dragging && available ? ' cx-add--can' : ''}${over && available ? ' cx-add--over' : ''}${
          selected ? ' cx-add--selected' : ''
        }`}
        data-drop={available ? 'machine' : undefined}
        disabled={!available}
        aria-label="Add a machine"
        initial={false}
        animate={{ x: rect.x, y: rect.y, width: rect.w, height: rect.h }}
        transition={SPRING}
        onClick={() => select({ kind: 'add-machine', id: 'new', image: IMAGES[0].value })}
      >
        <span className="cx-add__label">
          {first ? <Server size={16} /> : <Plus size={15} />}
          {first ? 'Add your first machine' : 'machine'}
          {!first && <span className="cx-slot__hint">{available ? 'click, or drop an image' : 'set up computeMCP first'}</span>}
        </span>
        {first && (
          <span className="cx-add__text">
            {available
              ? 'A computer you reach with SSH. The gateway logs in to it and runs your containers there. Click, or drop an image here to start with it.'
              : 'A computer you reach with SSH. Set up computeMCP on this computer first: gateway card on the left.'}
          </span>
        )}
      </motion.button>
    </>
  );
}
