/**
 * The `embed` view (PLAN.md 11.1): opened by the canvas when desktop files are dropped on a node,
 * with params `{node, files, entries}` (File objects and FileSystemEntries, passed as-is).
 */
import { useEffect, useState } from 'react';
import type { ViewParams } from '../../app/store';
import { useDashboard } from '../../app/store';
import { EmptyState, ErrorText, Spinner, Stack } from '../../ui';
import type { DroppedFile } from './api';
import { collectEntries, plainFiles, type EntryLike } from './drop';
import { UploadEmbedFlow } from './EmbedFlow';
import { targetOf } from './FilesTab';

export function EmbedView({ params, close }: { params: ViewParams; close: () => void }) {
  const node = useDashboard((s) => (params.node ? s.nodes[params.node] : undefined));
  const [files, setFiles] = useState<DroppedFile[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const rawFiles = params.files as unknown as File[] | undefined;
  const rawEntries = params.entries as unknown as EntryLike[] | undefined;

  useEffect(() => {
    let live = true;
    const run = rawEntries?.length ? collectEntries(rawEntries) : Promise.resolve(plainFiles(rawFiles ?? []));
    run.then((f) => live && setFiles(f)).catch((e: unknown) => live && setError(e));
    return () => {
      live = false;
    };
  }, [rawFiles, rawEntries]);

  return (
    // The shell already draws the drawer (title "Copy files and folders in", one close button).
    <Stack gap={2}>
      {node && (
        <p className="ad-muted">
          Into <strong>{node.name}</strong>
        </p>
      )}
      {!node && <EmptyState>The node no longer exists.</EmptyState>}
      <ErrorText error={error} />
      {node && files === null && !error && <Spinner />}
      {node && files && <UploadEmbedFlow target={targetOf(node)} files={files} onDone={close} onCancel={close} />}
    </Stack>
  );
}
