/**
 * Repositories agents ask to create, archive or delete on a forge, with this machine's token.
 * The card on the attention item names the action, the account and the repository.
 */
import { type ReactNode, useEffect, useState } from 'react';
import { Button, ErrorText, Row } from '../../ui';
import { andReload, reposApi, useRepos, wireReposEvents } from './api';
import type { ForgeRepoRequest } from './types';

export function forgeTitle(r: ForgeRepoRequest): string {
  switch (r.action) {
    case 'create':
      return `Create ${r.private ? 'private' : 'public'} ${r.path}`;
    case 'archive':
      return `Archive ${r.path}`;
    case 'unarchive':
      return `Unarchive ${r.path}`;
    case 'delete':
      return `Delete ${r.path}`;
  }
}

/** On an attention item of kind `forge`: the request, with the buttons. */
export function ForgeRequestActions({ itemId, summary }: { itemId: string; summary: ReactNode }) {
  const request = useRepos((s) => s.forge.find((r) => r.status === 'pending' && r.attention === itemId));
  const loaded = useRepos((s) => s.loaded);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    wireReposEvents();
    if (!loaded) void useRepos.getState().load();
  }, [loaded]);
  if (!request) return <>{summary}</>;
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await andReload(fn);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="rp-attention">
      {summary}
      <div className="sh-muted">
        {request.forge === 'github' ? 'GitHub' : 'GitLab'} {request.host}, as {request.account}
        {request.action === 'delete' && ': this cannot be undone'}
      </div>
      <Row>
        <Button
          size="sm"
          variant={request.action === 'delete' ? 'danger' : 'primary'}
          disabled={busy}
          onClick={() => void run(() => reposApi.approveForge(request.id))}
        >
          {forgeTitle(request)}
        </Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => void run(() => reposApi.rejectForge(request.id))}>
          Reject
        </Button>
      </Row>
      <ErrorText error={error} />
    </div>
  );
}
