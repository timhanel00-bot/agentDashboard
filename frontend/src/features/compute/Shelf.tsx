/**
 * The image shelf: one cartridge per image preset. Drag one into a rack's free slot to make an
 * environment from it, or onto "+ machine" below the racks to add a machine with it.
 */
import { Disc } from 'lucide-react';
import { motion } from 'motion/react';
import type { PointerEvent as ReactPointerEvent } from 'react';
import { IMAGES } from '../bridge/AddBridge';
import { PresetCartridges } from './JobPresets';
import type { JobPreset } from './store';

export type Cartridge = (typeof IMAGES)[number];

export function Shelf({
  empty,
  away,
  slurm,
  onPick,
  onPickPreset,
}: {
  /** No machine yet: the shelf says how to add the first one. */
  empty: boolean;
  /** A form is open in a rack: the image is chosen, and the shelf would cover the form. */
  away: boolean;
  onPick: (image: Cartridge, e: ReactPointerEvent) => void;
  /** A unit runs in Slurm jobs: the job presets are shown too. */
  slurm: boolean;
  onPickPreset: (preset: JobPreset, e: ReactPointerEvent) => void;
}) {
  return (
    <motion.div
      className="cx-shelf"
      initial={{ y: 40, opacity: 0 }}
      animate={{ y: away ? 130 : 0, opacity: away ? 0 : 1, visibility: away ? 'hidden' : 'visible' }}
      transition={{ delay: away ? 0 : 0.1, type: 'spring', stiffness: 220, damping: 26 }}
    >
      <div className="cx-shelf__label">
        Images{' '}
        <span className="cx-shelf__hint">
          {empty
            ? '· what a container starts from; add your first machine above, or drag an image onto it'
            : '· drag one onto a machine to add an environment there'}
        </span>
      </div>
      <div className="cx-shelf__row">
        {IMAGES.map((image) => (
          <CartridgeView key={image.short} image={image} onPick={onPick} />
        ))}
      </div>
      {slurm && (
        <>
          <div className="cx-shelf__label cx-shelf__label--next">
            Job presets <span className="cx-shelf__hint">· drag one onto a unit in Slurm jobs to give its jobs these sbatch options</span>
          </div>
          <PresetCartridges onPick={onPickPreset} />
        </>
      )}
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
