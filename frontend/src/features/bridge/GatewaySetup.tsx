/** Host-wide computeMCP steps: set up the gateway with one click, add a compute target. */
import { useEffect, useState } from 'react';
import { useDashboard } from '../../app/store';
import { Button, Checkbox, ErrorText, Field, Section, Select, Spinner, TextInput, confirmAction } from '../../ui';
import { addTarget, readSshHosts, removeTarget, setUpGateway, useBridge, type BridgeTargets, type NewTarget } from './store';

const GPUS = [
  { value: '', label: 'none' },
  { value: 'nvidia', label: 'NVIDIA' },
  { value: 'amd', label: 'AMD' },
  { value: 'intel', label: 'Intel' },
];
const SOURCES = [
  { value: 'config', label: 'Host from my SSH configuration' },
  { value: 'manual', label: 'Enter a host by hand' },
];
const RUNTIMES = [
  { value: 'docker', label: 'Docker' },
  { value: 'apptainer', label: 'Apptainer' },
];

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

const EMPTY_MANUAL = { name: '', hostname: '', port: '22', user: '', identity_file: '', proxy_jump: '' };

/** Where host-wide targets are added and removed. */
export function ManageLink() {
  const openView = useDashboard((s) => s.openView);
  return (
    <Button size="sm" variant="ghost" onClick={() => openView('dashboard-settings')}>
      Compute targets in Dashboard settings
    </Button>
  );
}

/** Dashboard settings, "Compute bridge": the gateway and the compute targets of this computer. */
export function HostBridge() {
  const targets = useBridge((s) => s.targets);
  const loadTargets = useBridge((s) => s.loadTargets);
  const [adding, setAdding] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    loadTargets().catch(setError);
  }, [loadTargets]);

  async function remove(name: string) {
    const ok = await confirmAction({
      title: `Remove ${name}?`,
      body:
        `Every agent in every project loses its access to ${name}, and commands running there through computeMCP are cut off. ` +
        'The container and its files on that host stay.',
      confirmLabel: 'Remove target',
    });
    if (!ok) return;
    setBusy(true);
    setError(null);
    try {
      await removeTarget(name);
      await useDashboard.getState().loadProjects();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Section title="Compute bridge">
      <div className="ad-bridge">
        <div className="ad-bridge__note">
          Compute targets (GPU hosts, clusters) for agents, through one computeMCP gateway on this computer. Each agent needs its
          own tick, in its Bridge panel.
        </div>
        {targets && !targets.available && (
          <>
            <div className="ad-bridge__note">{targets.detail}</div>
            <GatewaySetupButton />
          </>
        )}
        {targets?.targets.map((name) => (
          <div key={name} className="ad-bridge__target">
            <span>{name}</span>
            <Button size="sm" variant="ghost" disabled={busy} aria-label={`Remove ${name}`} onClick={() => void remove(name)}>
              Remove
            </Button>
          </div>
        ))}
        <ErrorText error={error} />
        {targets?.available &&
          (adding ? (
            <AddTarget info={targets} onClose={() => setAdding(false)} />
          ) : (
            <Button size="sm" onClick={() => setAdding(true)}>
              Add a compute target
            </Button>
          ))}
      </div>
    </Section>
  );
}

function AddTarget({ info, onClose }: { info: BridgeTargets; onClose: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [source, setSource] = useState('config');
  const [host, setHost] = useState('');
  const [names, setNames] = useState<string[] | null>(null);
  const [manual, setManual] = useState(EMPTY_MANUAL);
  const [runtime, setRuntime] = useState('docker');
  const [gpu, setGpu] = useState('');
  const [storage, setStorage] = useState('$HOME/computemcp');
  const [key, setKey] = useState(info.container_key);
  const [secondFactor, setSecondFactor] = useState(false);
  const [hostKey, setHostKey] = useState('');

  async function readConfig(on: boolean) {
    setError(null);
    if (!on) return setNames(null);
    try {
      setNames(await readSshHosts());
    } catch (e) {
      setError(e);
    }
  }

  async function add() {
    setBusy(true);
    setError(null);
    const common = {
      runtime: runtime as NewTarget['runtime'],
      gpus: gpu ? [gpu as 'nvidia' | 'amd' | 'intel'] : [],
      storage,
      second_factor: secondFactor,
      container_key: key,
      host_key_sha256: hostKey,
    };
    const { name, port, ...fields } = manual;
    const target =
      source === 'config'
        ? { ...common, name: host.replace(/\./g, '-'), ssh_host: host }
        : { ...common, name, manual: { ...fields, port: Number(port) } };
    try {
      if ((await addTarget(target)).needsRestart) {
        const ok = await confirmAction({
          title: 'Restart the computeMCP gateway?',
          body:
            'The gateway learns about hosts entered by hand only when it starts. This is needed once. The restart closes every connection ' +
            'and stops the containers it runs on your Docker and Apptainer hosts, so commands running there end. Ticked targets reconnect on their own, ' +
            'except those that ask for a one-time code.',
          confirmLabel: 'Restart and add',
        });
        if (!ok) return;
        await addTarget({ ...target, restart_gateway: true });
      }
      onClose();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  const text = (field: keyof typeof EMPTY_MANUAL, label: string, hint?: string, placeholder?: string) => (
    <Field label={label} hint={hint}>
      {(id) => (
        <TextInput
          id={id}
          value={manual[field]}
          placeholder={placeholder}
          disabled={busy}
          onChange={(e) => setManual({ ...manual, [field]: e.target.value })}
        />
      )}
    </Field>
  );

  const ready = source === 'config' ? host : manual.name && manual.hostname && manual.port && hostKey;
  return (
    <div className="ad-bridge__add">
      <Field label="New target">
        {(id) => <Select id={id} options={SOURCES} value={source} disabled={busy} onChange={(e) => setSource(e.target.value)} />}
      </Field>
      {source === 'config' ? (
        <>
          <Field label="SSH host" hint="The name you use with ssh.">
            {(id) => (
              <>
                <TextInput
                  id={id}
                  list={`${id}-names`}
                  value={host}
                  disabled={busy}
                  onChange={(e) => setHost(e.target.value.trim())}
                />
                <datalist id={`${id}-names`}>
                  {(names ?? []).map((n) => (
                    <option key={n} value={n} />
                  ))}
                </datalist>
              </>
            )}
          </Field>
          <Checkbox
            label={`Suggest names from ${info.ssh_config}`}
            checked={names !== null}
            disabled={busy}
            onChange={(on) => void readConfig(on)}
          />
          <div className="ad-bridge__note">
            {names
              ? `${names.length} host names found.`
              : 'Ticking this reads the file once and takes only the host names. Keys are not read, nothing is stored, and agents do not get the list.'}
          </div>
        </>
      ) : (
        <>
          {text('name', 'Target name', 'Letters, digits, - and _', 'gpu-box')}
          {text('hostname', 'Host name or address', undefined, 'gpu.example.org')}
          {text('port', 'Port')}
          {text('user', 'User', 'Empty: your user name on this computer.')}
          {text('identity_file', 'Your login key (file path)', 'Only the path is stored. Empty: your default keys. Keys in your SSH agent are tried first.', '~/.ssh/id_ed25519')}
          {text('proxy_jump', 'Jump host', 'Optional: [user@]host[:port]')}
          <div className="ad-bridge__note">
            This form cannot open ports or run commands. Defaults for all hosts (Host *) in your own SSH configuration still apply.
          </div>
        </>
      )}
      <Field
        label="Host key fingerprint"
        hint={
          (source === 'config' ? 'Recommended: without it the gateway logs in without checking that this is the right host. ' : 'Required. ') +
          'If you have logged in to the host before, ssh-keygen -l -F <host name> shows it.'
        }
      >
        {(id) => (
          <TextInput id={id} value={hostKey} placeholder="SHA256:…" disabled={busy} onChange={(e) => setHostKey(e.target.value.trim())} />
        )}
      </Field>
      <Field label="Container runtime on that host">
        {(id) => (
          <Select id={id} options={RUNTIMES} value={runtime} disabled={busy} onChange={(e) => setRuntime(e.target.value)} />
        )}
      </Field>
      <Field label="GPUs">
        {(id) => <Select id={id} options={GPUS} value={gpu} disabled={busy} onChange={(e) => setGpu(e.target.value)} />}
      </Field>
      <Field label="Storage folder on that host">
        {(id) => <TextInput id={id} value={storage} disabled={busy} onChange={(e) => setStorage(e.target.value.trim())} />}
      </Field>
      <Field
        label="Key for the container (file path on this computer)"
        hint="A separate key the gateway uses inside the container it builds. Created if the file does not exist. Do not use your own key."
      >
        {(id) => <TextInput id={id} value={key} disabled={busy} onChange={(e) => setKey(e.target.value)} />}
      </Field>
      <Checkbox label="Login asks for a one-time code" checked={secondFactor} disabled={busy} onChange={setSecondFactor} />
      <div className="ad-bridge__note">
        The computeMCP gateway on this computer logs in with your SSH setup once the target is ticked. Slurm clusters need more
        settings: see docs/compute-bridge.md.
      </div>
      <div className="ad-bridge__target">
        <Button size="sm" disabled={busy || !ready || !storage} onClick={() => void add()}>
          Add target
        </Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={onClose}>
          Close
        </Button>
        {busy && <Spinner />}
      </div>
      <ErrorText error={error} />
    </div>
  );
}
