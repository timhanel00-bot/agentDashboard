/**
 * terok's credential vault (PLAN.md 9.7). "Unlock vault" asks the backend to open a terminal on
 * the desktop running `terok vault unlock`; the passphrase is typed into terok there and never
 * reaches the dashboard. The backend watches `terok vault status` and sends `terok.vault`; when
 * the vault opens, agents whose start failed on it are cleared and offered a new start here.
 */
import { LockKeyhole } from 'lucide-react';
import { useEffect, useState } from 'react';
import { create } from 'zustand';
import { api, unwrap } from '../api/client';
import type { AgentNode, Schemas } from '../api/types';
import { Button, ErrorText, Row } from '../ui';
import { isSetupError, SetUpTerokButton } from './repair';
import { startAgent } from './startAgent';
import { onEvent, useDashboard } from './store';

export type VaultStatus = Schemas['VaultStatus'];

/** The start error text of a locked vault (runtime/terok/runtime.py VAULT_LOCKED names it). */
export function isVaultError(error: string | null | undefined): boolean {
  return !!error && error.includes('terok vault unlock');
}

interface VaultStore {
  status: VaultStatus | null;
  /** Agents whose vault failure was cleared by an unlock: offered a new start. */
  cleared: Record<string, true>;
  load: () => Promise<void>;
  unlock: () => Promise<void>;
  dismiss: (agentId: string) => void;
  apply: (status: VaultStatus) => void;
}

export const useVault = create<VaultStore>()((set, get) => ({
  status: null,
  cleared: {},
  apply: (status) => {
    const cleared = { ...get().cleared };
    for (const id of status.cleared) cleared[id] = true;
    set({ status, cleared });
  },
  load: async () => get().apply(await unwrap(api.GET('/api/runtimes/terok/vault'))),
  unlock: async () => get().apply(await unwrap(api.POST('/api/runtimes/terok/vault/unlock'))),
  dismiss: (agentId) => {
    const cleared = { ...get().cleared };
    delete cleared[agentId];
    set({ cleared });
  },
}));

onEvent('terok.vault', (event) => useVault.getState().apply(event.data as VaultStatus));

/** The Unlock vault button; a refusal (no terminal) shows the command to run instead. */
export function UnlockVaultButton() {
  const waiting = useVault((s) => s.status?.waiting ?? false);
  const unlock = useVault((s) => s.unlock);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  return (
    <>
      <Button
        size="sm"
        disabled={busy || waiting}
        title="Opens a terminal running `terok vault unlock`; type the passphrase there"
        onClick={async (e) => {
          e.stopPropagation();
          setBusy(true);
          setError(null);
          try {
            await unlock();
          } catch (err) {
            setError(err);
          } finally {
            setBusy(false);
          }
        }}
      >
        <LockKeyhole size={12} /> {waiting ? 'Waiting for the terminal…' : 'Unlock vault'}
      </Button>
      <ErrorText error={error} />
    </>
  );
}

/** Under a failed start: Unlock vault while locked, Start again once an unlock cleared it. */
export function VaultRecovery({ agent }: { agent: AgentNode }) {
  const cleared = useVault((s) => !!s.cleared[agent.id]);
  const dismiss = useVault((s) => s.dismiss);
  const [error, setError] = useState<unknown>(null);
  if (agent.state === 'error' && isVaultError(agent.error)) return <UnlockVaultButton />;
  if (agent.state === 'error' && isSetupError(agent.error)) return <SetUpTerokButton />;
  if (!cleared || (agent.state !== 'stopped' && agent.state !== 'created')) return null;
  return (
    <div className="ad-vault-recovery" role="status">
      <Row>
        <span>Vault unlocked.</span>
        <Button
          size="sm"
          variant="primary"
          onClick={async (e) => {
            e.stopPropagation();
            setError(null);
            try {
              if (await startAgent(agent.id)) dismiss(agent.id);
            } catch (err) {
              setError(err);
            }
          }}
        >
          Start again
        </Button>
        <Button size="sm" variant="ghost" onClick={(e) => (e.stopPropagation(), dismiss(agent.id))}>
          Not now
        </Button>
      </Row>
      <ErrorText error={error} />
    </div>
  );
}

/** Header indicator: shown only when the project runs on terok and its vault is locked. */
export function VaultIndicator() {
  const connection = useDashboard((s) => s.connection);
  const onTerok = useDashboard((s) => s.projects.find((p) => p.id === s.projectId)?.effective_runtime === 'terok');
  const status = useVault((s) => s.status);
  const load = useVault((s) => s.load);
  useEffect(() => {
    if (onTerok && connection === 'open') load().catch(() => undefined);
  }, [onTerok, connection, load]);
  if (!onTerok || status?.state !== 'locked') return null;
  return (
    <span className="ad-vault-indicator" title={`terok vault locked: ${status.detail}. No agent can start.`}>
      <LockKeyhole size={12} /> vault locked
      <UnlockVaultButton />
    </span>
  );
}
