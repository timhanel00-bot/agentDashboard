/** The computeMCP gateway of this computer: set it up with one click, and the way to the registry. */
import { useEffect, useState } from 'react';
import { useDashboard } from '../../app/store';
import { Button, ErrorText, Spinner, confirmAction } from '../../ui';
import { setUpGateway, useBridge } from './store';

/** Installs and starts the gateway on this host; needed once, for all projects and containers. */
export function GatewaySetupButton({ onDone }: { onDone?: () => Promise<void> | void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const loadTargets = useBridge((s) => s.loadTargets);

  // For the paths the confirmation names.
  useEffect(() => {
    loadTargets().catch(setError);
  }, [loadTargets]);

  async function setUp() {
    const paths = useBridge.getState().targets?.setup_paths ?? [];
    const ok = await confirmAction({
      title: 'Set up computeMCP on this host?',
      body:
        'Downloads and installs computeMCP, creates its configuration and starts it as a user service. ' +
        (paths.length ? `It writes to: ${paths.join(', ')}. ` : '') +
        'Your SSH folder is not touched. This is done once, for all projects and containers.',
      confirmLabel: 'Set up computeMCP',
    });
    if (!ok) return;
    setBusy(true);
    setError(null);
    try {
      await setUpGateway();
      await onDone?.();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Button size="sm" disabled={busy} onClick={() => void setUp()}>
        {busy ? 'Setting up computeMCP…' : 'Set up computeMCP on this host'}
      </Button>
      {busy && <Spinner />}
      <ErrorText error={error} />
    </>
  );
}

/** Opens the Compute view: every machine and environment with its scopes. */
export function RegistryLink() {
  const openView = useDashboard((s) => s.openView);
  return (
    <Button size="sm" variant="ghost" onClick={() => openView('bridges')}>
      Open Compute
    </Button>
  );
}
