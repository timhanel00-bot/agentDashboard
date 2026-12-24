/**
 * The step that unlocks environments, wherever it is needed: a banner on top of the Map and the
 * List while the gateway runs a computeMCP without environments, and the same action in a rack's
 * slot, the machine settings and the gateway card.
 */
import { ArrowUpCircle, CheckCircle2, Server, TriangleAlert } from 'lucide-react';
import { AnimatePresence, motion } from 'motion/react';
import { useDashboard } from '../../app/store';
import { Button, ErrorText, Spinner } from '../../ui';
import { usePendingCount } from '../bridge/BridgeRequests';
import { useFolderCount } from '../bridge/FolderRequests';
import type { Gateway } from './derive';
import { duration } from './status';
import { useCompute, useNow } from './store';

/** What the update does, for everyone who is about to press the button. */
export const UPDATE_EFFECT =
  'It installs the tested computeMCP and restarts the gateway: open bridges close, containers on Docker and Apptainer hosts stop, their files stay.';

/** "Update computeMCP" with its progress and result, or the pip command when the dashboard may not. */
export function UpdateAction({ gateway, compact = false }: { gateway: Gateway; compact?: boolean }) {
  const update = useCompute((s) => s.update);
  const runUpdate = useCompute((s) => s.runUpdate);
  const now = useNow(1000);
  if (!gateway.can_update) {
    return (
      <div className="cx-update cx-update--hand">
        {compact ? 'Update computeMCP where the gateway runs:' : 'This gateway was not set up by the dashboard. Update it where it runs, then restart it:'}
        <code className="cx-hub__cmd">pip install --force-reinstall '{gateway.source}'</code>
      </div>
    );
  }
  return (
    <div className="cx-update" aria-live="polite">
      {update.phase === 'running' ? (
        <span className="cx-update__progress">
          <Spinner /> Installing computeMCP and restarting the gateway… {duration(now - update.since)}
        </span>
      ) : (
        <Button size="sm" variant="primary" title={`Install ${gateway.source} and restart the gateway`} onClick={() => void runUpdate()}>
          <ArrowUpCircle size={14} /> Update computeMCP
        </Button>
      )}
      {update.phase === 'failed' && <ErrorText error={update.error} />}
    </div>
  );
}

/** On top of the Map and the List while environments are locked behind the update. */
export function UpdateBanner({ gateway, machines }: { gateway: Gateway | null; machines: number }) {
  const update = useCompute((s) => s.update);
  const locked = !!gateway && gateway.available && machines > 0 && !gateway.environments;
  const done = !!gateway?.environments && update.phase === 'done';
  return (
    <AnimatePresence initial={false}>
      {locked && gateway && (
        <motion.div
          key="locked"
          className="cx-banner"
          role="region"
          aria-label="computeMCP update"
          initial={{ height: 0, opacity: 0 }}
          animate={{ height: 'auto', opacity: 1 }}
          exit={{ height: 0, opacity: 0 }}
        >
          <div className="cx-banner__inner">
            <TriangleAlert size={18} className="cx-banner__icon" />
            <div className="cx-banner__text">
              <strong>Environments need a newer computeMCP.</strong> The gateway on this computer runs computeMCP{' '}
              {gateway.version || '(unknown version)'}, which knows no environments, so none can be added yet. {UPDATE_EFFECT}
            </div>
            <UpdateAction gateway={gateway} />
          </div>
        </motion.div>
      )}
      {done && (
        <motion.div
          key="done"
          className="cx-banner cx-banner--ok"
          role="status"
          initial={{ height: 0, opacity: 0 }}
          animate={{ height: 'auto', opacity: 1 }}
          exit={{ height: 0, opacity: 0 }}
        >
          <div className="cx-banner__inner">
            <CheckCircle2 size={18} className="cx-banner__icon" />
            <div className="cx-banner__text">
              <strong>computeMCP is updated.</strong> Drag an image onto a machine to add an environment. Open bridges were closed by the
              restart: open them again for the tasks that need them.
            </div>
            <Button size="sm" variant="ghost" onClick={() => useCompute.setState({ update: { phase: 'idle', since: 0, error: null } })}>
              Dismiss
            </Button>
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

/** On top of the Map and the List while agents' requests for bridges and folders wait for the user. */
export function RequestsBanner() {
  const bridges = usePendingCount();
  const count = bridges + useFolderCount();
  return (
    <AnimatePresence initial={false}>
      {count > 0 && (
        <motion.div
          key="requests"
          className="cx-banner"
          role="region"
          aria-label="Requests of agents"
          initial={{ height: 0, opacity: 0 }}
          animate={{ height: 'auto', opacity: 1 }}
          exit={{ height: 0, opacity: 0 }}
        >
          <div className="cx-banner__inner">
            <Server size={18} className="cx-banner__icon" />
            <div className="cx-banner__text">
              <strong>
                {count === 1 ? 'An agent asks' : `${count} requests of agents ask`} for compute.
              </strong>{' '}
              {bridges
                ? 'Nothing is opened, shared, added or removed until you approve: your approval is the second factor.'
                : 'No folder is shared before it is approved.'}
            </div>
            <Button size="sm" variant="primary" onClick={() => useDashboard.getState().openView('attention')}>
              Show {count === 1 ? 'it' : 'them'}
            </Button>
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
