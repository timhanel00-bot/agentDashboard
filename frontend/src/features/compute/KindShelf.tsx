/** The shelf's job kinds: one cartridge per preset, to drag onto an environment of a machine
 * that runs its containers in Slurm jobs. */
import { Cpu, Layers, SlidersHorizontal, Timer, Zap } from 'lucide-react';
import { motion } from 'motion/react';
import type { PointerEvent as ReactPointerEvent } from 'react';
import { KIND_PRESETS, type KindPreset } from './kinds';

const KIND_ICON: Record<string, typeof Layers> = { gpu: Zap, cpu: Cpu, test: Timer, custom: SlidersHorizontal };

export function KindGroup({ onPick }: { onPick: (preset: KindPreset, e: ReactPointerEvent) => void }) {
  return (
    <div className="cx-shelf__group cx-shelf__group--kinds">
      <div className="cx-shelf__label">
        Job kinds <span className="cx-shelf__hint">· drag one onto an environment of a Slurm machine</span>
      </div>
      <div className="cx-shelf__row">
        {KIND_PRESETS.map((preset) => (
          <KindCartridge key={preset.id} preset={preset} onPick={onPick} />
        ))}
      </div>
    </div>
  );
}

function KindCartridge({ preset, onPick }: { preset: KindPreset; onPick: (preset: KindPreset, e: ReactPointerEvent) => void }) {
  const Icon = KIND_ICON[preset.id] ?? Layers;
  return (
    <div
      className={`cx-cartridge cx-cartridge--kind cx-cartridge--kind-${preset.id}`}
      role="button"
      tabIndex={-1}
      title={preset.title}
      aria-label={`Job kind ${preset.short}`}
      onPointerDown={(e) => onPick(preset, e)}
    >
      <span className="cx-cartridge__notch" />
      <Icon size={14} className="cx-cartridge__icon" />
      <span className="cx-cartridge__name">{preset.short}</span>
      <span className="cx-cartridge__gpu">{preset.tag}</span>
    </div>
  );
}

/** The job kind under the pointer while it is dragged. */
export function KindGhost({ preset, x, y }: { preset: KindPreset; x: number; y: number }) {
  const Icon = KIND_ICON[preset.id] ?? Layers;
  return (
    <motion.div
      className={`cx-cartridge cx-cartridge--ghost cx-cartridge--kind cx-cartridge--kind-${preset.id}`}
      style={{ left: x, top: y }}
      initial={{ scale: 1, rotate: 0 }}
      animate={{ scale: 1.08, rotate: -4 }}
      transition={{ type: 'spring', stiffness: 400, damping: 22 }}
    >
      <span className="cx-cartridge__notch" />
      <Icon size={14} className="cx-cartridge__icon" />
      <span className="cx-cartridge__name">{preset.short}</span>
    </motion.div>
  );
}
