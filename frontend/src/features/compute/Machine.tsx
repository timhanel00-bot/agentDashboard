/**
 * A machine as a rack: its environments are modules, each with a status light, its state in words
 * and a port on its right edge; the last slot takes a new one (drop an image anywhere on the rack,
 * or click) or says why it cannot, with what helps.
 */
import { AlertTriangle, Ban, Clock, KeyRound, Pencil, Plus, Server, Settings, Trash2, UserCog } from 'lucide-react';
import { AnimatePresence, motion } from 'motion/react';
import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react';
import { Button, Checkbox, ErrorText, Select, Spinner, TextInput, confirmAction } from '../../ui';
import { IMAGES } from '../bridge/AddBridge';
import { GpuNote } from '../bridge/GpuNote';
import { removeBridge, renameBridge } from '../bridge/store';
import type { UnitGroup } from '../bridge/units';
import { unitColour } from '../bridge/units';
import { JobLane } from './Jobs';
import { UpdateAction } from './Banner';
import { Advanced, advancedSummary, badHome, EMPTY_OPTIONS, limitsOf, LimitsField, MoreOptions, noLimitsReason, startLimits } from './EnvOptions';
import { idleShort, idleText, type Gateway, type Unit } from './derive';
import { SPRING } from './Hub';
import type { RackLayout } from './layout';
import { apptainerProblem, blockOf, stateOf, type Block } from './status';
import { addEnvironment, useCompute, useNow } from './store';

const GPU_LABEL: Record<string, string> = {
  nvidia: 'NV',
  amd: 'AMD',
  intel: 'INTEL',
};

export const LOGIN_TEXT: Record<string, string> = {
  connected: 'logged in',
  connecting: 'logging in',
  waiting: 'needs your code',
  failed: 'login failed',
  disconnected: 'not logged in',
  '': 'unknown',
};

/** Tasks that still name any unit of the group (open, or switched on for when they run again). */
export function namedBy(group: UnitGroup<Unit>): number {
  const units = [...(group.machine ? [group.machine] : []), ...group.environments];
  return new Set(units.flatMap((u) => u.open.map((t) => t.agent))).size;
}

/** Forget a unit the gateway does not have any more (the registry's remove), after asking. */
export async function forget(id: string, name: string, tasks: number): Promise<boolean> {
  const ok = await confirmAction({
    title: `Forget ${name}?`,
    body:
      `The gateway has no ${id} any more. ` +
      (tasks ? `${tasks} task${tasks === 1 ? '' : 's'} still name it; they lose it, ` : 'It is ') +
      'and its offers in all scopes are dropped. Nothing changes on any host.',
    confirmLabel: 'Forget it',
    danger: true,
  });
  if (ok) await removeBridge(id);
  return ok;
}

/** A name being edited in place: Enter or leaving saves, Escape cancels. */
export function NameEdit({ name, label, onDone }: { name: string; label: string; onDone: (name: string | null) => void }) {
  const [draft, setDraft] = useState(name);
  const finish = (save: boolean) => onDone(save && draft.trim() && draft.trim() !== name ? draft.trim() : null);
  return (
    <input
      className="cx-name-edit"
      aria-label={label}
      autoFocus
      value={draft}
      maxLength={60}
      onChange={(e) => setDraft(e.target.value)}
      onFocus={(e) => e.target.select()}
      onClick={(e) => e.stopPropagation()}
      onDoubleClick={(e) => e.stopPropagation()}
      onPointerDown={(e) => e.stopPropagation()}
      onBlur={() => finish(true)}
      onKeyDown={(e) => {
        e.stopPropagation();
        if (e.key === 'Enter') finish(true);
        else if (e.key === 'Escape') finish(false);
      }}
    />
  );
}

/** Saves a new display name; a failure shows up in the toast of the Map. */
function useRename(id: string) {
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const done = (name: string | null) => {
    setEditing(false);
    if (name) renameBridge(id, name).catch(setError);
  };
  return { editing, start: () => setEditing(true), done, error };
}

export function Rack({
  group,
  rack,
  gateway,
  colours,
  dimUnit,
  dimMachine,
  dragging,
  over,
  preset = null,
  onPort,
}: {
  group: UnitGroup<Unit>;
  rack: RackLayout;
  gateway: Gateway;
  colours: Record<string, number>;
  dimUnit: (unit: string) => boolean;
  dimMachine: (machine: string) => boolean;
  /** An image is dragged: every rack says whether it takes it. */
  dragging: boolean;
  /** The image is over this rack. */
  over: boolean;
  /** A job preset is dragged: the drop target under it ('' none); null when none is dragged. */
  preset?: string | null;
  onPort: (unit: string, e: ReactPointerEvent) => void;
}) {
  const select = useCompute((s) => s.select);
  const selection = useCompute((s) => s.selection);
  const setHover = useCompute((s) => s.setHover);
  const form = useCompute((s) => s.form);
  const openForm = useCompute((s) => s.openForm);
  const shake = useCompute((s) => (s.shake?.machine === group.id ? s.shake.n : 0));
  const mandates = useCompute((s) => s.topology?.mandates);
  const managers = (mandates ?? []).filter((x) => x.machine === group.id && x.state === 'active').map((x) => x.agent_name);
  const now = useNow();
  const machine = group.machine;
  const name = machine?.name ?? group.id;
  const units = [...(machine ? [machine] : []), ...group.environments];
  const block = blockOf(gateway, machine, group.id);
  const ghost = !machine?.configured;
  const problem = machine && !ghost ? apptainerProblem(machine, units) : null;
  const login = machine?.login ?? '';
  const rename = useRename(group.id);
  const slotRect = {
    x: rack.slot.x - rack.rect.x,
    y: rack.slot.y - rack.rect.y,
    w: rack.slot.w,
    h: rack.slot.h,
  };
  const selected = selection?.kind === 'machine' && selection.id === group.id;
  const drop = dragging ? (block ? 'no' : 'ok') : null;

  return (
    <motion.div
      className={`cx-rack${selected ? ' cx-rack--selected' : ''}${ghost ? ' cx-rack--ghost' : ''}${dimMachine(group.id) ? ' cx-rack--dim' : ''}${
        drop ? ` cx-rack--drop-${drop}` : ''
      }${drop && over ? ' cx-rack--drop-over' : ''}`}
      data-machine={group.id}
      data-drop={`rack:${group.id}`}
      initial={{
        opacity: 0,
        scale: 0.96,
        x: rack.rect.x,
        y: rack.rect.y,
        width: rack.rect.w,
        height: rack.rect.h,
      }}
      animate={{
        opacity: 1,
        scale: 1,
        x: rack.rect.x,
        y: rack.rect.y,
        width: rack.rect.w,
        height: rack.rect.h,
      }}
      exit={{ opacity: 0, scale: 0.96 }}
      transition={SPRING}
    >
      <span className={`cx-rack__jack cx-rack__jack--${ghost ? 'ghost' : login || 'unknown'}`} aria-hidden />
      <span className="cx-rack__screw cx-rack__screw--tl" />
      <span className="cx-rack__screw cx-rack__screw--bl" />
      <div
        className="cx-rack__head"
        onPointerEnter={() => setHover({ kind: 'machine', id: group.id })}
        onPointerLeave={() => setHover(null)}
      >
        <Server size={16} className="cx-rack__icon" />
        {rename.editing && machine ? (
          <span className="cx-rack__title">
            <NameEdit name={name} label={`New name of ${name}`} onDone={rename.done} />
          </span>
        ) : (
          <button
            type="button"
            className="cx-rack__title"
            aria-label={`Machine ${name}`}
            onClick={() => select({ kind: 'machine', id: group.id })}
            onDoubleClick={() => machine && rename.start()}
          >
            <span className="cx-rack__name">{name}</span>
            <span className="cx-rack__host">{ghost ? group.id : machine?.host || group.id}</span>
          </button>
        )}
        {problem && (
          <button
            type="button"
            className="cx-icon-btn cx-rack__warn"
            aria-label={problem.what}
            title={`${problem.what} ${problem.why}`}
            onClick={() => select({ kind: 'machine', id: group.id })}
          >
            <AlertTriangle size={14} />
          </button>
        )}
        {managers.length > 0 && (
          <span
            className="cx-chip cx-chip--icon"
            title={`${managers.join(', ')} manages its bridges without asking each time`}
            aria-label={`managed by ${managers.join(', ')}`}
          >
            <UserCog size={11} />
          </span>
        )}
        {machine?.second_factor && !ghost && (
          <span className="cx-chip cx-chip--icon" title="The login asks for a second factor (one-time code)" aria-label="second factor">
            <KeyRound size={11} />
          </span>
        )}
        {ghost ? (
          <span className="cx-login cx-login--failed">not in the gateway</span>
        ) : (
          <span className={`cx-login cx-login--${login || 'unknown'}`}>{LOGIN_TEXT[login] ?? login}</span>
        )}
        {machine && !ghost && (
          <button type="button" className="cx-icon-btn cx-icon-btn--reveal" aria-label={`Rename ${name}`} title="Rename" onClick={rename.start}>
            <Pencil size={12} />
          </button>
        )}
        <button
          type="button"
          className="cx-icon-btn"
          aria-label={`Settings of ${name}`}
          title="Machine settings"
          onClick={() => select({ kind: 'machine', id: group.id })}
        >
          <Settings size={14} />
        </button>
      </div>
      {rename.error != null && <ErrorText error={rename.error} />}
      <AnimatePresence initial={false}>
        {units.map((unit) => {
          const module = rack.modules.find((m) => m.id === unit.id);
          if (!module) return null;
          return (
            <Module
              key={unit.id}
              unit={unit}
              isDefault={!unit.parent}
              colour={colours[unit.id]}
              y={module.rect.y - rack.rect.y}
              h={module.rect.h}
              dim={dimUnit(unit.id)}
              now={now}
              drop={preset === null ? null : preset === `unit:${unit.id}` ? 'over' : unit.jobs && unit.configured ? 'can' : 'no'}
              onPort={onPort}
            />
          );
        })}
      </AnimatePresence>
      <motion.div
        className={`cx-slot${block ? ` cx-slot--closed cx-slot--${block.kind}` : ''}${drop === 'ok' && over ? ' cx-slot--over' : ''}${
          form?.machine === group.id ? ' cx-slot--form' : ''
        }`}
        initial={false}
        animate={{ y: slotRect.y, height: slotRect.h }}
        transition={SPRING}
        style={{ left: slotRect.x, width: slotRect.w }}
      >
        {form?.machine === group.id && machine ? (
          <EnvForm machine={machine!} gateway={gateway} image={form.image} />
        ) : block ? (
          <BlockPanel key={shake} block={block} gateway={gateway} group={group} shaken={shake > 0} />
        ) : (
          <button type="button" className="cx-slot__add" onClick={() => openForm(group.id, IMAGES[0].value)}>
            <Plus size={14} /> environment <span className="cx-slot__hint">drop an image, or click</span>
          </button>
        )}
      </motion.div>
      <AnimatePresence>
        {drop && (
          <motion.div
            key="drop"
            className="cx-rack__drop"
            aria-hidden
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.15 }}
          >
            <span className="cx-rack__drop-label">
              {block ? (
                <>
                  <Ban size={13} /> {block.short}
                </>
              ) : (
                <>
                  <Plus size={13} /> new environment on {name}
                </>
              )}
            </span>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  );
}

/** Why the rack takes no environment, and the way out: the update, forgetting it, or by hand. */
export function BlockPanel({ block, gateway, group, shaken }: { block: Block; gateway: Gateway; group: UnitGroup<Unit>; shaken: boolean }) {
  const select = useCompute((s) => s.select);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const tasks = namedBy(group);
  const name = group.machine?.name ?? group.id;
  return (
    <div className={`cx-block${shaken ? ' cx-block--shake' : ''}`} role={shaken ? 'alert' : undefined}>
      <div className="cx-block__text">
        {block.kind === 'missing' ? (
          <>
            Not set up in the gateway any more.{' '}
            {tasks ? `${tasks} task${tasks === 1 ? '' : 's'} still name${tasks === 1 ? 's' : ''} it.` : 'No task names it.'}
          </>
        ) : (
          block.text
        )}
      </div>
      {block.kind === 'update' && <UpdateAction gateway={gateway} compact />}
      {block.kind === 'missing' && (
        <div className="cx-block__actions">
          <Button
            size="sm"
            variant="danger"
            disabled={busy}
            onClick={() => {
              setBusy(true);
              setError(null);
              forget(group.id, name, tasks)
                .then((done) => done && select(null))
                .catch(setError)
                .finally(() => setBusy(false));
            }}
          >
            <Trash2 size={12} /> Forget it
          </Button>
          {busy && <Spinner />}
        </div>
      )}
      <ErrorText error={error} />
    </div>
  );
}

function Module({
  unit,
  isDefault,
  colour,
  y,
  h,
  dim,
  now,
  drop = null,
  onPort,
}: {
  unit: Unit;
  isDefault: boolean;
  colour: number | undefined;
  y: number;
  h: number;
  dim: boolean;
  now: number;
  /** A job preset is dragged: it can drop here, is over it, or this unit does not take one. */
  drop?: 'can' | 'over' | 'no' | null;
  onPort: (unit: string, e: ReactPointerEvent) => void;
}) {
  const select = useCompute((s) => s.select);
  const selection = useCompute((s) => s.selection);
  const setHover = useCompute((s) => s.setHover);
  const rename = useRename(unit.id);
  const state = stateOf(unit, now);
  const selected = selection?.kind === 'unit' && selection.id === unit.id;
  const open = () => select({ kind: 'unit', id: unit.id });
  const laned = unit.jobs && unit.configured;
  return (
    <motion.div
      className={`cx-module${laned ? ' cx-module--laned' : ''}${selected ? ' cx-module--selected' : ''}${unit.configured ? '' : ' cx-module--ghost'}${dim ? ' cx-dim' : ''}${drop ? ` cx-module--drop-${drop}` : ''}`}
      style={{ ['--cx-unit' as string]: unitColour(colour), height: h }}
      data-unit={unit.id}
      data-drop={`unit:${unit.id}`}
      initial={{ opacity: 0, x: -12, y }}
      animate={{ opacity: 1, x: 0, y }}
      exit={{ opacity: 0, x: -12 }}
      transition={SPRING}
      onPointerEnter={() => setHover({ kind: 'unit', id: unit.id })}
      onPointerLeave={() => setHover(null)}
    >
      {/* Not a <button>: the rename button sits inside it. */}
      <div
        className="cx-module__body"
        role="button"
        tabIndex={0}
        aria-label={`Environment ${unit.name}`}
        onClick={open}
        onKeyDown={(e) => {
          if (e.target !== e.currentTarget) return;
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            open();
          } else if (e.key === 'F2' && !isDefault) rename.start();
        }}
      >
        <span className={`cx-led cx-led--${state.led}`} aria-hidden />
        <span className="cx-module__text">
          <span className="cx-module__name">
            {rename.editing ? (
              <NameEdit name={unit.name} label={`New name of ${unit.name}`} onDone={rename.done} />
            ) : (
              <span className="cx-module__label" title={isDefault ? undefined : 'Double-click to rename'} onDoubleClick={() => !isDefault && rename.start()}>
                {isDefault ? 'default' : unit.name}
              </span>
            )}
            {isDefault && <span className="cx-module__tag">machine</span>}
            {!isDefault && !rename.editing && (
              <button
                type="button"
                className="cx-icon-btn cx-icon-btn--reveal cx-icon-btn--small"
                aria-label={`Rename ${unit.name}`}
                title="Rename (the display name; the id stays)"
                onClick={(e) => {
                  e.stopPropagation();
                  rename.start();
                }}
              >
                <Pencil size={11} />
              </button>
            )}
          </span>
          <span className={`cx-module__state cx-module__state--${state.led}`}>{state.text}</span>
          <span className="cx-module__image" title={unit.image}>
            {unit.image || (unit.configured ? 'image of the machine' : 'the gateway has no such target')}
          </span>
        </span>
        <span className="cx-module__marks">
          {unit.gpus.map((g) => (
            <span key={g} className={`cx-gpu cx-gpu--${g}`}>
              {GPU_LABEL[g] ?? g}
            </span>
          ))}
          {unit.idle_stop > 0 && (
            <span className="cx-idle" title={idleText(unit.idle_stop)}>
              <Clock size={10} /> {idleShort(unit.idle_stop)}
            </span>
          )}
        </span>
      </div>
      {laned && <JobLane unit={unit} />}
      {rename.error != null && <ErrorText error={rename.error} />}
      <span
        className="cx-port"
        role="button"
        tabIndex={-1}
        aria-label={`Port of ${unit.name}: drag to a scope to offer it there`}
        title="Drag to a scope to offer it there"
        onPointerDown={(e) => onPort(unit.id, e)}
      />
    </motion.div>
  );
}

const IDLE = [
  { value: '0', label: 'never' },
  { value: '3600', label: 'after 1 hour unused' },
  { value: '28800', label: 'after 8 hours unused' },
  { value: '86400', label: 'after 1 day unused' },
];

const GPUS = ['nvidia', 'amd', 'intel'] as const;

/** The "+ environment" slot as a form: name, image, GPUs, limits, idle stop and where to offer
 * it; the slot grows with it. */
export function EnvForm({ machine, gateway, image: initial }: { machine: Unit; gateway: Gateway; image: string }) {
  const machineName = machine.name;
  const setFormH = useCompute((s) => s.setFormH);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = box.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    // Its own height and the slot's border.
    const observer = new ResizeObserver(() => setFormH(el.offsetHeight + 3));
    observer.observe(el);
    return () => observer.disconnect();
  }, [setFormH]);
  useEffect(() => {
    // Once the rack made room: a form below the fold comes into view.
    const timer = setTimeout(() => box.current?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' }), 450);
    return () => clearTimeout(timer);
  }, []);
  const [limits, setLimits] = useState(() => startLimits(machine));
  const [more, setMore] = useState(EMPTY_OPTIONS);
  const closeForm = useCompute((s) => s.closeForm);
  const select = useCompute((s) => s.select);
  const preset = IMAGES.find((i) => i.value === initial);
  const [name, setName] = useState(preset && preset.value ? preset.short.toLowerCase() : '');
  const [image, setImage] = useState(initial);
  const [gpus, setGpus] = useState<string[]>(preset?.gpu ? [preset.gpu] : []);
  const [idle, setIdle] = useState('0');
  const [like, setLike] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function create() {
    setBusy(true);
    setError(null);
    try {
      const limited = gateway.limits && !noLimitsReason(machine);
      const set = Object.entries({ ...more, ...(limited ? limits : {}) }).filter(([, v]) => v !== null);
      const unit = await addEnvironment(machine.id, {
        name: name.trim(),
        image: image.trim() || null,
        gpus: gpus as ('nvidia' | 'amd' | 'intel')[],
        idle_stop: Number(idle),
        offer: like ? 'like_machine' : null,
        ...Object.fromEntries(set),
      });
      closeForm();
      select({ kind: 'unit', id: unit.id });
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  const ready = !!name.trim() && !badHome(more.host_home);
  return (
    <motion.div
      ref={box}
      className="cx-envform"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') closeForm();
        if (e.key === 'Enter' && e.target instanceof HTMLInputElement && e.target.type !== 'checkbox' && ready) void create();
      }}
    >
      <div className="cx-envform__title">New environment on {machineName}</div>
      <TextInput
        aria-label="Environment name"
        placeholder="name, e.g. rocm"
        value={name}
        maxLength={60}
        disabled={busy}
        autoFocus
        onChange={(e) => setName(e.target.value)}
      />
      <TextInput
        aria-label="Image"
        placeholder="image of the machine"
        value={image}
        disabled={busy}
        onChange={(e) => setImage(e.target.value.trim())}
      />
      <div className="cx-envform__gpus" role="group" aria-label="GPU access">
        {GPUS.map((g) => (
          <Checkbox
            key={g}
            label={g}
            checked={gpus.includes(g)}
            disabled={busy}
            onChange={(on) => setGpus(on ? [...gpus, g] : gpus.filter((x) => x !== g))}
          />
        ))}
      </div>
      <GpuNote gpus={gpus} image={image} />
      <LimitsField unit={machine} gateway={gateway} value={limits} inherited={limitsOf(machine)} disabled={busy} onChange={setLimits} />
      <Select
        aria-label="Idle stop"
        options={IDLE.map((o) => ({ ...o, label: `Stop ${o.label}` }))}
        value={idle}
        disabled={busy}
        onChange={(e) => setIdle(e.target.value)}
      />
      <Checkbox label={`Offer it where ${machineName} is offered`} checked={like} disabled={busy} onChange={setLike} />
      <Advanced summary={advancedSummary(machine)}>
        <MoreOptions machine={machine} gateway={gateway} value={more} disabled={busy} onChange={setMore} />
      </Advanced>
      <div className="cx-envform__actions">
        <Button size="sm" variant="primary" disabled={busy || !ready} onClick={() => void create()}>
          Create
        </Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={closeForm}>
          Cancel
        </Button>
        {busy && <Spinner />}
      </div>
      <ErrorText error={error} />
    </motion.div>
  );
}
