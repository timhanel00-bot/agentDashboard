/**
 * Capability checkboxes, the same for every task: settings, create dialog, presets. What the role
 * brings or never uses is shown in the boxes themselves, locked, so the ticks are what the agent
 * can do. Related ones share a drop-down; options stand indented below what they widen.
 */
import { useState, type ReactNode } from 'react';
import { Checkbox } from '../../ui';
import {
  CAPABILITIES,
  CAPABILITY_GROUPS,
  CHANGE_CAPABILITIES,
  COORDINATOR_CAPABILITIES,
  MANAGER_CAPABILITIES,
  dependentsOf,
  optionsOf,
  type Capability,
  type Role,
} from './settings';

/**
 * Tick or untick one capability: an option (or a capability that requires another) brings its
 * base along, a base takes its options and dependents with it.
 */
export function toggleCapability(value: string[], id: string, on: boolean): string[] {
  const known = CAPABILITIES.find((c) => c.id === id);
  const base = known?.optionOf ?? known?.requires;
  if (on) return [...new Set([...value, ...(base ? [base] : []), id])];
  const gone = [id, ...dependentsOf(id).map((c) => c.id)];
  return value.filter((c) => !gone.includes(c));
}

/** A drop-down that opens once something in it is ticked; after that only the user moves it. */
function Group({ label, on, total, ticked, children }: { label: string; on: number; total: number; ticked: boolean; children: ReactNode }) {
  const [open, setOpen] = useState(ticked);
  const [was, setWas] = useState(ticked);
  if (was !== ticked) {
    setWas(ticked);
    if (ticked) setOpen(true);
  }
  return (
    <details className="ad-capgroup" open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>
        {label}
        <span className="ad-muted">
          {' '}
          {on} of {total} on
        </span>
      </summary>
      <div className="ad-settings__caps">{children}</div>
    </details>
  );
}

export function CapabilityPicker({
  value,
  topLevel = false,
  role,
  onChange,
}: {
  topLevel?: boolean;
  value: string[];
  role: Role;
  onChange: (capabilities: string[]) => void;
}) {
  const granted: string[] = { manager: MANAGER_CAPABILITIES, coordinator: COORDINATOR_CAPABILITIES, plain: [] }[role];
  const isGranted = (id: string) => granted.includes(id);
  const isUnused = (id: string) => (role === 'coordinator' && CHANGE_CAPABILITIES.includes(id)) ||
    (topLevel && role === 'manager' && id === 'repos.publish');
  const isOn = (id: string) => isGranted(id) || (!isUnused(id) && value.includes(id));
  const box = ({ id, label, optionOf, requires, without, onlyWith }: Capability) => (
    <div key={id} className={(optionOf || requires) && 'ad-settings__option'}>
      <Checkbox
        label={
          <span className="ad-settings__cap">
            <code>{id}</code>
            <span className="ad-muted">
              {label}
              {isGranted(id) && ` · from the ${role} role`}
              {isUnused(id) && (role === 'manager' ? ' · disabled for top-level managers' : ' · never used by a coordinator')}
              {onlyWith && isOn(id) && !isOn(onlyWith) && ` · no effect now: ${onlyWith} is off`}
            </span>
          </span>
        }
        checked={isOn(id)}
        disabled={isGranted(id) || isUnused(id)}
        onChange={(on) => onChange(toggleCapability(value, id, on))}
      />
      {without && (
        <div className="ad-settings__option ad-settings__note ad-muted">
          {isOn(id) && !optionsOf(id).some((o) => isOn(o.id)) ? <strong>{without}</strong> : without}
        </div>
      )}
    </div>
  );
  const grouped = CAPABILITY_GROUPS.flatMap((g) => g.capabilities);
  const unknown = value.filter((c) => !CAPABILITIES.some((k) => k.id === c));
  return (
    <div className="ad-settings__caps">
      {CAPABILITY_GROUPS.map(({ label, capabilities }) => (
        <Group
          key={label}
          label={label}
          on={capabilities.filter((c) => isOn(c.id)).length}
          total={capabilities.length}
          ticked={capabilities.some((c) => isOn(c.id))}
        >
          {capabilities.map(box)}
        </Group>
      ))}
      {CAPABILITIES.filter((c) => !grouped.includes(c)).map(box)}
      {unknown.map((id) => box({ id, label: '' }))}
    </div>
  );
}
