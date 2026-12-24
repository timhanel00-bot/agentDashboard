/** The name tag of a job kind: its colour, and a mark where the shared job runs as it. */
import { Boxes, Layers } from 'lucide-react';
import { kindColour, sizeWords, timeRange, type JobKind, type JobKinds } from './kinds';

export function KindChip({ kind, kinds, selected, onClick }: { kind: JobKind; kinds: JobKinds; selected?: boolean; onClick?: () => void }) {
  const marks = [kinds.shared === kind.name ? 'the shared job runs as this kind' : '', kinds.default === kind.name ? 'the default' : ''].filter(
    Boolean,
  );
  return (
    <button
      type="button"
      className={`cx-kind${selected ? ' cx-kind--selected' : ''}`}
      style={{ ['--cx-kind' as string]: kindColour(kind.name) }}
      aria-label={`Job kind ${kind.name}`}
      title={`${kind.name}: ${sizeWords(kind)}, ${timeRange(kind)}, partition ${kind.partition}${marks.length ? ` (${marks.join(', ')})` : ''}`}
      onClick={onClick}
    >
      <Layers size={10} />
      <span className="cx-kind__name">{kind.name}</span>
      {kinds.shared === kind.name && <Boxes size={9} className="cx-kind__mark" />}
    </button>
  );
}
