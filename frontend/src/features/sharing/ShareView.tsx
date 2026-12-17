/**
 * The `share` view (PLAN.md 11.7): opened by a drop on the canvas or a card, by a bundle click
 * in the palette, or from the Read-only shares view. Params: `level`, `target`, and one of `bundle` (id),
 * `path` (a host path) or `files`/`entries` (a desktop drop, passed as objects).
 *
 * A browser never tells a web page where a dropped file lives on disk, so a desktop drop offers
 * two honest choices: link the original by its path (pasted or picked), or upload a copy.
 */
import { useEffect, useMemo, useState } from 'react';
import type { GraphNode } from '../../api/types';
import type { ViewParams } from '../../app/store';
import { useDashboard } from '../../app/store';
import { Badge, Button, Checkbox, ErrorText, Field, Row, Select, Spinner, Stack, TextInput } from '../../ui';
import { uploadFiles, type DroppedFile } from '../files/api';
import { collectEntries, plainFiles, summarize, type EntryLike } from '../files/drop';
import { PathPicker } from '../files/PathPicker';
import {
  consequencesOf,
  formatBytes,
  LEVEL_LABEL,
  MODE_LABEL,
  normalizePath,
  sharingApi,
  useSharing,
  type Consequence,
  type Level,
  type ShareMode,
  type SharePreview,
} from './api';

export interface Where {
  level: Level;
  target: string;
}

/** Who sees something shared at a level, in words. */
export function whoText(where: Where, nodes: Record<string, GraphNode>, projectName: string): string {
  switch (where.level) {
    case 'shared':
      return 'every agent in every project';
    case 'project':
      return `every agent of project ${projectName}`;
    case 'group':
      return `every agent in group ${nodes[where.target]?.name ?? where.target}, also in subgroups and later members`;
    default:
      return `agent ${nodes[where.target]?.name ?? where.target}`;
  }
}

/** The levels offered for a drop target: its own, then the project and every project. */
export function levelChoices(start: Where, projectId: string | null): Where[] {
  const out: Where[] = [start];
  if (start.level !== 'project' && start.level !== 'shared' && projectId) out.push({ level: 'project', target: projectId });
  if (start.level !== 'shared') out.push({ level: 'shared', target: '' });
  return out;
}

function useProjectName(): string {
  return useDashboard((s) => s.projects.find((p) => p.id === s.projectId)?.name ?? 'this project');
}

export function LevelPicker({ start, value, onChange }: { start: Where; value: Where; onChange: (w: Where) => void }) {
  const projectId = useDashboard((s) => s.projectId);
  const nodes = useDashboard((s) => s.nodes) as Record<string, GraphNode>;
  const projectName = useProjectName();
  const choices = levelChoices(start, projectId);
  return (
    <Field label="Share with">
      {(id) => (
        <Select
          id={id}
          value={`${value.level}:${value.target}`}
          onChange={(e) => {
            const found = choices.find((c) => `${c.level}:${c.target}` === e.target.value);
            if (found) onChange(found);
          }}
          options={choices.map((c) => ({
            value: `${c.level}:${c.target}`,
            label: `${LEVEL_LABEL[c.level]} level: ${whoText(c, nodes, projectName)}`,
          }))}
        />
      )}
    </Field>
  );
}

export function ConsequenceTicks({
  items,
  ticked,
  onTick,
}: {
  items: Consequence[];
  ticked: Record<string, boolean>;
  onTick: (t: Record<string, boolean>) => void;
}) {
  if (!items.length) return null;
  return (
    <div className="sh-warning" role="alert">
      <strong>Before you confirm</strong>
      {items.map((c) => (
        <div key={c.id}>
          <p>{c.text}</p>
          {c.confirm && (
            <Checkbox label="I understand" checked={Boolean(ticked[c.id])} onChange={(v) => onTick({ ...ticked, [c.id]: v })} />
          )}
        </div>
      ))}
    </div>
  );
}

/** Share one host path: how (mirror, mount, copy), under which name; shows what will happen. */
export function PathShareFlow({ where, path, onDone }: { where: Where; path: string; onDone: () => void }) {
  const [mode, setMode] = useState<ShareMode>('mirror');
  const [name, setName] = useState('');
  const [preview, setPreview] = useState<SharePreview | null>(null);
  const [ticked, setTicked] = useState<Record<string, boolean>>({});
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    setPreview(null);
    setError(null);
    const timer = setTimeout(() => {
      sharingApi
        .preview({ level: where.level, target: where.target, source: path, mode, name: name.trim() || null })
        .then((p) => live && setPreview(p))
        .catch((e: unknown) => live && setError(e));
    }, 150);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [where.level, where.target, path, mode, name]);

  const required = (preview?.consequences ?? []).filter((c) => c.confirm);
  const ready = preview !== null && required.every((c) => ticked[c.id]);

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      await sharingApi.create({
        level: where.level,
        target: where.target,
        source: path,
        mode,
        name: name.trim() || null,
        confirm: required.map((c) => c.id),
      });
      void useSharing.getState().load();
      onDone();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  const est = preview?.estimate;
  return (
    <Stack gap={2}>
      <div>
        <strong className="sh-path">{preview?.source ?? path}</strong> {preview?.is_dir && <Badge>folder</Badge>}
      </div>
      <Field label="How">
        {(id) => (
          <Select
            id={id}
            value={mode}
            onChange={(e) => setMode(e.target.value as ShareMode)}
            options={(['mirror', 'mount', 'copy'] as ShareMode[]).map((m) => ({ value: m, label: MODE_LABEL[m] }))}
          />
        )}
      </Field>
      <Field label="Name for the agents">
        {(id) => (
          <TextInput id={id} placeholder={preview?.name ?? ''} value={name} onChange={(e) => setName(e.target.value)} />
        )}
      </Field>
      {preview === null && !error && <Spinner />}
      {preview && (
        <div className="sh-summary" data-testid="share-summary">
          <p>{preview.summary}</p>
          {est && (
            <p className="sh-muted">
              {est.files} file(s), {formatBytes(est.bytes)}
              {est.truncated ? ' (stopped counting at the limit)' : ''}.{' '}
              {mode === 'mirror' &&
                (est.copy_files
                  ? `${est.copy_files} file(s), ${formatBytes(est.copy_bytes)}, will be copied instead of hard-linked (${est.copy_reasons.join(', ')}).`
                  : 'All hard-linked: no extra disk.')}
            </p>
          )}
          <p className="sh-muted">
            Agents find it at <code>{preview.agent_path}</code>.
          </p>
        </div>
      )}
      <ConsequenceTicks items={preview?.consequences ?? []} ticked={ticked} onTick={setTicked} />
      <ErrorText error={error} />
      <Row>
        <Button variant="primary" disabled={!ready || busy} onClick={() => void submit()}>
          {busy ? 'Sharing…' : 'Share'}
        </Button>
      </Row>
    </Stack>
  );
}

/** Apply a bundle at a level; asks for confirmations the backend reports (mounts). */
export function BundleApplyFlow({ where, bundleId, onDone }: { where: Where; bundleId: string; onDone: () => void }) {
  const bundle = useSharing((s) => s.bundles.find((b) => b.id === bundleId));
  const [asked, setAsked] = useState<Consequence[]>([]);
  const [ticked, setTicked] = useState<Record<string, boolean>>({});
  const [errors, setErrors] = useState<string[]>([]);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      const result = await sharingApi.applyBundle(
        bundleId,
        where.level,
        where.target,
        asked.filter((c) => ticked[c.id]).map((c) => c.id),
      );
      void useSharing.getState().load();
      setErrors(result.errors);
      if (!result.errors.length) onDone();
      else setDone(true);
    } catch (e) {
      const items = consequencesOf(e);
      if (items) setAsked(items);
      else setError(e);
    } finally {
      setBusy(false);
    }
  }

  if (!bundle) return <Spinner />;
  const ready = asked.filter((c) => c.confirm).every((c) => ticked[c.id]);
  return (
    <Stack gap={2}>
      <div>
        <strong>{bundle.name}</strong> <span className="sh-muted">{bundle.description}</span>
      </div>
      <ul className="sh-entries">
        {bundle.entries.map((e, i) => (
          <li key={i}>
            <code>{e.path}</code> <Badge>{e.mode === 'copy' ? 'copy' : e.via}</Badge>
            {e.name ? <span className="sh-muted"> as {e.name}</span> : null}
          </li>
        ))}
      </ul>
      <ConsequenceTicks items={asked} ticked={ticked} onTick={setTicked} />
      {errors.length > 0 && (
        <div className="ad-error" role="alert">
          Not shared:
          <ul>
            {errors.map((e) => (
              <li key={e}>{e}</li>
            ))}
          </ul>
        </div>
      )}
      <ErrorText error={error} />
      <Row>
        {done ? (
          <Button onClick={onDone}>Close</Button>
        ) : (
          <Button variant="primary" disabled={busy || !ready} onClick={() => void submit()}>
            {busy ? 'Sharing…' : `Share bundle (${bundle.entries.length} path${bundle.entries.length === 1 ? '' : 's'})`}
          </Button>
        )}
      </Row>
    </Stack>
  );
}

/** Ask for the host path of something the user dropped or wants to link. */
export function HostPathInput({ initial, hint, onSubmit }: { initial?: string; hint?: string; onSubmit: (path: string) => void }) {
  const [text, setText] = useState(initial ?? '');
  const [picking, setPicking] = useState(false);
  if (picking) {
    return (
      <PathPicker
        onPick={(s) => {
          setPicking(false);
          onSubmit(s.path);
        }}
        onCancel={() => setPicking(false)}
      />
    );
  }
  const path = normalizePath(text);
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (path) onSubmit(path);
      }}
    >
      <Stack gap={2}>
        <Field label="Path on this computer">
          {(id) => (
            <TextInput
              id={id}
              autoFocus
              placeholder="/home/you/data or file:///…"
              value={text}
              onChange={(e) => setText(e.target.value)}
            />
          )}
        </Field>
        {hint && <div className="sh-muted">{hint}</div>}
        <Row>
          <Button type="submit" variant="primary" disabled={!path}>
            Continue
          </Button>
          <Button type="button" onClick={() => setPicking(true)}>
            Pick…
          </Button>
        </Row>
      </Stack>
    </form>
  );
}

type DropChoice = 'link' | 'upload';

function DropFlow({ where, files, onDone }: { where: Where; files: DroppedFile[]; onDone: () => void }) {
  const items = summarize(files);
  const [choice, setChoice] = useState<DropChoice>('link');
  const [path, setPath] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const total = files.reduce((n, f) => n + f.file.size, 0);
  const first = items[0]?.name ?? '';

  async function upload() {
    setBusy(true);
    setError(null);
    try {
      for (const u of await uploadFiles(files)) {
        await sharingApi.create({ level: where.level, target: where.target, source_kind: 'upload', source: u.id, mode: 'copy' });
      }
      void useSharing.getState().load();
      onDone();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  if (path) return <PathShareFlow where={where} path={path} onDone={onDone} />;
  return (
    <Stack gap={2}>
      <ul className="sh-entries">
        {items.map((i) => (
          <li key={i.name}>
            {i.folder ? '📁' : '📄'} {i.name}{' '}
            <span className="sh-muted">
              {i.folder ? `${i.files} files, ` : ''}
              {formatBytes(i.bytes)}
            </span>
          </li>
        ))}
      </ul>
      <div role="radiogroup" className="sh-choices">
        <label>
          <input type="radio" name="drop-choice" checked={choice === 'link'} onChange={() => setChoice('link')} /> Link the
          original (live, read-only, no copy)
        </label>
        <label>
          <input type="radio" name="drop-choice" checked={choice === 'upload'} onChange={() => setChoice('upload')} /> Upload a
          copy (frozen; {formatBytes(total)})
        </label>
      </div>
      {choice === 'link' ? (
        <HostPathInput
          hint={`Your browser does not tell the dashboard where "${first}" is on disk. Paste its path: in most file managers select it and press Ctrl+C (or "Copy path"), then paste here. Or pick it.`}
          onSubmit={setPath}
        />
      ) : (
        <>
          <div className="sh-muted">
            The files are uploaded and copied into the shared folder, read-only for the agents. Later changes on your computer
            do not reach them. Limits: 1 GiB per drop, 512 MiB per file, 5000 files.
          </div>
          <ErrorText error={error} />
          <Row>
            <Button variant="primary" disabled={busy} onClick={() => void upload()}>
              {busy ? 'Uploading…' : 'Upload and share'}
            </Button>
          </Row>
        </>
      )}
    </Stack>
  );
}

export function ShareView({ params, close }: { params: ViewParams; close: () => void }) {
  const projectId = useDashboard((s) => s.projectId);
  const nodes = useDashboard((s) => s.nodes) as Record<string, GraphNode>;
  const projectName = useProjectName();
  const start = useMemo<Where>(
    () => ({
      level: (params.level as Level) ?? 'project',
      target: params.target ?? (params.level === 'shared' ? '' : (projectId ?? '')),
    }),
    [params.level, params.target, projectId],
  );
  const [where, setWhere] = useState<Where>(start);
  const [files, setFiles] = useState<DroppedFile[] | null>(null);
  const [path, setPath] = useState<string | null>(params.path ? normalizePath(params.path) : null);
  const [error, setError] = useState<unknown>(null);
  const rawFiles = params.files as unknown as File[] | undefined;
  const rawEntries = params.entries as unknown as EntryLike[] | undefined;
  const loaded = useSharing((s) => s.loaded);

  useEffect(() => setWhere(start), [start]);
  useEffect(() => {
    if (!loaded) void useSharing.getState().load();
  }, [loaded]);
  useEffect(() => {
    if (!rawFiles?.length && !rawEntries?.length) return;
    let live = true;
    const run = rawEntries?.length ? collectEntries(rawEntries) : Promise.resolve(plainFiles(rawFiles ?? []));
    run.then((f) => live && setFiles(f)).catch((e: unknown) => live && setError(e));
    return () => {
      live = false;
    };
  }, [rawFiles, rawEntries]);

  const dropped = Boolean(rawFiles?.length || rawEntries?.length);
  const targetNode = where.level === 'group' || where.level === 'task' ? nodes[where.target] : undefined;

  return (
    <div className="sh-view">
      <Stack gap={3}>
        <LevelPicker start={start} value={where} onChange={setWhere} />
        <div className="sh-muted" data-testid="share-who">
          Visible read-only to {whoText(where, nodes, projectName)}.
        </div>
        <ErrorText error={error} />
        {params.bundle ? (
          <BundleApplyFlow where={where} bundleId={params.bundle} onDone={close} />
        ) : dropped ? (
          files === null ? (
            !error && <Spinner />
          ) : (
            <DropFlow where={where} files={files} onDone={close} />
          )
        ) : path ? (
          <PathShareFlow where={where} path={path} onDone={close} />
        ) : (
          <HostPathInput onSubmit={setPath} />
        )}
        {dropped && targetNode && (
          <div className="sh-muted">
            To put a private copy into {targetNode.name}&apos;s own workspace instead, use the{' '}
            <button
              type="button"
              className="sh-link"
              onClick={() => useDashboard.getState().openView('embed', { node: targetNode.id, files: params.files, entries: params.entries })}
            >
              workspace embed
            </button>
            .
          </div>
        )}
      </Stack>
    </div>
  );
}
