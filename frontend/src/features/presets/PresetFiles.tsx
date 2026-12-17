/** The preset dialog's files: host files and folders each new agent gets (PLAN.md 11.19). */
import { useState } from 'react';
import type { Schemas } from '../../api/types';
import { Badge, Button, Row, Stack } from '../../ui';
import { PathPicker } from '../files/PathPicker';
import { SetupOptions } from '../files/SetupOptions';

type Entry = Schemas['PresetFileEntry'];

export function PresetFiles({ value, onChange }: { value: Entry[]; onChange: (next: Entry[]) => void }) {
  const [picking, setPicking] = useState(false);
  const set = (i: number, patch: Partial<Entry>) => onChange(value.map((e, j) => (j === i ? { ...e, ...patch } : e)));
  return (
    <Stack gap={2}>
      <span className="pr-muted">
        Host files and folders copied into each new agent of this preset. Each agent gets its own copy and may change it. To
        give agents read-only access instead, use read-only bundles.
      </span>
      {value.map((entry, i) => (
        <div key={`${entry.path}-${i}`} className="pr-file" aria-label={`File ${entry.path}`}>
          <Row>
            <strong>{entry.path}</strong>
            {entry.mode === 'clone' && <Badge tone="accent">git clone</Badge>}
            <span className="ad-spacer" />
            <Button size="sm" variant="ghost" onClick={() => onChange(value.filter((_, j) => j !== i))}>
              Remove
            </Button>
          </Row>
          <SetupOptions
            value={{ destination: entry.destination ?? '', run: entry.run ?? '', fresh: entry.fresh ?? true, setup: true }}
            onChange={(next) => set(i, { destination: next.destination, run: next.run, fresh: next.fresh })}
            setup={false}
          />
        </div>
      ))}
      {picking ? (
        <PathPicker
          onPick={(source) => {
            onChange([...value, { path: source.path, mode: source.kind === 'repo' ? 'clone' : 'copy', destination: null, fresh: true, run: '' }]);
            setPicking(false);
          }}
          onCancel={() => setPicking(false)}
        />
      ) : (
        <Row>
          <Button size="sm" onClick={() => setPicking(true)}>
            Add a host file or folder…
          </Button>
        </Row>
      )}
    </Stack>
  );
}
