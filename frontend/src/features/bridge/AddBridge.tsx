/** The form for a new bridge: a host, the image of its container and how to log in. */
import { useState } from 'react';
import { Button, Checkbox, ErrorText, Field, Select, Spinner, TextInput, confirmAction } from '../../ui';
import { addBridge, readSshHosts, type BridgeTargets, type NewTarget } from './store';

/** Images with apt, which computeMCP needs; each brings its vendor's compiler. */
const IMAGES = [
  { value: 'ubuntu:24.04', label: 'Ubuntu 24.04 (plain)', gpu: '' },
  { value: 'nvidia/cuda:13.5.1-devel-ubuntu24.04', label: 'NVIDIA CUDA 13.5.1', gpu: 'nvidia' },
  { value: 'rocm/dev-ubuntu-24.04:7.2.4-complete', label: 'AMD ROCm 7.2.4', gpu: 'amd' },
  { value: 'intel/oneapi-basekit:2025.3.2-0-devel-ubuntu24.04', label: 'Intel oneAPI 2025.3.2', gpu: 'intel' },
  { value: '', label: 'Other image…', gpu: '' },
];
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

const EMPTY_MANUAL = { hostname: '', port: '22', user: '', identity_file: '', proxy_jump: '' };

/** The form for a new bridge, offered at `scope` at once when one is given. */
export function AddBridge({ info, scope, onClose }: { info: BridgeTargets; scope?: string; onClose: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [name, setName] = useState('');
  const [source, setSource] = useState('config');
  const [host, setHost] = useState('');
  const [names, setNames] = useState<string[] | null>(null);
  const [manual, setManual] = useState(EMPTY_MANUAL);
  const [runtime, setRuntime] = useState('docker');
  const [preset, setPreset] = useState(IMAGES[0].value);
  const [image, setImage] = useState(IMAGES[0].value);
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
      name: name || host,
      scope: scope ?? null,
      image,
      runtime: runtime as NewTarget['runtime'],
      gpus: gpu ? [gpu as 'nvidia' | 'amd' | 'intel'] : [],
      storage,
      second_factor: secondFactor,
      container_key: key,
      host_key_sha256: hostKey,
    };
    const { port, ...fields } = manual;
    const target =
      source === 'config'
        ? { ...common, ssh_host: host }
        : { ...common, manual: { ...fields, port: Number(port) } };
    try {
      if ((await addBridge(target)).needsRestart) {
        const ok = await confirmAction({
          title: 'Restart the computeMCP gateway?',
          body:
            'The gateway learns about hosts entered by hand only when it starts. This is needed once. The restart closes every connection ' +
            'and stops the containers it runs on your Docker and Apptainer hosts, so commands running there end. Open bridges close and need a click to open again, ' +
            'except those that ask for a one-time code.',
          confirmLabel: 'Restart and add',
        });
        if (!ok) return;
        await addBridge({ ...target, restart_gateway: true });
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

  const ready = image && (source === 'config' ? host : name && manual.hostname && manual.port && hostKey);
  return (
    <div
      className="ad-bridge__add"
      // Not a <form>: this also stands inside the agent settings form, which Enter would save.
      onKeyDown={(e) => e.key === 'Enter' && e.target instanceof HTMLInputElement && e.preventDefault()}
    >
      <Field label="Name" hint="Shown in the dashboard; you can change it later.">
        {(id) => (
          <TextInput id={id} value={name} maxLength={60} placeholder={host || 'GPU box, CUDA'} disabled={busy} onChange={(e) => setName(e.target.value)} />
        )}
      </Field>
      <Field label="Host">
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
      <Field label="Image" hint="What the container starts from. Two bridges to one host can use different images.">
        {(id) => (
          <Select
            id={id}
            options={IMAGES}
            value={preset}
            disabled={busy}
            onChange={(e) => {
              const next = IMAGES.find((i) => i.value === e.target.value);
              setPreset(e.target.value);
              setImage(e.target.value);
              if (next) setGpu(next.gpu);
            }}
          />
        )}
      </Field>
      {preset === '' && (
        <Field label="Image name" hint="From a registry, with apt inside (Debian or Ubuntu based).">
          {(id) => (
            <TextInput id={id} value={image} placeholder="registry/name:tag" disabled={busy} onChange={(e) => setImage(e.target.value.trim())} />
          )}
        </Field>
      )}
      <Field label="GPU access" hint="Which of the host's GPUs the container may use.">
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
        {scope && 'The bridge is offered here at once. Containers that have no computeMCP client yet get it at their next start. '}
        The computeMCP gateway on this computer logs in with your SSH setup once the bridge is opened. Slurm clusters need more
        settings: see docs/compute-bridge.md.
      </div>
      <div className="ad-bridge__target">
        <Button size="sm" disabled={busy || !ready || !storage} onClick={() => void add()}>
          Add bridge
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
