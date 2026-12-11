/**
 * The gateway's own settings: how many terminal sessions agents may hold, its configuration
 * files, and the restart that some settings wait for.
 */
import { FileCode2, Lock, RotateCw } from 'lucide-react';
import { useEffect, useState, type ReactNode } from 'react';
import { Button, ErrorText, Field, Select, Spinner } from '../../ui';
import { Stepper } from './controls';
import type { Gateway } from './derive';
import { duration } from './status';
import { restartGateway, saveSessions, useCompute, type SessionLimits } from './store';

const IDLE = [1800, 3600, 4 * 3600, 12 * 3600, 24 * 3600];

export function GatewaySheet({ gateway }: { gateway: Gateway }) {
  const config = useCompute((s) => s.config);
  const loadConfig = useCompute((s) => s.loadConfig);
  const openFile = useCompute((s) => s.openFile);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    loadConfig().catch(setError);
  }, [loadConfig]);
  if (error != null) return <ErrorText error={error} />;
  if (!config) return <Spinner />;
  return (
    <>
      <dl className="cx-facts">
        <dt>Address</dt>
        <dd>
          <code>{gateway.gateway.replace(/^https?:\/\//, '') || '—'}</code>
        </dd>
        <dt>computeMCP</dt>
        <dd>{gateway.version || 'not running'}</dd>
        <dt>Folder</dt>
        <dd>
          <code>{config.directory}</code>
        </dd>
      </dl>
      {config.restart.length > 0 && <RestartNote keys={config.restart} canRestart={config.can_restart} />}
      <Part title="Terminal sessions">
        {config.sessions_file ? (
          <div className="cx-sheet__note">
            They are set in <code>{config.sessions_file}</code>: change <code>[sessions]</code> there.
          </div>
        ) : (
          <Sessions now={config.sessions} />
        )}
      </Part>
      <Part title="Configuration files">
        <div className="cx-files">
          {config.files.map((f) => (
            <button
              key={f.name}
              type="button"
              className={`cx-files__item${f.reason ? ' cx-files__item--locked' : ''}`}
              disabled={!!f.reason}
              title={f.path}
              onClick={() => openFile(f.name)}
            >
              {f.reason ? <Lock size={13} /> : <FileCode2 size={13} />}
              <span className="cx-files__name">{f.name}</span>
              <span className={f.reason ? 'cx-files__why' : 'cx-files__what'}>
                {f.reason || (f.targets.length ? f.targets.join(', ') : 'the gateway itself')}
              </span>
            </button>
          ))}
        </div>
        <div className="cx-sheet__note">
          Every setting of computeMCP, also those this view has no control for. The gateway checks a change before it is saved.
        </div>
      </Part>
    </>
  );
}

function Part({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="cx-sheet__section">
      <h3 className="cx-sheet__h">{title}</h3>
      {children}
    </section>
  );
}

function Sessions({ now }: { now: SessionLimits }) {
  const [most, setMost] = useState<number | null>(now.max_per_client ?? 16);
  const [idle, setIdle] = useState(String(now.idle_timeout));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    setMost(now.max_per_client ?? 16);
    setIdle(String(now.idle_timeout));
  }, [now.max_per_client, now.idle_timeout]);
  const changed = most !== now.max_per_client || idle !== String(now.idle_timeout);
  const times = [...new Set([...IDLE, Number(idle)])].sort((a, b) => a - b);
  async function save() {
    setBusy(true);
    setError(null);
    try {
      await saveSessions({ max_per_client: most ?? 16, idle_timeout: Number(idle) });
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="cx-editor">
      <Field
        label="At a time, per task and environment"
        hint="How many commands the agents of one task can keep running side by side in one container. computeMCP's default is 16."
      >
        {() => (
          <div className="cx-sheet__row cx-sheet__row--tight">
            <Stepper label="Sessions at a time" value={most} onChange={setMost} max={1000} start={16} unset="16" disabled={busy} />
            {[16, 64, 256].map((n) => (
              <button
                key={n}
                type="button"
                className={`cx-pick${most === n ? ' cx-pick--on' : ''}`}
                disabled={busy}
                onClick={() => setMost(n)}
              >
                {n}
              </button>
            ))}
          </div>
        )}
      </Field>
      <Field label="Close a session after" hint="Time in which no agent wrote to it or read from it. What still runs in it ends.">
        {(id) => (
          <Select
            id={id}
            options={times.map((s) => ({ value: String(s), label: duration(s * 1000) }))}
            value={idle}
            disabled={busy}
            onChange={(e) => setIdle(e.target.value)}
          />
        )}
      </Field>
      {changed && (
        <div className="cx-sheet__row">
          <Button size="sm" variant="primary" disabled={busy || !most} onClick={() => void save()}>
            Save
          </Button>
          {busy && <Spinner />}
          <span className="cx-sheet__note">Counts from the gateway&apos;s next start.</span>
        </div>
      )}
      <ErrorText error={error} />
    </div>
  );
}

/** Saved settings the running gateway does not use yet. */
export function RestartNote({ keys, canRestart }: { keys: string[]; canRestart: boolean }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function restart() {
    setBusy(true);
    setError(null);
    try {
      await restartGateway();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="cx-sheet__notice" role="status">
      The gateway uses{' '}
      {keys.map((k, i) => (
        <span key={k}>
          {i > 0 && ', '}
          <code>{k}</code>
        </span>
      ))}{' '}
      only after a restart. A restart closes every open bridge and stops the containers on Docker and Apptainer hosts.
      <div className="cx-sheet__row">
        {canRestart ? (
          <Button size="sm" disabled={busy} onClick={() => void restart()}>
            <RotateCw size={13} /> Restart the gateway…
          </Button>
        ) : (
          <span className="cx-sheet__note">It does not run as a service here: restart it where you started it.</span>
        )}
        {busy && <Spinner />}
      </div>
      <ErrorText error={error} />
    </div>
  );
}
