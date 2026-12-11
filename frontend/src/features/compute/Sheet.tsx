/**
 * The side sheet: everything about the selection, and the click equivalent of every gesture of
 * the Map (offer in the scope tree, new environment, connect, stop, remove).
 */
import { Bot, FileCode2, FolderKanban, LayoutDashboard, Pencil, Plug, Power, Router, Server, Settings, SquareTerminal, Trash2, Users, X } from 'lucide-react';
import { motion } from 'motion/react';
import { useEffect, useState, type ReactNode } from 'react';
import type { GraphNode } from '../../api/types';
import { Button, Checkbox, ErrorText, Field, Select, Spinner, TextInput, confirmAction } from '../../ui';
import { AddBridge, IMAGES } from '../bridge/AddBridge';
import { BridgeFoldout } from '../bridge/BridgeFoldout';
import { ScopeTree } from '../bridge/BridgesView';
import { OpenTasks } from '../bridge/OpenTasks';
import { ScopeBridges } from '../bridge/ScopeBridges';
import { GpuNote } from '../bridge/GpuNote';
import { GatewaySheet } from './GatewaySheet';
import { JobSheet, UnitJobs } from './Jobs';
import { SlurmEditor } from './SlurmEditor';
import { UpdateAction } from './Banner';
import { openBridgeTerminal, removeBridge, renameBridge, type Bridge } from '../bridge/store';
import { unitColour } from '../bridge/units';
import { idleText, type Gateway, type Model, type Unit } from './derive';
import { Advanced, badHome, changedKeys, limitsLine, limitsOf, LimitsField, MachineLimits, MoreOptions, NextStart, type Options } from './EnvOptions';
import { BlockPanel, forget, LOGIN_TEXT, NameEdit } from './Machine';
import { blockOf, containerText, duration, ledOf, runtimeHint, stateOf } from './status';
import { changeEnvironment, connectUnit, stopUnit, useCompute, useNow, type Selection } from './store';

const SHEET = { type: 'spring', stiffness: 320, damping: 34 } as const;

export function Sheet({ m, selection }: { m: Model; selection: Selection }) {
  const select = useCompute((s) => s.select);
  let body: ReactNode = null;
  if (selection.kind === 'unit' && m.units[selection.id]) body = <UnitSheet unit={m.units[selection.id]} m={m} />;
  else if (selection.kind === 'job') {
    const job = m.topology.jobs.find((j) => j.id === selection.id);
    body = job ? <JobSheet job={job} m={m} /> : <div className="cx-sheet__note">This job ended and is not listed any more.</div>;
  } else if (selection.kind === 'machine') body = <MachineSheet id={selection.id} m={m} setup={selection.at === 'setup' ? selection : null} />;
  else if (selection.kind === 'task' && m.scopes[`node:${selection.id}`]) body = <TaskSheet id={selection.id} m={m} />;
  else if (selection.kind === 'scope' && m.scopes[selection.id]) body = <ScopeSheet id={selection.id} m={m} />;
  else if (selection.kind === 'gateway') {
    body = (
      <>
        <SheetHead icon={<Router size={16} />} title="Gateway" sub={<>settings of computeMCP on this computer</>} />
        <GatewaySheet gateway={m.topology.gateway} />
      </>
    );
  } else if (selection.kind === 'add-machine') {
    body = (
      <>
        <SheetHead
          icon={<Server size={16} />}
          title="New machine"
          sub="A host the gateway logs in to; its container is the machine's default environment."
        />
        <AddBridge
          info={m.topology.gateway}
          image={selection.image}
          update={<UpdateAction gateway={m.topology.gateway} compact />}
          onClose={() => select(null)}
        />
      </>
    );
  }
  return (
    <motion.aside
      className="cx-sheet"
      aria-label="details"
      initial={{ x: 420, opacity: 0.4 }}
      animate={{ x: 0, opacity: 1 }}
      exit={{ x: 420, opacity: 0 }}
      transition={SHEET}
    >
      <button type="button" className="cx-sheet__close" aria-label="Close details" onClick={() => select(null)}>
        <X size={16} />
      </button>
      <motion.div
        key={`${selection.kind}:${selection.id}`}
        initial={{ opacity: 0, y: 8 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.2 }}
      >
        {body ?? <div className="cx-sheet__note">This is gone.</div>}
      </motion.div>
    </motion.aside>
  );
}

function SheetHead({ icon, title, sub, colour }: { icon: ReactNode; title: ReactNode; sub?: ReactNode; colour?: string }) {
  return (
    <div className="cx-sheet__head" style={colour ? { ['--cx-unit' as string]: colour } : undefined}>
      <span className={`cx-sheet__icon${colour ? ' cx-sheet__icon--unit' : ''}`}>{icon}</span>
      <div className="cx-sheet__titles">
        <div className="cx-sheet__title">{title}</div>
        {sub && <div className="cx-sheet__sub">{sub}</div>}
      </div>
    </div>
  );
}

function useRun() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const run = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await work();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, run };
}

const IDLE = [
  { value: '0', label: 'never' },
  { value: '3600', label: 'after 1 hour unused' },
  { value: '28800', label: 'after 8 hours unused' },
  { value: '86400', label: 'after 1 day unused' },
];

/** A display name with a rename button; the id and the server name it never changes. */
function Title({ id, name, label }: { id: string; name: string; label: string }) {
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState<unknown>(null);
  if (editing)
    return (
      <NameEdit
        name={name}
        label={`New name of ${name}`}
        onDone={(next) => {
          setEditing(false);
          if (next) renameBridge(id, next).catch(setError);
        }}
      />
    );
  return (
    <span className="cx-sheet__name">
      {label}
      <button type="button" className="cx-icon-btn" aria-label={`Rename ${name}`} title="Rename" onClick={() => setEditing(true)}>
        <Pencil size={13} />
      </button>
      {error != null && <ErrorText error={error} />}
    </span>
  );
}

/** Why the last connect failed, and what helps when that is known. */
function ConnectError({ unit }: { unit: Unit }) {
  const select = useCompute((s) => s.select);
  if (!unit.error) return null;
  const hint = runtimeHint(unit.error);
  return (
    <>
      <pre className="ad-bridge__hint">{unit.error}</pre>
      {hint && (
        <div className="cx-sheet__notice cx-sheet__notice--hint">
          {hint}
          <div className="cx-sheet__row">
            <Button size="sm" onClick={() => select({ kind: 'machine', id: unit.parent ?? unit.id, at: 'setup' })}>
              <SquareTerminal size={13} /> Open setup lines
            </Button>
          </div>
        </div>
      )}
    </>
  );
}

/** What the names are: the one shown here can change, the id and the server name stay. */
function Names({ unit }: { unit: Unit }) {
  return (
    <div className="cx-sheet__server">
      The name above is only the display name. The id <code>{unit.id}</code> stays, and agents see <code>{unit.server}</code>.
    </div>
  );
}

function UnitSheet({ unit, m }: { unit: Unit; m: Model }) {
  const select = useCompute((s) => s.select);
  const { busy, error, run } = useRun();
  const now = useNow();
  const machine = unit.parent ? m.units[unit.parent] : unit;
  const state = stateOf(unit, now);
  const needsFactor = unit.second_factor && unit.login !== 'connected';

  async function remove() {
    const ok = await confirmAction({
      title: `Remove ${unit.name}?`,
      body: unit.parent
        ? 'It closes for every task that has it open, its container stops and it leaves the machine’s file. The container and its files stay on the host.'
        : 'This removes the whole machine with its environments. It closes for every task; the containers and their files stay on the host.',
      confirmLabel: 'Remove',
      danger: true,
    });
    if (ok)
      await run(async () => {
        await removeBridge(unit.id);
        select(null);
      });
  }

  const head = (
    <SheetHead
      icon={<Plug size={16} />}
      colour={unitColour(m.colours[unit.id])}
      title={<Title id={unit.id} name={unit.name} label={unit.name} />}
      sub={
        unit.parent ? (
          <>
            environment of{' '}
            <button type="button" className="cx-link" onClick={() => select({ kind: 'machine', id: unit.parent! })}>
              {machine?.name ?? unit.parent}
            </button>
          </>
        ) : (
          'the default environment of this machine'
        )
      }
    />
  );

  if (!unit.configured) {
    const tasks = unit.open.length;
    return (
      <>
        {head}
        <div className="cx-sheet__status">
          <span className="cx-led cx-led--missing" /> not set up in the gateway any more
        </div>
        <Names unit={unit} />
        <div className="cx-sheet__note">
          The gateway has no target {unit.id}. {tasks ? `${tasks} task${tasks === 1 ? '' : 's'} still name it.` : 'No task names it.'}{' '}
          Forgetting it drops it from those tasks and from every scope; nothing changes on any host.
        </div>
        <div className="cx-sheet__row cx-sheet__row--end">
          <Button
            size="sm"
            variant="danger"
            disabled={busy}
            onClick={() => void run(async () => (await forget(unit.id, unit.name, tasks)) && select(null))}
          >
            <Trash2 size={13} /> Forget it
          </Button>
          {busy && <Spinner />}
        </div>
        <ErrorText error={error} />
      </>
    );
  }

  return (
    <>
      {head}
      <div className="cx-sheet__status">
        <span className={`cx-led cx-led--${state.led}`} /> {state.text}
      </div>
      <ConnectError unit={unit} />
      <Names unit={unit} />
      {unit.editable && machine ? (
        <EnvironmentEditor unit={unit} machine={machine} gateway={m.topology.gateway} />
      ) : (
        <Facts unit={unit} machine={!unit.parent} />
      )}
      {!unit.parent && unit.runtime === 'docker' && !unit.jobs && (
        <Section title="CPUs and memory">
          <MachineLimits machine={unit} gateway={m.topology.gateway} />
        </Section>
      )}
      {unit.jobs && <UnitJobs unit={unit} m={m} needsFactor={needsFactor} />}
      <Container unit={unit} host={machine?.host ?? unit.host} now={now} />
      <Section title="Connection">
        {!unit.jobs && <Connect unit={unit} needsFactor={needsFactor} />}
        <div className="cx-sheet__row">
          <Button size="sm" disabled={busy || unit.route !== 'connected'} onClick={() => void run(() => stopUnit(unit.id, unit.name))}>
            <Power size={13} /> {unit.jobs ? 'Close the login' : 'Stop container'}
          </Button>
          <Button
            size="sm"
            disabled={busy || unit.route !== 'connected'}
            title={unit.route === 'connected' ? 'A shell in this container, on this computer' : 'Connect first'}
            onClick={() => void run(() => openBridgeTerminal(unit.id))}
          >
            <SquareTerminal size={13} /> Open in Terminal
          </Button>
        </div>
      </Section>
      <Section title="Tasks that have it open">
        <OpenTasks bridge={unit.id} tasks={unit.open} />
      </Section>
      <Section title="Offered to">
        <ScopeTree bridge={unit as Bridge} busy={busy} run={run} />
      </Section>
      <div className="cx-sheet__row cx-sheet__row--end">
        <Button size="sm" variant="danger" disabled={busy} onClick={() => void remove()}>
          <Trash2 size={13} /> Remove {unit.parent ? 'environment' : 'machine'}
        </Button>
        {busy && <Spinner />}
      </div>
      <ErrorText error={error} />
    </>
  );
}

/** Kept or fresh: the container's life, running since when, who uses it, when it stops. */
function Container({ unit, host, now }: { unit: Unit; host: string; now: number }) {
  const since = unit.route === 'connected' && unit.connected_since ? new Date(unit.connected_since) : null;
  const sentences = containerText(unit, host);
  return (
    <Section title="Container">
      {sentences.length > 0 && <p className="cx-sheet__life">{sentences.join(' ')}</p>}
      <dl className="cx-facts">
        <dt>{unit.jobs ? 'Logged in' : 'Running'}</dt>
        <dd>
          {since && !Number.isNaN(since.getTime())
            ? `since ${since.toLocaleString()} (${duration(now - since.getTime())})`
            : unit.route === 'connected'
              ? 'yes'
              : unit.jobs
                ? 'not now'
                : 'stopped or not created yet'}
        </dd>
        <dt>Sessions</dt>
        <dd>{unit.sessions ? `${unit.sessions} using it now` : 'none now'}</dd>
        <dt>Idle stop</dt>
        <dd>{unit.idle_stop > 0 ? idleText(unit.idle_stop) : 'never stops by itself'}</dd>
        {unit.storage && (
          <>
            <dt>Storage</dt>
            <dd>
              <code>{unit.storage}</code> on {host || 'the host'}
            </dd>
          </>
        )}
      </dl>
    </Section>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="cx-sheet__section">
      <h3 className="cx-sheet__h">{title}</h3>
      {children}
    </section>
  );
}

function Facts({ unit, machine }: { unit: Unit; machine: boolean }) {
  return (
    <>
      <dl className="cx-facts">
        <dt>Image</dt>
        <dd>{unit.image || '—'}</dd>
        <dt>GPUs</dt>
        <dd>{unit.gpus.length ? unit.gpus.join(', ') : 'none'}</dd>
        {limitsLine(unit) && (
          <>
            <dt>May use</dt>
            <dd>{limitsLine(unit)}</dd>
          </>
        )}
        {unit.host && (
          <>
            <dt>Host</dt>
            <dd>{unit.host}</dd>
          </>
        )}
        {unit.runtime && (
          <>
            <dt>Runtime</dt>
            <dd>{unit.runtime}</dd>
          </>
        )}
      </dl>
      {machine && <FileNote machine={unit} />}
    </>
  );
}

/** Opens the file that defines a machine in the editor, at the table of `unit`. */
function EditFile({ unit }: { unit: Unit }) {
  const machine = unit.parent ?? unit.id;
  const table = unit.parent ? `targets.${machine}.environments.${unit.env}` : `targets.${machine}`;
  const config = useCompute((s) => s.config);
  const loadConfig = useCompute((s) => s.loadConfig);
  const openFile = useCompute((s) => s.openFile);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    loadConfig().catch(setError);
  }, [loadConfig]);
  const file = config?.files.find((f) => f.targets.includes(machine));
  if (error != null) return <ErrorText error={error} />;
  return (
    <Button
      size="sm"
      disabled={!file || !!file.reason}
      title={file?.reason || (file ? `Edit ${file.name} here, every setting included` : 'No file of the gateway defines it')}
      onClick={() => file && openFile(file.name, table)}
    >
      <FileCode2 size={13} /> Edit file
    </Button>
  );
}

/** Where a machine's image and GPUs are changed. */
function FileNote({ machine }: { machine: Unit }) {
  return (
    <div className="cx-sheet__filenote">
      <span className="cx-sheet__note">
        Image, GPUs and everything else are in {machine.own_file ? <code>systems/{machine.id}.toml</code> : 'the gateway file that defines it'}.
      </span>
      <EditFile unit={machine} />
    </div>
  );
}

/** The settings of an environment the dashboard may change. */
function EnvironmentEditor({ unit, machine, gateway }: { unit: Unit; machine: Unit; gateway: Gateway }) {
  const [own, setOwn] = useState<Options>(unit.own);
  const ownKey = JSON.stringify(unit.own);
  useEffect(() => setOwn(JSON.parse(ownKey) as Options), [unit.id, ownKey]);
  const options = changedKeys(unit.own, own);
  const [image, setImage] = useState(unit.image);
  const [gpus, setGpus] = useState<string[]>(unit.gpus);
  const [idle, setIdle] = useState(String(unit.idle_stop));
  const [note, setNote] = useState('');
  const { busy, error, run } = useRun();
  useEffect(() => {
    setImage(unit.image);
    setGpus(unit.gpus);
    setIdle(String(unit.idle_stop));
  }, [unit.id, unit.image, unit.gpus, unit.idle_stop]);
  const changed = image !== unit.image || [...gpus].sort().join() !== [...unit.gpus].sort().join() || Number(idle) !== unit.idle_stop || Object.keys(options).length > 0;
  const idleOptions = IDLE.some((o) => o.value === idle) ? IDLE : [...IDLE, { value: idle, label: idleText(Number(idle)) }];
  const save = () =>
    run(async () => {
      const result = await changeEnvironment(unit.id, {
        image: image !== unit.image ? image || null : null,
        gpus: gpus as ('nvidia' | 'amd' | 'intel')[],
        idle_stop: Number(idle),
        ...options,
      });
      setNote(result.note || 'Saved.');
    });
  return (
    <div className="cx-editor">
      <Field label="Image">
        {(id) => (
          <>
            <TextInput id={id} list={`${id}-presets`} value={image} disabled={busy} onChange={(e) => setImage(e.target.value.trim())} />
            <datalist id={`${id}-presets`}>
              {IMAGES.filter((i) => i.value).map((i) => (
                <option key={i.value} value={i.value} label={i.label} />
              ))}
            </datalist>
          </>
        )}
      </Field>
      <div className="cx-envform__gpus" role="group" aria-label="GPU access">
        {(['nvidia', 'amd', 'intel'] as const).map((g) => (
          <Checkbox
            key={g}
            label={g}
            checked={gpus.includes(g)}
            disabled={busy}
            onChange={(on) => setGpus(on ? [...gpus, g] : gpus.filter((x) => x !== g))}
          />
        ))}
      </div>
      <GpuNote gpus={gpus} image={image} />
      <LimitsField
        unit={unit}
        gateway={gateway}
        value={limitsOf(own)}
        inherited={limitsOf(machine)}
        disabled={busy}
        onChange={(v) => setOwn({ ...own, ...v })}
      />
      <Field label="Stop the container">
        {(id) => <Select id={id} options={idleOptions} value={idle} disabled={busy} onChange={(e) => setIdle(e.target.value)} />}
      </Field>
      <Advanced
        key={unit.id}
        open={unit.own.host_home !== null || unit.own.auto_connect === true || unit.own.sandbox !== null || unit.own.build_location !== null}
        summary={machine.runtime === 'apptainer' ? 'home folder, start, build' : 'home folder, start'}
      >
        <MoreOptions machine={machine} value={own} disabled={busy} onChange={setOwn} />
      </Advanced>
      <div className="cx-sheet__row">
        {changed && (
          <Button size="sm" variant="primary" disabled={busy || !image || badHome(own.host_home)} onClick={() => void save()}>
            Save
          </Button>
        )}
        {busy && <Spinner />}
        <span className="cx-sheet__push">
          <EditFile unit={unit} />
        </span>
      </div>
      {!changed && <NextStart note={note} unit={unit} onDone={() => setNote('')} />}
      <ErrorText error={error} />
    </div>
  );
}

/** Connect once; with a second factor field when the machine's login needs one. */
function Connect({ unit, needsFactor }: { unit: Unit; needsFactor: boolean }) {
  const [factor, setFactor] = useState('');
  const { busy, error, run } = useRun();
  const connect = () => void run(() => connectUnit(unit.id, factor || undefined).finally(() => setFactor('')));
  return (
    <div className="cx-sheet__connect">
      {needsFactor && (
        <TextInput
          type="password"
          autoComplete="one-time-code"
          aria-label={`Second factor for ${unit.name}`}
          placeholder="one-time code"
          value={factor}
          disabled={busy}
          onChange={(e) => setFactor(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && factor && connect()}
        />
      )}
      <Button size="sm" variant="primary" disabled={busy || unit.route === 'connected' || (needsFactor && !factor)} onClick={connect}>
        {unit.route === 'connected' ? 'Connected' : needsFactor ? 'Log in and connect' : 'Connect'}
      </Button>
      {busy && <Spinner />}
      <ErrorText error={error} />
    </div>
  );
}

function MachineSheet({ id, m, setup }: { id: string; m: Model; setup: object | null }) {
  const select = useCompute((s) => s.select);
  const openForm = useCompute((s) => s.openForm);
  const now = useNow();
  const group = m.groups.find((g) => g.id === id);
  const machine = group?.machine ?? null;
  const { busy, error, run } = useRun();
  if (!group) return <div className="cx-sheet__note">This machine is gone.</div>;
  const name = machine?.name ?? id;
  const count = group.environments.length;
  const block = blockOf(m.topology.gateway, machine, id);
  const ghost = !machine?.configured;
  async function remove() {
    const ok = await confirmAction({
      title: `Remove ${name}?`,
      body:
        (count ? `Its ${count} environment${count === 1 ? '' : 's'} go with it. ` : '') +
        'It closes for every task in every project; the machine’s file is set aside as .removed. Containers and their files stay on the host.',
      confirmLabel: 'Remove machine',
      danger: true,
    });
    if (ok)
      await run(async () => {
        await removeBridge(id);
        select(null);
      });
  }
  return (
    <>
      <SheetHead
        icon={<Settings size={16} />}
        title={machine && !ghost ? <Title id={id} name={name} label={name} /> : name}
        sub={ghost ? 'not set up in the gateway any more' : `Machine settings · ${count + 1} container${count ? 's' : ''} behind one login`}
      />
      {ghost ? (
        <BlockPanel block={block!} gateway={m.topology.gateway} group={group} shaken={false} />
      ) : (
        <>
          {machine && <ConnectError unit={machine} />}
          {machine && <Names unit={machine} />}
          <dl className="cx-facts">
            <dt>Host</dt>
            <dd>{machine?.host || '—'}</dd>
            <dt>Runtime</dt>
            <dd>{machine?.runtime || '—'}</dd>
            <dt>Storage</dt>
            <dd>{machine?.storage ? <code>{machine.storage}</code> : '—'}</dd>
            <dt>Login</dt>
            <dd>
              {LOGIN_TEXT[machine?.login ?? ''] ?? machine?.login}
              {machine?.second_factor ? ' · asks for a one-time code' : ' · no second factor'}
            </dd>
            <dt>File</dt>
            <dd>{machine?.own_file ? <code>systems/{id}.toml</code> : 'not a file of its own'}</dd>
          </dl>
          {machine && machine.second_factor && machine.login !== 'connected' && (
            <Section title="Log in">
              <div className="cx-sheet__note">The first container to connect logs in with your code; the others join that login without one.</div>
              <Connect unit={machine} needsFactor />
            </Section>
          )}
          {machine && machine.configured && (
            <Section title="Where containers run">
              <SlurmEditor machine={id} name={name} setup={setup} />
            </Section>
          )}
          {machine && (
            <Section title="Default container">
              <dl className="cx-facts">
                <dt>Image</dt>
                <dd>{machine.image || '—'}</dd>
                <dt>GPUs</dt>
                <dd>{machine.gpus.length ? machine.gpus.join(', ') : 'none'}</dd>
                {limitsLine(machine) && (
                  <>
                    <dt>May use</dt>
                    <dd>{limitsLine(machine)}</dd>
                  </>
                )}
              </dl>
              {machine.runtime === 'docker' && !machine.jobs && <MachineLimits machine={machine} gateway={m.topology.gateway} />}
              <FileNote machine={machine} />
            </Section>
          )}
        </>
      )}
      <Section title="Environments">
        <div className="cx-sheet__list">
          {[...(machine ? [machine] : []), ...group.environments].map((u) => (
            <button
              key={u.id}
              type="button"
              className="cx-sheet__unit"
              style={{ ['--cx-unit' as string]: unitColour(m.colours[u.id]) }}
              onClick={() => select({ kind: 'unit', id: u.id })}
            >
              <span className={`cx-led cx-led--${ledOf(u)}`} />
              <span className="cx-sheet__swatch" />
              {u.parent ? u.name : 'default'}
              <span className="cx-sheet__state">{stateOf(u, now).text}</span>
            </button>
          ))}
        </div>
        {!ghost &&
          (block ? (
            <BlockPanel block={block} gateway={m.topology.gateway} group={group} shaken={false} />
          ) : (
            <div className="cx-sheet__row">
              <Button size="sm" onClick={() => openForm(id, IMAGES[0].value)}>
                New environment
              </Button>
              <span className="cx-sheet__note">or drag an image from the shelf onto the machine</span>
            </div>
          ))}
      </Section>
      {!ghost && (
        <div className="cx-sheet__row cx-sheet__row--end">
          <Button size="sm" variant="danger" disabled={busy} onClick={() => void remove()}>
            <Trash2 size={13} /> Remove machine
          </Button>
          {busy && <Spinner />}
        </div>
      )}
      <ErrorText error={error} />
    </>
  );
}

function TaskSheet({ id, m }: { id: string; m: Model }) {
  const line = m.scopes[`node:${id}`];
  const node = { id, kind: 'agent', name: line.scope.name } as GraphNode;
  return (
    <>
      <SheetHead
        icon={<Bot size={16} />}
        title={line.scope.name}
        sub={`task in ${line.scope.project}${line.state ? ` · ${line.state}` : ''}`}
      />
      <Section title="Bridges of this task">
        <BridgeFoldout node={node} inSettings />
      </Section>
    </>
  );
}

const SCOPE_ICONS = {
  dashboard: LayoutDashboard,
  project: FolderKanban,
  group: Users,
  task: Bot,
};

function ScopeSheet({ id, m }: { id: string; m: Model }) {
  const line = m.scopes[id];
  const Icon = SCOPE_ICONS[line.scope.kind];
  return (
    <>
      <SheetHead
        icon={<Icon size={16} />}
        title={line.scope.name}
        sub={line.scope.kind === 'dashboard' ? 'every task of every project' : line.scope.kind}
      />
      <ScopeBridges scope={id} kind={line.scope.kind} />
    </>
  );
}
