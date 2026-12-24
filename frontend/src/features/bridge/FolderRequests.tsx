/** The answers to an agent's request for a folder of a cluster, on its attention item and in the
 * Compute view. */
import { useEffect, useState } from 'react';
import { Button, ErrorText, Row } from '../../ui';
import { approveFolder, denyFolder, useFolderRequests, wireFolderRequests, type FolderRequest } from './folders';

/** Give what was asked for, only reading, or nothing. */
export function DecideFolder({ request: r }: { request: FolderRequest }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
      void useFolderRequests.getState().load().catch(() => undefined);
    }
  };
  return (
    <>
      <Row>
        {r.access === 'rw' && (
          <Button size="sm" variant="primary" disabled={busy} onClick={() => void run(() => approveFolder(r, 'rw'))}>
            Approve: read and write
          </Button>
        )}
        <Button
          size="sm"
          variant={r.access === 'ro' ? 'primary' : 'default'}
          disabled={busy}
          onClick={() => void run(() => approveFolder(r, 'ro'))}
        >
          {r.access === 'ro' ? 'Approve: read only' : 'Read only'}
        </Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => void run(() => denyFolder(r.id))}>
          Deny
        </Button>
      </Row>
      <ErrorText error={error} />
    </>
  );
}

function useRequestsLoaded() {
  const loaded = useFolderRequests((s) => s.loaded);
  useEffect(() => {
    wireFolderRequests();
    if (!loaded) void useFolderRequests.getState().load().catch(() => undefined);
  }, [loaded]);
}

/** On an attention item of kind `folder`. */
export function FolderRequestActions({ itemId }: { itemId: string }) {
  useRequestsLoaded();
  const request = useFolderRequests((s) => s.requests.find((r) => r.attention === itemId));
  if (!request) return null;
  return (
    <div className="ad-bridge-request">
      <div className="ad-muted">
        {request.agent_name} gets this folder with your cluster account&apos;s rights, until you take it back or its bridge closes.
      </div>
      <DecideFolder request={request} />
    </div>
  );
}

/** How many folder requests wait in the shown project (the Compute view's banner). */
export function useFolderCount(): number {
  useRequestsLoaded();
  return useFolderRequests((s) => s.requests.length);
}
