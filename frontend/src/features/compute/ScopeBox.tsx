/**
 * Who may use a unit: the dashboard, projects and groups as nested boxes, tasks as pills. A box
 * that is offered a unit carries a rail of the unit's colour on its left edge, also every box
 * inside it that inherits it; where it is left out, the rail ends in a cap.
 */
import { Bot, ChevronRight, FolderKanban, LayoutDashboard, UserCog, Users } from 'lucide-react';
import { motion } from 'motion/react';
import { useState } from 'react';
import { setOffer } from '../bridge/store';
import { initials, unitColour } from '../bridge/units';
import type { Model, TaskDot } from './derive';
import { SPRING } from './Hub';
import { SIZES, type BoxLayout, type RailTab, type TaskLayout } from './layout';
import { useCompute } from './store';

const ICONS = {
  dashboard: LayoutDashboard,
  project: FolderKanban,
  group: Users,
};

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

export function ScopeBox({
  box,
  m,
  railW,
  dim,
  dimUnit,
  drop,
  onError,
}: {
  box: BoxLayout;
  m: Model;
  /** Width of the rail area on the left edge (the same in every box). */
  railW: number;
  dim: boolean;
  /** Rails of units outside the hovered focus fade. */
  dimUnit: (unit: string) => boolean;
  /** While a cable is dragged: 'can' (dropping offers it here), 'over', 'already', or null. */
  drop: 'can' | 'over' | 'already' | null;
  onError: (error: unknown) => void;
}) {
  const toggle = useCompute((s) => s.toggle);
  const select = useCompute((s) => s.select);
  const selection = useCompute((s) => s.selection);
  const line = m.scopes[box.id];
  const Icon = ICONS[box.kind];
  const selected = selection?.kind === 'scope' && selection.id === box.id;
  const summary = [box.groups ? plural(box.groups, 'group') : '', plural(box.tasks, 'task')].filter(Boolean).join(' · ');
  return (
    <motion.div
      className={`cx-box cx-box--${box.kind}${box.collapsed ? ' cx-box--collapsed' : ''}${dim ? ' cx-dim' : ''}${
        drop ? ` cx-box--drop-${drop}` : ''
      }${selected ? ' cx-box--selected' : ''}`}
      data-drop={`scope:${box.id}`}
      data-scope={box.id}
      initial={{
        opacity: 0,
        x: box.rect.x,
        y: box.rect.y,
        width: box.rect.w,
        height: box.rect.h,
      }}
      animate={{
        opacity: 1,
        x: box.rect.x,
        y: box.rect.y,
        width: box.rect.w,
        height: box.rect.h,
      }}
      exit={{ opacity: 0 }}
      transition={SPRING}
    >
      <div className="cx-box__head" style={{ paddingLeft: Math.max(railW, SIZES.railPad) }}>
        {box.kind !== 'dashboard' ? (
          <button
            type="button"
            className={`cx-box__chevron${box.collapsed ? '' : ' cx-box__chevron--open'}`}
            aria-label={`${box.collapsed ? 'Expand' : 'Collapse'} ${line.scope.name}`}
            aria-expanded={!box.collapsed}
            onClick={() => toggle(box.id, !box.collapsed)}
          >
            <ChevronRight size={14} />
          </button>
        ) : null}
        <Icon size={14} className="cx-box__icon" />
        <button type="button" className="cx-box__name" onClick={() => select({ kind: 'scope', id: box.id })}>
          {line.scope.name}
        </button>
        <span className="cx-box__kind">{box.kind === 'dashboard' ? 'all projects' : box.kind}</span>
        {box.collapsed && <span className="cx-box__summary">{summary}</span>}
      </div>
      {box.rails.map((rail) => (
        <Rail key={rail.unit} rail={rail} box={box} m={m} dim={!dim && dimUnit(rail.unit)} onError={onError} />
      ))}
    </motion.div>
  );
}

/** One rail tab; a click asks whether to leave the unit out here, or to offer it again. */
function Rail({
  rail,
  box,
  m,
  dim,
  onError,
}: {
  rail: RailTab;
  box: BoxLayout;
  m: Model;
  dim: boolean;
  onError: (error: unknown) => void;
}) {
  const [open, setOpen] = useState(false);
  const setHover = useCompute((s) => s.setHover);
  const unit = m.units[rail.unit];
  const name = unit?.name ?? rail.unit;
  const scopeName = m.scopes[box.id]?.scope.name ?? box.id;
  const from = rail.origin ? (m.scopes[rail.origin]?.scope.name ?? rail.origin) : '';
  const title =
    rail.kind === 'own'
      ? `${name} (${initials(name)}): offered here`
      : rail.kind === 'inherited'
        ? `${name} (${initials(name)}): from ${from}`
        : `${name} (${initials(name)}): left out here`;
  const action =
    rail.kind === 'excluded'
      ? { label: 'Offer again', offered: true }
      : rail.kind === 'inherited'
        ? { label: 'Leave out here', offered: false }
        : { label: 'Remove this offer', offered: false };

  async function act() {
    setOpen(false);
    try {
      await setOffer(rail.unit, name, box.id, action.offered);
    } catch (e) {
      onError(e);
    }
  }

  return (
    <>
      <button
        type="button"
        className={`cx-rail cx-rail--${rail.kind}${dim ? ' cx-dim' : ''}`}
        style={{
          left: rail.x - box.rect.x,
          top: rail.y - box.rect.y,
          ['--cx-unit' as string]: unitColour(m.colours[rail.unit]),
          ['--cx-stub' as string]: `${rail.x - box.rect.x}px`,
        }}
        title={title}
        aria-label={title}
        onClick={() => setOpen(!open)}
        onPointerEnter={() => setHover({ kind: 'unit', id: rail.unit })}
        onPointerLeave={() => setHover(null)}
      />
      {open && (
        <motion.div
          className="cx-popover"
          style={{
            left: rail.x - box.rect.x + 12,
            top: rail.y - box.rect.y - 4,
          }}
          initial={{ opacity: 0, y: -4, scale: 0.96 }}
          animate={{ opacity: 1, y: 0, scale: 1 }}
          role="dialog"
          aria-label={`${name} in ${scopeName}`}
        >
          <div className="cx-popover__text">{title}</div>
          <div className="cx-popover__actions">
            <button type="button" className="cx-popover__button" onClick={() => void act()}>
              {action.label}
            </button>
            <button type="button" className="cx-popover__button cx-popover__button--ghost" onClick={() => setOpen(false)}>
              Cancel
            </button>
          </div>
        </motion.div>
      )}
    </>
  );
}

export function TaskPill({
  task,
  m,
  dots,
  dim,
  drop,
}: {
  task: TaskLayout;
  m: Model;
  dots: TaskDot[];
  dim: boolean;
  drop: 'can' | 'over' | 'already' | null;
}) {
  const select = useCompute((s) => s.select);
  const selection = useCompute((s) => s.selection);
  const setHover = useCompute((s) => s.setHover);
  const line = m.scopes[task.scope];
  const selected = selection?.kind === 'task' && selection.id === task.id;
  const manages = m.topology.mandates.filter((x) => x.agent === task.id && x.state === 'active').map((x) => x.machine_name);
  const Icon = manages.length ? UserCog : Bot;
  return (
    <motion.button
      type="button"
      className={`cx-task${selected ? ' cx-task--selected' : ''}${dim ? ' cx-dim' : ''}${drop ? ` cx-task--drop-${drop}` : ''}`}
      data-drop={`scope:${task.scope}`}
      data-task={task.id}
      aria-label={`Task ${line.scope.name}`}
      initial={{
        opacity: 0,
        x: task.rect.x,
        y: task.rect.y,
        width: task.rect.w,
      }}
      animate={{
        opacity: 1,
        x: task.rect.x,
        y: task.rect.y,
        width: task.rect.w,
      }}
      exit={{ opacity: 0 }}
      transition={SPRING}
      onClick={() => select({ kind: 'task', id: task.id })}
      onPointerEnter={() => setHover({ kind: 'task', id: task.id })}
      onPointerLeave={() => setHover(null)}
    >
      <Icon size={13} className={`cx-task__icon${manages.length ? ' cx-task__icon--manages' : ''}`}>
        {manages.length > 0 && <title>{`Manages the bridges of ${manages.join(', ')}`}</title>}
      </Icon>
      <span
        className="cx-task__state"
        style={{
          background: `var(--state-${line.state || 'created'}, var(--color-text-faint))`,
        }}
        title={line.state}
      />
      <span className="cx-task__name">{line.scope.name}</span>
      <span className="cx-task__dots">
        {dots.map((dot) => {
          const unit = m.units[dot.unit];
          const name = unit?.name ?? dot.unit;
          const what = dot.excluded ? 'left out' : dot.mandate ? `access to look after the machine${dot.open ? '' : ', closed now'}` : dot.open ? 'open' : 'offered';
          return (
            <span
              key={dot.unit}
              className={`cx-dot${dot.open ? ' cx-dot--open' : ''}${dot.excluded ? ' cx-dot--excluded' : ''}${dot.mandate ? ' cx-dot--mandate' : ''}`}
              style={{
                ['--cx-unit' as string]: unitColour(m.colours[dot.unit]),
              }}
              title={`${name} (${initials(name)}): ${what}`}
            />
          );
        })}
      </span>
    </motion.button>
  );
}
