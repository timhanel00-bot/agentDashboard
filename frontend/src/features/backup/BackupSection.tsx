/**
 * Backups: export to and import from a file. In the dashboard settings they cover every project,
 * in the project settings all nodes of that project.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { api, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';
import { Button, Checkbox, ErrorText, Field, Section, Spinner, Stack, TextInput } from '../../ui';
import { confirmAction } from '../../ui/confirm';
import { formatBytes } from '../files/api';
import { PathPicker } from '../files/PathPicker';

type Backup = Schemas['Backup'];
type Job = Schemas['BackupJob'];
type Sections = Schemas['BackupSections-Output'];
type SectionName = keyof Sections;

const SECTIONS: { name: SectionName; label: string; hint: string }[] = [
  { name: 'graph', label: 'Graph', hint: 'agents, groups, channels, settings and shared files' },
  {
    name: 'chats',
    label: 'Chats',
    hint: 'session ids only: agents continue their conversation as long as their session files are still on this machine',
  },
  { name: 'messages', label: 'Prior messages', hint: 'the visible history: transcripts, messages and attachments' },
  { name: 'workspaces', label: 'Workspaces', hint: 'every file of every agent, and the repositories; can be large' },
];
const DEFAULTS: Sections = { graph: true, chats: true, messages: false, workspaces: false };
const POLL_MS = 1000;

function SectionChoice({
  value,
  available,
  onChange,
}: {
  value: Sections;
  available?: Sections;
  onChange: (value: Sections) => void;
}) {
  return (
    <div>
      {SECTIONS.filter((s) => !available || available[s.name]).map(({ name, label, hint }) => (
        <Checkbox
          key={name}
          label={
            <>
              {label} <span className="ad-muted">({hint})</span>
            </>
          }
          checked={value[name]}
          onChange={(on) => onChange({ ...value, [name]: on })}
        />
      ))}
    </div>
  );
}

const none = (sections: Sections) => !SECTIONS.some((s) => sections[s.name]);

function JobStatus({ job }: { job: Job }) {
  if (job.state === 'running')
    return (
      <div role="status">
        <Spinner /> {job.action === 'export' ? 'Saving' : 'Restoring'}: {job.step || 'starting'}
        {job.bytes > 0 && ` (${formatBytes(job.bytes)})`}
      </div>
    );
  return (
    <div role="status" style={{ overflowWrap: 'anywhere' }}>
      {job.state === 'failed' ? (
        <ErrorText error={`${job.action === 'export' ? 'The backup' : 'The restore'} failed: ${job.error}`} />
      ) : (
        <div>{job.action === 'export' ? `Saved to ${job.path}` : `Restored from ${job.path}`}</div>
      )}
      {job.warnings.map((warning) => (
        <div key={warning} className="ad-muted">
          {warning}
        </div>
      ))}
      {job.safety_backup && <div className="ad-muted">The state before it is in {job.safety_backup}</div>}
    </div>
  );
}

export function BackupSection({ projectId, reload = () => window.location.reload() }: {
  projectId?: string;
  reload?: () => void;
}) {
  const project = projectId ?? null;
  const [folder, setFolder] = useState('');
  const [defaultFolder, setDefaultFolder] = useState('');
  const [backups, setBackups] = useState<Backup[]>([]);
  const [sections, setSections] = useState<Sections>(DEFAULTS);
  const [chosen, setChosen] = useState<Backup | null>(null);
  const [restore, setRestore] = useState<Sections>(DEFAULTS);
  const [picking, setPicking] = useState<'folder' | 'file' | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState<unknown>(null);
  const restoring = useRef(false);

  const load = useCallback(async () => {
    const list = await unwrap(api.GET('/api/backups'));
    setDefaultFolder(list.folder);
    setBackups(list.backups.filter((b) => !projectId || b.projects.some((p) => p.id === projectId)));
  }, [projectId]);

  useEffect(() => {
    load().catch(setError);
    // A job started before the settings were opened; a finished one is old news.
    unwrap(api.GET('/api/backups/job')).then((j) => j?.state === 'running' && setJob(j), () => undefined);
  }, [load]);

  const running = job?.state === 'running';
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => {
      unwrap(api.GET('/api/backups/job')).then((next) => {
        setJob(next);
        if (next?.state === 'running') return;
        load().catch(setError);
        // Everything the page holds may have changed.
        if (next?.state === 'done' && restoring.current) reload();
      }, () => undefined);
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [running, load, reload]);

  const attempt = async (action: () => Promise<void>) => {
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(err);
    }
  };

  const save = () =>
    attempt(async () => {
      restoring.current = false;
      setJob(await unwrap(api.POST('/api/backups/export', { body: { project, folder: folder.trim() || null, sections } })));
    });

  const choose = (path: string) =>
    attempt(async () => {
      const backup = await unwrap(api.POST('/api/backups/inspect', { body: { path } }));
      if (projectId && !backup.projects.some((p) => p.id === projectId))
        throw new Error('This backup does not hold the project. Restore it from the dashboard settings.');
      setChosen(backup);
      setRestore(backup.sections);
    });

  const start = (backup: Backup) =>
    attempt(async () => {
      const affected = backup.projects.filter((p) => !projectId || p.id === projectId);
      const replaced = affected.filter((p) => p.exists).map((p) => p.name);
      const added = affected.filter((p) => !p.exists).map((p) => p.name);
      const body = [
        replaced.length && `Replaces in ${replaced.join(', ')}: ${SECTIONS.filter((s) => restore[s.name]).map((s) => s.label.toLowerCase()).join(', ')}. Running agents there are stopped.`,
        added.length && `Adds ${added.join(', ')}.`,
        replaced.length && restore.graph && 'Agents that are not in the backup disappear.',
        replaced.length && restore.workspaces && 'Files changed since the backup are replaced by the saved ones.',
        'The current state is saved to an automatic backup first.',
      ].filter(Boolean).join(' ');
      const ok = await confirmAction({ title: `Restore ${backup.name}?`, body, confirmLabel: 'Restore', danger: true });
      if (!ok) return;
      restoring.current = true;
      setJob(await unwrap(api.POST('/api/backups/import', { body: { path: backup.path, project, sections: restore } })));
    });

  const remove = (backup: Backup) =>
    attempt(async () => {
      const ok = await confirmAction({
        title: `Delete ${backup.name}?`,
        body: 'The backup file is deleted for good.',
        confirmLabel: 'Delete backup',
        danger: true,
      });
      if (!ok) return;
      await unwrap(api.DELETE('/api/backups/{name}', { params: { path: { name: backup.name } } }));
      if (chosen?.path === backup.path) setChosen(null);
      await load();
    });

  return (
    <Section title="Backup">
      <Stack gap={2}>
        <span className="ad-muted">
          {projectId
            ? 'Saves all nodes of this project to one compressed file.'
            : 'Saves every project, the dashboard settings, skills and presets to one compressed file.'}{' '}
          Sign-ins and API keys are never included.
        </span>
        <SectionChoice value={sections} onChange={setSections} />
        <Field label="Export to" hint="A folder on this machine">
          {(id) => (
            <div className="ad-row">
              <TextInput id={id} value={folder} placeholder={defaultFolder} onChange={(e) => setFolder(e.target.value)} />
              <Button size="sm" onClick={() => setPicking(picking === 'folder' ? null : 'folder')}>
                Browse
              </Button>
              <Button size="sm" variant="primary" disabled={running || none(sections)} onClick={() => void save()}>
                Export
              </Button>
            </div>
          )}
        </Field>
        {picking === 'folder' && (
          <PathPicker
            onCancel={() => setPicking(null)}
            onPick={(source) => {
              setPicking(null);
              setFolder(source.path);
            }}
          />
        )}
        <Field label="Import from">
          {() => (
            <div>
              {backups.map((backup) => (
                <div key={backup.path} className="ad-row">
                  <Button size="sm" variant="ghost" title={backup.path} onClick={() => void choose(backup.path)}>
                    {new Date(backup.created_at).toLocaleString()}
                    {backup.kind === 'all' ? ', all projects' : `, ${backup.projects[0]?.name ?? 'project'}`}
                    {backup.automatic && ', before a restore'} ({formatBytes(backup.size)})
                  </Button>
                  <Button size="sm" variant="ghost" aria-label={`Delete ${backup.name}`} disabled={running} onClick={() => void remove(backup)}>
                    ✕
                  </Button>
                </div>
              ))}
              <Button size="sm" onClick={() => setPicking(picking === 'file' ? null : 'file')}>
                Choose a file…
              </Button>
            </div>
          )}
        </Field>
        {picking === 'file' && (
          <PathPicker
            onCancel={() => setPicking(null)}
            onPick={(source) => {
              setPicking(null);
              void choose(source.path);
            }}
          />
        )}
        {chosen && (
          <div data-testid="backup-chosen">
            <div>
              {chosen.name}: {chosen.projects.map((p) => p.name).join(', ')}
            </div>
            <SectionChoice value={restore} available={chosen.sections} onChange={setRestore} />
            <div className="ad-row">
              <Button size="sm" variant="danger" disabled={running || none(restore)} onClick={() => void start(chosen)}>
                Restore
              </Button>
              <Button size="sm" onClick={() => setChosen(null)}>
                Cancel
              </Button>
            </div>
          </div>
        )}
        {job && <JobStatus job={job} />}
        <ErrorText error={error} />
      </Stack>
    </Section>
  );
}
