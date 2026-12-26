/** Dashboard settings: the agent programs and the container images. */
import { useEffect, useState } from 'react';
import { api, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';
import { onEvent, useDashboard } from '../../app/store';
import { Button, Checkbox, ErrorText, Row, Topic } from '../../ui';
import { changeProgram, checkPrograms, usePrograms, useProgramsLoaded, type Program } from './store';
import { useBusy } from './useBusy';

type UpdateStatus = Schemas['UpdateStatus'];
type AgentContainer = Schemas['AgentContainer'];

function useTerok() {
  return useDashboard((state) => state.runtimes.some((runtime) => runtime.name === 'terok' && runtime.available));
}

function ProgramLine({ program }: { program: Program }) {
  const { busy, error, run } = useBusy();
  const running = program.state === 'running';
  const uses = program.current ?? 'the version built into each container';
  return (
    <li>
      <strong>{program.name}</strong>: agents use {uses}
      {program.newer ? `, newest is ${program.latest}` : program.latest ? ' (newest)' : ''}
      <Row>
        {program.newer && (
          <Button size="sm" disabled={busy || running} onClick={() => void run(() => changeProgram(program.provider, 'update'))}>
            {running ? 'Updating…' : `Update to ${program.latest}`}
          </Button>
        )}
        {program.previous && (
          <Button size="sm" disabled={busy || running} onClick={() => void run(() => changeProgram(program.provider, 'previous'))}>
            Switch to {program.previous}
          </Button>
        )}
      </Row>
      {running && <p role="status">{program.detail}</p>}
      {program.state === 'failed' && <ErrorText error={program.detail} />}
      <ErrorText error={error} />
    </li>
  );
}

export function AgentPrograms() {
  const available = useTerok();
  useProgramsLoaded();
  const programs = usePrograms((s) => s.programs);
  const { busy, error, run } = useBusy();
  if (!available) return null;
  return (
    <Topic title="Agent programs">
      <p>
        The dashboard looks for new releases when it starts and once a day. Agents share what you update and use it from their next start; their
        containers stay as they are.
      </p>
      <ul>{(programs ?? []).map((program) => <ProgramLine key={program.provider} program={program} />)}</ul>
      <Row>
        <Button size="sm" disabled={busy} onClick={() => void run(checkPrograms)}>
          {busy ? 'Checking…' : 'Check for updates'}
        </Button>
      </Row>
      <ErrorText error={error} />
    </Topic>
  );
}

/** What moves into the workspace, looked up once the agent is picked (it can take a minute). */
function OwnFiles({ agent }: { agent: string }) {
  const [files, setFiles] = useState<string[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    void unwrap(api.GET('/api/runtimes/terok/containers/{agent_id}/files', { params: { path: { agent_id: agent } } })).then(setFiles, setError);
  }, [agent]);
  if (error) return <ErrorText error={error} />;
  if (!files) return <p role="status">Looking for files outside its workspace…</p>;
  if (!files.length) return <p>No files of its own outside the workspace.</p>;
  return <p>Copied into its workspace first: {files.join(', ')}</p>;
}

function describe(container: AgentContainer) {
  const image = container.image_from ? `image of ${new Date(container.image_from).toLocaleDateString()}` : 'unknown image';
  if (container.marked) return `${image}, gets a fresh container at its next start`;
  return container.outdated ? `${image}, there is a newer one` : image;
}

export function AgentContainers() {
  const available = useTerok();
  const projects = useDashboard((state) => state.projects);
  const [containers, setContainers] = useState<AgentContainer[] | null>(null);
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set());
  const [status, setStatus] = useState<UpdateStatus | null>(null);
  const { busy, error, run } = useBusy();
  const state = status?.state;
  useEffect(() => {
    if (!available) return;
    void run(async () => setStatus(await unwrap(api.GET('/api/runtimes/terok/update'))));
    const off = onEvent('terok.update', (event) => setStatus(event.data as UpdateStatus));
    return () => void off();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `run` only sets state
  }, [available]);
  useEffect(() => {
    if (!available || state === 'running') return;
    void run(async () => setContainers(await unwrap(api.GET('/api/runtimes/terok/containers'))));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `run` only sets state
  }, [available, state]);
  if (!available) return null;
  const running = state === 'running';
  const toggle = (agent: string, on: boolean) =>
    setPicked((now) => {
      const next = new Set(now);
      if (on) next.add(agent);
      else next.delete(agent);
      return next;
    });
  const rebuild = () =>
    run(async () => {
      setStatus(await unwrap(api.POST('/api/runtimes/terok/update', { body: { agents: [...picked] } })));
      setPicked(new Set());
    });
  const shown = projects.filter((project) => containers?.some((c) => c.project === project.id));
  return (
    <Topic title="Container images">
      <p>
        Rebuilding brings everything in the images up to date, such as system packages and Terok&rsquo;s own scripts. It takes several minutes, and
        agents go on working meanwhile. New agents use the new images; the agents picked here get a fresh container at their next start.
      </p>
      <p>
        A fresh container keeps the workspace, the chat and the provider settings. The agent&rsquo;s own files elsewhere are copied into its workspace.
        Packages it installed and hidden folders in its home folder are lost.
      </p>
      {shown.map((project) => (
        <fieldset key={project.id} disabled={running}>
          <legend>{project.name}</legend>
          {containers!.filter((c) => c.project === project.id).map((c) => (
            <div key={c.agent}>
              <Checkbox label={`${c.name}: ${describe(c)}`} checked={picked.has(c.agent)} disabled={running} onChange={(on) => toggle(c.agent, on)} />
              {picked.has(c.agent) && <OwnFiles agent={c.agent} />}
            </div>
          ))}
        </fieldset>
      ))}
      <Row>
        <Button size="sm" disabled={running || busy} onClick={() => void rebuild()}>
          {running ? 'Rebuilding…' : picked.size ? `Rebuild images, fresh container for ${picked.size}` : 'Rebuild images'}
        </Button>
      </Row>
      {running && <p role="status">{status?.detail}</p>}
      {state === 'done' && (
        <p role="status">
          Rebuilt: {status?.projects.join(', ')}.
          {status!.moved > 0 && ` ${status!.moved} agent${status!.moved === 1 ? ' gets' : 's get'} a fresh container at the next start.`}
        </p>
      )}
      {state === 'failed' && <ErrorText error={status?.detail} />}
      <ErrorText error={error} />
    </Topic>
  );
}
