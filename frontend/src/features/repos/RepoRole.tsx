/**
 * Whose repository a repo is. Agents push only to the user's own repositories and forks, and only
 * the user says which these are: in the Repos view, or on the attention item (kind `role`) an
 * agent's push to a repo without an answer raises.
 */
import { useState } from 'react';
import { Button, ErrorText, Row, Select } from '../../ui';
import { andReload, reposApi } from './api';
import type { Repo } from './types';

type Role = Repo['role'];

const OPTIONS: { value: Role; label: string }[] = [
  { value: 'unclassified', label: 'Not said yet (agents cannot push)' },
  { value: 'owned', label: 'Mine (agents may ask to push)' },
  { value: 'fork', label: 'My fork (agents may ask to push)' },
  { value: 'upstream', label: 'Someone else\u2019s (agents never push)' },
];

export function RoleSelect({ repo, busy, save }: { repo: Repo; busy: boolean; save: (role: Role) => void }) {
  return (
    <>
      <span className="sh-muted">Whose repository:</span>
      <Select
        aria-label={`Repository role of ${repo.name}`}
        options={OPTIONS}
        value={repo.role}
        disabled={busy}
        onChange={(e) => save(e.target.value as Role)}
      />
    </>
  );
}

const REPO = /\s*\[repo ([a-z0-9]+)\]$/;
export const withoutRepo = (summary: string): string => summary.replace(REPO, '');

/** The answer on the attention item; the agent that waits gets a message and goes on. */
export function RoleActions({ summary }: { summary: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const id = REPO.exec(summary)?.[1];
  if (!id) return null;
  const answer = async (role: Role) => {
    setBusy(true);
    setError(null);
    try {
      await andReload(() => reposApi.update(id, { role }));
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div>
      <Row>
        <Button size="sm" variant="primary" disabled={busy} onClick={() => void answer('owned')}>
          It is mine
        </Button>
        <Button size="sm" disabled={busy} onClick={() => void answer('fork')}>
          It is my fork
        </Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => void answer('upstream')}>
          Someone else&apos;s: never push
        </Button>
      </Row>
      <span className="ad-muted">Each push still waits for your approval.</span>
      <ErrorText error={error} />
    </div>
  );
}
