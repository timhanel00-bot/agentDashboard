/** Inspector tab "Copied in": drop zone, host path picker and the list of embeds of a node. */
import { useCallback, useEffect, useState, type DragEvent } from 'react';
import type { GraphNode } from '../../api/types';
import { useDashboard, useServerEvent } from '../../app/store';
import { Badge, Button, Checkbox, confirmAction, EmptyState, ErrorText, Row, Section, Stack } from '../../ui';
import { formatBytes, listEmbeds, patchEmbed, removeEmbed, retryEmbeds, type AgentEmbed, type DroppedFile, type Embed } from './api';
import { collectEntries, entriesOf, plainFiles } from './drop';
import { HostEmbedFlow, UploadEmbedFlow, type EmbedTarget, type HostSource } from './EmbedFlow';
import { PathPicker } from './PathPicker';

type Step = { kind: 'idle' } | { kind: 'picking' } | { kind: 'host'; source: HostSource } | { kind: 'drop'; files: DroppedFile[] };

export function targetOf(node: GraphNode): EmbedTarget {
  return { id: node.id, kind: node.kind, name: node.name };
}

export function FilesTab({ node }: { node: GraphNode }) {
  const target = targetOf(node);
  const [embeds, setEmbeds] = useState<(Embed | AgentEmbed)[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [step, setStep] = useState<Step>({ kind: 'idle' });
  const [over, setOver] = useState(false);

  const load = useCallback(() => {
    listEmbeds(node.id, node.kind)
      .then((items) => {
        setEmbeds(items);
        setError(null);
      })
      .catch(setError);
  }, [node.id, node.kind]);

  useEffect(load, [load]);
  useServerEvent('embed', load);

  async function onDrop(e: DragEvent) {
    e.preventDefault();
    setOver(false);
    const entries = entriesOf(e.dataTransfer);
    const plain = Array.from(e.dataTransfer.files);
    try {
      const files = entries ? await collectEntries(entries) : plainFiles(plain);
      if (files.length) setStep({ kind: 'drop', files });
    } catch (err) {
      setError(err);
    }
  }

  const done = () => {
    setStep({ kind: 'idle' });
    load();
  };

  return (
    <Stack gap={3}>
      <div
        className={`ad-dropzone${over ? ' ad-dropzone--over' : ''}`}
        onDragOver={(e) => {
          if (!e.dataTransfer.types.includes('Files')) return;
          e.preventDefault();
          e.dataTransfer.dropEffect = 'copy';
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={onDrop}
      >
        <div>
          Drop files or folders here to copy them into {node.kind === 'group' ? 'every member' : 'this agent'}. Each agent gets
          its own copy and may change it; the original on the host stays as it is.
        </div>
        <Button size="sm" onClick={() => setStep({ kind: 'picking' })}>
          Choose a host path…
        </Button>
      </div>
      {node.kind === 'group' && (
        <div className="ad-embed-flow__muted">What is copied into a group reaches every member, including agents that join later.</div>
      )}
      {step.kind === 'picking' && (
        <PathPicker onPick={(source) => setStep({ kind: 'host', source })} onCancel={() => setStep({ kind: 'idle' })} />
      )}
      {step.kind === 'host' && (
        <HostEmbedFlow target={target} source={step.source} onDone={done} onCancel={() => setStep({ kind: 'idle' })} />
      )}
      {step.kind === 'drop' && (
        <UploadEmbedFlow target={target} files={step.files} onDone={done} onCancel={() => setStep({ kind: 'idle' })} />
      )}
      <ErrorText error={error} />
      <EmbedList node={node} embeds={embeds} onChange={load} />
    </Stack>
  );
}

function statusOf(embed: Embed | AgentEmbed): { tone: 'success' | 'warning' | 'danger'; text: string } {
  const ps = embed.placements;
  const failed = ps.filter((p) => p.status === 'failed').length;
  const pending = ps.filter((p) => p.status === 'pending').length;
  if (failed) return { tone: 'danger', text: ps.length > 1 ? `${failed} of ${ps.length} failed` : 'failed' };
  if (pending) return { tone: 'warning', text: ps.length > 1 ? `${pending} of ${ps.length} pending` : 'pending' };
  return { tone: 'success', text: ps.length > 1 ? `placed in ${ps.length}` : ps.length ? 'placed' : 'no members' };
}

function EmbedList({
  node,
  embeds,
  onChange,
}: {
  node: GraphNode;
  embeds: (Embed | AgentEmbed)[] | null;
  onChange: () => void;
}) {
  const nodes = useDashboard((s) => s.nodes);
  const [error, setError] = useState<unknown>(null);
  if (embeds === null) return null;
  if (!embeds.length) return <EmptyState>Nothing copied in yet.</EmptyState>;
  const nameOf = (id: string) => nodes[id]?.name ?? id;

  async function remove(embed: Embed | AgentEmbed) {
    const body =
      embed.mode === 'link'
        ? 'The link is removed; the original files on the host stay untouched.'
        : 'The copy is deleted from the workspace of every agent it was placed in.';
    if (!(await confirmAction({ title: `Remove ${embed.name}?`, body, confirmLabel: 'Remove', danger: true }))) return;
    try {
      await removeEmbed(embed.target, embed.target_kind, embed.id);
      setError(null);
    } catch (e) {
      setError(e);
    }
    onChange();
  }

  const anyStuck = embeds.some((e) => e.placements.some((p) => p.status !== 'placed'));
  return (
    <Section
      title={node.kind === 'group' ? 'Copied into every member' : 'Copied into this agent'}
      actions={
        node.kind === 'agent' && anyStuck ? (
          <Button size="sm" onClick={() => retryEmbeds(node.id).then(onChange, setError)}>
            Retry
          </Button>
        ) : undefined
      }
    >
      <ErrorText error={error} />
      <ul className="ad-embed-list">
        {embeds.map((e) => {
          const status = statusOf(e);
          const inherited = 'inherited_from' in e ? e.inherited_from : null;
          const details = e.placements.map((p) => p.detail).filter(Boolean);
          return (
            <li key={e.id} className="ad-embed-list__item">
              <Row>
                <strong>{e.name}</strong>
                <Badge tone="accent">{e.mode}</Badge>
                {e.mode === 'link' && <Badge>read-only</Badge>}
                <Badge tone={status.tone}>{status.text}</Badge>
                {inherited && <Badge title={`Copied into the group ${nameOf(inherited)}`}>from {nameOf(inherited)}</Badge>}
                {e.from_preset && <Badge title="Given by the agent's preset">from preset</Badge>}
                {e.fresh && <Badge title="The host path is read anew for each agent it is placed into">read anew</Badge>}
                <span className="ad-spacer" />
                {!inherited && !e.from_preset && (
                  <Checkbox
                    label="Setup"
                    checked={e.setup}
                    onChange={(on) => void patchEmbed(e.id, { setup: on }).then(onChange, setError)}
                  />
                )}
                {inherited ? (
                  <Button
                    size="sm"
                    variant="ghost"
                    title={`What is copied into a group reaches every member: remove it in ${nameOf(inherited)}, or move this agent out of the group`}
                    onClick={() => useDashboard.getState().select(inherited)}
                  >
                    Remove in {nameOf(inherited)}…
                  </Button>
                ) : (
                  <Button size="sm" variant="ghost" aria-label={`Remove ${e.name}`} onClick={() => remove(e)}>
                    Remove
                  </Button>
                )}
              </Row>
              <div className="ad-embed-flow__muted">
                {e.source_kind === 'upload' ? 'uploaded' : e.source}
                {e.bytes > 0 && ` · ${e.files} files, ${formatBytes(e.bytes)}`}
                {e.destination && ` → ${e.destination}`}
                {e.run && ` · then runs ${e.run}`}
              </div>
              {e.placements.length === 1 && e.placements[0].target_path && (
                <div className="ad-embed-flow__muted">→ {e.placements[0].target_path}</div>
              )}
              {details.map((d, i) => (
                <div key={i} className="ad-embed-flow__muted">
                  {d}
                </div>
              ))}
              {e.skipped.length > 0 && (
                <div className="ad-embed-flow__muted">Skipped (not regular files): {e.skipped.join(', ')}</div>
              )}
            </li>
          );
        })}
      </ul>
    </Section>
  );
}
