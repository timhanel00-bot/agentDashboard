/**
 * The image shelf: one cartridge per image preset. Drag one into a rack's free slot to make an
 * environment from it, or onto "+ machine" to add a machine with it.
 */
import { Disc, Plus } from 'lucide-react';
import { motion } from 'motion/react';
import type { PointerEvent as ReactPointerEvent } from 'react';
import { IMAGES } from '../bridge/AddBridge';
import { useCompute } from './store';

export type Cartridge = (typeof IMAGES)[number];

export function Shelf({
  available,
  empty,
  over,
  onPick,
}: {
  available: boolean;
  /** No machine yet: the shelf says how to add the first one. */
  empty: boolean;
  over: string | null;
  onPick: (image: Cartridge, e: ReactPointerEvent) => void;
}) {
  const select = useCompute((s) => s.select);
  return (
    <motion.div
      className="cx-shelf"
      initial={{ y: 40, opacity: 0 }}
      animate={{ y: 0, opacity: 1 }}
      transition={{ delay: 0.1, type: 'spring', stiffness: 220, damping: 26 }}
    >
      <div className="cx-shelf__label">
        Images{' '}
        <span className="cx-shelf__hint">
          {empty
            ? '· drag one onto + machine, or click it, to add your first machine'
            : '· drag an image onto a machine to add an environment there, or onto + machine for a new machine'}
        </span>
      </div>
      <div className="cx-shelf__row">
        {IMAGES.map((image) => (
          <CartridgeView key={image.short} image={image} onPick={onPick} />
        ))}
        <button
          type="button"
          className={`cx-shelf__machine${over === 'machine' ? ' cx-shelf__machine--over' : ''}${empty ? ' cx-shelf__machine--first' : ''}`}
          data-drop={available ? 'machine' : undefined}
          disabled={!available}
          title={available ? 'Add a machine' : 'Set up computeMCP first'}
          onClick={() => select({ kind: 'add-machine', id: 'new', image: IMAGES[0].value })}
        >
          <Plus size={16} /> machine
        </button>
      </div>
    </motion.div>
  );
}

function CartridgeView({ image, onPick }: { image: Cartridge; onPick: (image: Cartridge, e: ReactPointerEvent) => void }) {
  return (
    <div
      className={`cx-cartridge cx-cartridge--${image.short.toLowerCase()}`}
      role="button"
      tabIndex={-1}
      title={image.value ? `${image.label}: ${image.value}` : 'Any image from a registry, with apt inside'}
      aria-label={`Image ${image.short}`}
      onPointerDown={(e) => onPick(image, e)}
    >
      <span className="cx-cartridge__notch" />
      <Disc size={14} className="cx-cartridge__icon" />
      <span className="cx-cartridge__name">{image.short}</span>
      <span className="cx-cartridge__gpu">{image.gpu ? image.gpu.toUpperCase() : image.value ? 'CPU' : 'any'}</span>
    </div>
  );
}

/** The cartridge under the pointer while it is dragged. */
export function CartridgeGhost({ image, x, y }: { image: Cartridge; x: number; y: number }) {
  return (
    <motion.div
      className={`cx-cartridge cx-cartridge--ghost cx-cartridge--${image.short.toLowerCase()}`}
      style={{ left: x, top: y }}
      initial={{ scale: 1, rotate: 0 }}
      animate={{ scale: 1.08, rotate: -4 }}
      transition={{ type: 'spring', stiffness: 400, damping: 22 }}
    >
      <span className="cx-cartridge__notch" />
      <Disc size={14} className="cx-cartridge__icon" />
      <span className="cx-cartridge__name">{image.short}</span>
    </motion.div>
  );
}
