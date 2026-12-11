/** Units listed by machine: each machine, its environments indented below it, a colour dot each. */
import type { CSSProperties, ReactNode } from 'react';
import { useUnitColour } from './store';
import { groupByMachine, unitColour } from './units';

/** The unit's colour, the same as on the Compute map. */
export function UnitDot({ id }: { id: string }) {
  const slot = useUnitColour(id);
  return <span className="ad-unit-dot" aria-hidden style={{ '--ad-unit': unitColour(slot) } as CSSProperties} />;
}

interface Unit {
  id: string;
  name: string;
  parent?: string | null;
}

/** `render(unit, environment)` draws one line; a machine missing from `units` shows as a label. */
export function Grouped<T extends Unit>({ units, render }: { units: T[]; render: (unit: T, environment: boolean) => ReactNode }) {
  return (
    <>
      {groupByMachine(units).map((group) => (
        <div key={group.id} className="ad-bridge__group">
          {group.machine ? render(group.machine, false) : <div className="ad-bridge__machine-label">{group.id}</div>}
          {group.environments.map((unit) => (
            <div key={unit.id} className="ad-bridge__env">
              {render(unit, true)}
            </div>
          ))}
        </div>
      ))}
    </>
  );
}
