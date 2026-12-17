/**
 * Read-only shares view (PLAN.md 11.7): what is shared where in this project (every project, the project,
 * each group, each agent), with refresh, mirror/mount switch and removal; and the bundles,
 * which are files in ~/.config/agentDashboard/bundles/ that can also be edited here.
 */
import { useEffect, useState } from 'react';
import type { ViewParams } from '../../app/store';
import { useDashboard } from '../../app/store';
import { Badge, Button, confirmAction, EmptyState, ErrorText, Field, Row, Section, Select, Spinner, Stack, TextInput } from '../../ui';
import { PathPicker } from '../files/PathPicker';
import {
  consequencesOf,
  methodText,
  sharingApi,
  useSharing,
  wireSharingEvents,
  type Bundle,
  type BundleBody,
  type BundleEntry,
  type Consequence,
  type Level,
  type Share,
} from './api';
import { ConsequenceTicks } from './ShareView';

const LEVEL_ORDER: Level[] = ['shared', 'project', 'group', 'task'];
const LEVEL_TITLE: Record<Level, string> = {
  shared: 'Every project',
  project: 'This project',
  group: 'Groups',
  task: 'Single agents',
};

function ShareRow({ share }: { share: Share }) {
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [asked, setAsked] = useState<Consequence[] | null>(null);
  const [ticked, setTicked] = useState<Record<string, boolean>>({});

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
      void useSharing.getState().load();
    } catch (e) {
      const items = consequencesOf(e);
      if (items) setAsked(items);
      else setError(e);
    } finally {
      setBusy(false);
    }
  };
  const other = share.mode === 'mirror' ? 'mount' : 'mirror';

  return (
    <li className="sh-row" data-testid={`share-${share.name}`}>
      <Row>
        <strong>{share.name}</strong>
        {share.level !== 'shared' && share.level !== 'project' && <span className="sh-muted">for {share.target_name}</span>}
        <Badge tone={share.mode === 'copy' ? 'neutral' : 'accent'}>{share.mode}</Badge>
        {share.status !== 'ready' && <Badge tone={share.status === 'failed' ? 'danger' : 'warning'}>{share.status}</Badge>}
        {share.bundle && <Badge title="Shared from this bundle">{share.bundle}</Badge>}
        <span className="sh-spacer" />
        {share.mode !== 'copy' && (
          <>
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => void run(() => sharingApi.refresh(share.id))}>
              Refresh now
            </Button>
            <Button
              size="sm"
              variant="ghost"
              disabled={busy}
              title={other === 'mount' ? 'A real read-only mount: fully live, in containers created afterwards' : 'A hard-linked mirror in the shared folder'}
              onClick={() => void run(() => sharingApi.setMode(share.id, other))}
            >
              Use {other}
            </Button>
          </>
        )}
        <Button
          size="sm"
          variant="ghost"
          disabled={busy}
          aria-label={`Stop sharing ${share.name}`}
          onClick={async () => {
            const ok = await confirmAction({
              title: `Stop sharing ${share.name}?`,
              body: 'Agents no longer see it. Your original files are not touched.',
              confirmLabel: 'Stop sharing',
              danger: true,
            });
            if (ok) void run(() => sharingApi.remove(share.id));
          }}
        >
          Remove
        </Button>
      </Row>
      <div className="sh-muted sh-path">{share.source}</div>
      <div className={share.status === 'failed' ? 'ad-error' : 'sh-muted'} data-testid="share-method">
        {methodText(share)}
        {share.refreshed_at && share.mode === 'mirror' ? ` · refreshed ${share.refreshed_at.slice(11, 19)}` : ''}
      </div>
      {share.skipped.length > 0 && <div className="sh-muted">Skipped: {share.skipped.join(', ')}</div>}
      {asked && (
        <Stack gap={1}>
          <ConsequenceTicks items={asked} ticked={ticked} onTick={setTicked} />
          <Row>
            <Button
              size="sm"
              variant="primary"
              disabled={!asked.filter((c) => c.confirm).every((c) => ticked[c.id])}
              onClick={() => {
                const confirm = asked.map((c) => c.id);
                setAsked(null);
                void run(() => sharingApi.setMode(share.id, other, confirm));
              }}
            >
              Confirm
            </Button>
          </Row>
        </Stack>
      )}
      <ErrorText error={error} />
    </li>
  );
}

const emptyEntry = (): BundleEntry => ({ path: '', mode: 'link', via: 'mirror', name: null });

export function BundleEditor({ bundle, onDone }: { bundle: Bundle | null; onDone: () => void }) {
  const [draft, setDraft] = useState<{ name: string; description: string; entries: BundleEntry[] }>(
    bundle
      ? { name: bundle.name, description: bundle.description, entries: [...bundle.entries] }
      : { name: '', description: '', entries: [emptyEntry()] },
  );
  const [picking, setPicking] = useState<number | null>(null);
  const [error, setError] = useState<unknown>(null);
  const setEntry = (i: number, patch: Partial<BundleEntry>) =>
    setDraft((d) => ({ ...d, entries: d.entries.map((e, j) => (j === i ? { ...e, ...patch } : e)) }));

  async function save() {
    setError(null);
    const body: BundleBody = { ...draft, entries: draft.entries.filter((e) => e.path.trim()) };
    try {
      if (bundle) await sharingApi.saveBundle(bundle.id, body);
      else await sharingApi.createBundle(body);
      void useSharing.getState().load();
      onDone();
    } catch (e) {
      setError(e);
    }
  }

  if (picking !== null) {
    return (
      <PathPicker
        onPick={(s) => {
          setEntry(picking, { path: s.path });
          setPicking(null);
        }}
        onCancel={() => setPicking(null)}
      />
    );
  }
  return (
    <Stack gap={2}>
      <Field label="Bundle name">
        {(id) => <TextInput id={id} value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} />}
      </Field>
      <Field label="Description">
        {(id) => (
          <TextInput id={id} value={draft.description} onChange={(e) => setDraft({ ...draft, description: e.target.value })} />
        )}
      </Field>
      {draft.entries.map((entry, i) => (
        <div className="sh-entry" key={i}>
          <TextInput
            aria-label={`Path ${i + 1}`}
            placeholder="/home/you/data"
            value={entry.path}
            onChange={(e) => setEntry(i, { path: e.target.value })}
          />
          <Button size="sm" onClick={() => setPicking(i)}>
            Pick…
          </Button>
          <Select
            aria-label={`Mode ${i + 1}`}
            value={entry.mode === 'copy' ? 'copy' : entry.via}
            onChange={(e) =>
              setEntry(i, e.target.value === 'copy' ? { mode: 'copy' } : { mode: 'link', via: e.target.value as 'mirror' | 'mount' })
            }
            options={[
              { value: 'mirror', label: 'link (mirror)' },
              { value: 'mount', label: 'link (mount)' },
              { value: 'copy', label: 'copy' },
            ]}
          />
          <TextInput
            aria-label={`Name ${i + 1}`}
            placeholder="name (optional)"
            value={entry.name ?? ''}
            onChange={(e) => setEntry(i, { name: e.target.value || null })}
          />
          <Button
            size="sm"
            variant="ghost"
            aria-label={`Remove path ${i + 1}`}
            onClick={() => setDraft((d) => ({ ...d, entries: d.entries.filter((_, j) => j !== i) }))}
          >
            ✕
          </Button>
        </div>
      ))}
      <Row>
        <Button size="sm" onClick={() => setDraft((d) => ({ ...d, entries: [...d.entries, emptyEntry()] }))}>
          Add path
        </Button>
      </Row>
      <ErrorText error={error} />
      <Row>
        <Button variant="primary" disabled={!draft.name.trim()} onClick={() => void save()}>
          Save bundle
        </Button>
        <Button variant="ghost" onClick={onDone}>
          Cancel
        </Button>
      </Row>
    </Stack>
  );
}

function BundleRow({ bundle, onEdit }: { bundle: Bundle; onEdit: () => void }) {
  const projectId = useDashboard((s) => s.projectId);
  const openView = useDashboard((s) => s.openView);
  const [error, setError] = useState<unknown>(null);
  return (
    <li className="sh-row" data-testid={`bundle-${bundle.id}`}>
      <Row>
        <strong>{bundle.name}</strong>
        <span className="sh-muted">{bundle.description}</span>
        <span className="sh-spacer" />
        <Button size="sm" variant="ghost" onClick={() => openView('share', { level: 'project', target: projectId ?? '', bundle: bundle.id })}>
          Share with project…
        </Button>
        <Button size="sm" variant="ghost" onClick={onEdit}>
          Edit
        </Button>
        <Button
          size="sm"
          variant="ghost"
          aria-label={`Delete bundle ${bundle.name}`}
          onClick={async () => {
            const ok = await confirmAction({
              title: `Delete bundle ${bundle.name}?`,
              body: 'Removes its file. What was already shared from it stays shared.',
              confirmLabel: 'Delete',
              danger: true,
            });
            if (!ok) return;
            try {
              await sharingApi.deleteBundle(bundle.id);
              void useSharing.getState().load();
            } catch (e) {
              setError(e);
            }
          }}
        >
          Delete
        </Button>
      </Row>
      <ul className="sh-entries">
        {bundle.entries.map((e, i) => (
          <li key={i}>
            <code>{e.path}</code> <Badge>{e.mode === 'copy' ? 'copy' : e.via}</Badge>
            {e.name ? <span className="sh-muted"> as {e.name}</span> : null}
          </li>
        ))}
      </ul>
      {bundle.errors.map((e) => (
        <div key={e} className="ad-error">
          {e}
        </div>
      ))}
      <div className="sh-muted sh-path">{bundle.file}</div>
      <ErrorText error={error} />
    </li>
  );
}

export function FilesView(_props: { params: ViewParams; close: () => void }) {
  const { shares, bundles, loaded, error, load } = useSharing();
  const projectId = useDashboard((s) => s.projectId);
  const openView = useDashboard((s) => s.openView);
  const [editing, setEditing] = useState<Bundle | 'new' | null>(null);

  useEffect(() => {
    wireSharingEvents();
    void load();
  }, [load]);

  const byLevel = (level: Level) => shares.filter((s) => s.level === level);

  return (
    <div className="sh-view">
      <Stack gap={4}>
        <div>
          <Button size="sm" variant="primary" onClick={() => openView('share', { level: 'project', target: projectId ?? '' })}>
            Share a host path read-only…
          </Button>
        </div>
        <div className="sh-muted">
          Shared files are read-only for agents (in <code>/agentdash/links/</code>); an agent copies what it wants to change
          into its workspace. Drop a path, a bundle or desktop files on the canvas (this level), on a card (that agent or
          group) or inside an open group.
        </div>
        <ErrorText error={error} />
        {!loaded && <Spinner />}
        {LEVEL_ORDER.map((level) => {
          const items = byLevel(level);
          return (
            <Section key={level} title={LEVEL_TITLE[level]}>
              {items.length === 0 ? (
                <EmptyState>Nothing shared at this level.</EmptyState>
              ) : (
                <ul className="sh-list">
                  {items.map((s) => (
                    <ShareRow key={s.id} share={s} />
                  ))}
                </ul>
              )}
            </Section>
          );
        })}
        <Section
          title="Bundles"
          actions={
            <Button size="sm" onClick={() => setEditing('new')}>
              New bundle
            </Button>
          }
        >
          {editing !== null && <BundleEditor bundle={editing === 'new' ? null : editing} onDone={() => setEditing(null)} />}
          {bundles.length === 0 && editing === null && (
            <EmptyState>No bundles yet. A bundle is a named list of host files and folders you share read-only together.</EmptyState>
          )}
          <ul className="sh-list">
            {bundles.map((b) => (
              <BundleRow key={b.id} bundle={b} onEdit={() => setEditing(b)} />
            ))}
          </ul>
        </Section>
      </Stack>
    </div>
  );
}
