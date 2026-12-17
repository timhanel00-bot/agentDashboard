/**
 * Confirm-and-embed step shared by the Copied in tab and the `embed` view. For a host path the user
 * picks copy, link or clone; every consequence the backend reports for a link (PLAN.md 9.5) must
 * be ticked before the button enables. Dropped desktop files are uploaded and then copied.
 */
import { useEffect, useState } from 'react';
import { Badge, Button, Checkbox, ErrorText, Field, Row, Select, Spinner, Stack } from '../../ui';
import {
  createEmbed,
  formatBytes,
  previewEmbed,
  uploadFiles,
  type Consequence,
  type DroppedFile,
  type EmbedMode,
  type EmbedPreview,
} from './api';
import { summarize } from './drop';
import { NO_SETUP_OPTIONS, SetupOptions, type SetupValue } from './SetupOptions';

export interface EmbedTarget {
  id: string;
  kind: 'agent' | 'group';
  name: string;
}

export type HostSource = { kind: 'path' | 'repo'; path: string; isDir: boolean };

const MODE_LABEL: Record<EmbedMode, string> = {
  copy: 'Copy (the agent\'s own snapshot, it may change it)',
  link: 'Link (read-only: the host path itself, no copy)',
  clone: 'Clone (the agent\'s own git clone, --no-hardlinks)',
};

export function targetText(target: EmbedTarget): string {
  return target.kind === 'group'
    ? `every agent in group ${target.name}, including agents that join later`
    : `agent ${target.name}`;
}

export function HostEmbedFlow({
  target,
  source,
  onDone,
  onCancel,
}: {
  target: EmbedTarget;
  source: HostSource;
  onDone: () => void;
  onCancel: () => void;
}) {
  const modes: EmbedMode[] = source.kind === 'repo' ? ['clone', 'link', 'copy'] : ['copy', 'link'];
  const [mode, setMode] = useState<EmbedMode>(modes[0]);
  const [options, setOptions] = useState<SetupValue>(NO_SETUP_OPTIONS);
  const [preview, setPreview] = useState<EmbedPreview | null>(null);
  const [ticked, setTicked] = useState<Record<string, boolean>>({});
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    setPreview(null);
    setTicked({});
    previewEmbed(target.id, { source_kind: source.kind, source: source.path, mode })
      .then((p) => live && setPreview(p))
      .catch((e: unknown) => live && setError(e));
    return () => {
      live = false;
    };
  }, [target.id, source.kind, source.path, mode]);

  const required = (preview?.consequences ?? []).filter((c) => c.confirm);
  const ready = preview !== null && required.every((c) => ticked[c.id]);

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      await createEmbed(target.id, target.kind, {
        source_kind: source.kind,
        source: source.path,
        mode,
        confirm: required.map((c) => c.id),
        ...(mode === 'link'
          ? { setup: options.setup }
          : { destination: options.destination.trim() || null, run: options.run, fresh: options.fresh, setup: options.setup }),
      });
      onDone();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="ad-embed-flow">
      <Stack gap={2}>
        <div>
          <strong>{source.path}</strong> {source.kind === 'repo' && <Badge tone="accent">git repository</Badge>}
        </div>
        <div className="ad-embed-flow__muted">Into {targetText(target)}.</div>
        <Field label="How">
          {(id) => (
            <Select
              id={id}
              value={mode}
              onChange={(e) => setMode(e.target.value as EmbedMode)}
              options={modes.map((m) => ({ value: m, label: MODE_LABEL[m] }))}
            />
          )}
        </Field>
        {mode === 'link' && (
          <div className="ad-embed-flow__muted">A link is read-only: the agent sees the original on the host but cannot change it.</div>
        )}
        {mode !== 'link' && (
          <div className="ad-embed-flow__muted">
            The agent gets its own copy and may change it; the original stays as it is. By default it lands under <code>embedded/</code> in its workspace, kept out of git.
          </div>
        )}
        {mode === 'link' ? (
          <SetupOptions value={options} onChange={setOptions} fresh={false} setup />
        ) : (
          <SetupOptions value={options} onChange={setOptions} />
        )}
        {preview === null && !error && <Spinner />}
        <ConsequenceList items={preview?.consequences ?? []} ticked={ticked} onTick={setTicked} />
        <ErrorText error={error} />
        <Row>
          <Button variant="primary" disabled={!ready || busy} onClick={submit}>
            {busy ? 'Working…' : mode === 'link' ? 'Link read-only' : mode === 'clone' ? 'Clone in' : 'Copy in'}
          </Button>
          <Button variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
        </Row>
      </Stack>
    </div>
  );
}

export function ConsequenceList({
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
    <div className="ad-embed-flow__warning" role="alert">
      <strong>Before you confirm</strong>
      {items.map((c) => (
        <div key={c.id} className="ad-embed-flow__consequence">
          <p>{c.text}</p>
          {c.confirm && (
            <Checkbox
              label="I understand"
              checked={Boolean(ticked[c.id])}
              onChange={(v) => onTick({ ...ticked, [c.id]: v })}
            />
          )}
        </div>
      ))}
    </div>
  );
}

export function UploadEmbedFlow({
  target,
  files,
  onDone,
  onCancel,
}: {
  target: EmbedTarget;
  files: DroppedFile[];
  onDone: () => void;
  onCancel: () => void;
}) {
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [options, setOptions] = useState<SetupValue>(NO_SETUP_OPTIONS);
  const items = summarize(files);
  const total = files.reduce((n, f) => n + f.file.size, 0);

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      const uploads = await uploadFiles(files);
      for (const upload of uploads) {
        await createEmbed(target.id, target.kind, {
          source_kind: 'upload', source: upload.id, mode: 'copy',
          destination: options.destination.trim() || null, run: options.run, setup: options.setup,
        });
      }
      onDone();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="ad-embed-flow">
      <Stack gap={2}>
        <div className="ad-embed-flow__muted">
          Copy into {targetText(target)}. Dropped files are uploaded, so this is always a copy.
        </div>
        <ul className="ad-embed-flow__items">
          {items.map((i) => (
            <li key={i.name}>
              {i.folder ? '📁' : '📄'} {i.name}{' '}
              <span className="ad-embed-flow__muted">
                {i.folder ? `${i.files} files, ` : ''}
                {formatBytes(i.bytes)}
              </span>
            </li>
          ))}
        </ul>
        <div className="ad-embed-flow__muted">
          {files.length} file(s), {formatBytes(total)} in total. Limits: 1 GiB per drop, 512 MiB per file, 5000
          files. Uploaded files are stored without execute permission and never run by the dashboard.
        </div>
        <SetupOptions value={options} onChange={setOptions} fresh={false} />
        <ErrorText error={error} />
        <Row>
          <Button variant="primary" disabled={busy || !files.length} onClick={submit}>
            {busy ? 'Uploading…' : 'Upload and copy in'}
          </Button>
          <Button variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
        </Row>
      </Stack>
    </div>
  );
}
