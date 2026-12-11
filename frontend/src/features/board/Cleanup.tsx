/**
 * The buttons of a `cleanup` attention item (PLAN.md 11.17): a finished task's team can go.
 * Remove team closes the item and deletes its group, agents and channels; Keep only answers.
 */
import { useState } from 'react';
import { Button, ErrorText, Row } from '../../ui';
import { useAttention } from '../attention/store';
import { cleanupTask, useBoard } from './store';

export function CleanupActions({ itemId }: { itemId: string }) {
  const task = useBoard((s) => Object.values(s.tasks).find((t) => t.cleanup?.attention === itemId));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <Row className="tb-cleanup">
        <Button
          size="sm"
          variant="danger"
          disabled={busy || !task}
          title={task ? undefined : 'The task is not loaded'}
          onClick={() => task && void run(() => cleanupTask(task.id))}
        >
          Remove team
        </Button>
        <Button size="sm" disabled={busy} onClick={() => void run(() => useAttention.getState().resolve(itemId))}>
          Keep
        </Button>
      </Row>
      <ErrorText error={error} />
    </>
  );
}
