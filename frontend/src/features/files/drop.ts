/**
 * Turning a desktop drop into files with relative paths. Folders are read through the
 * FileSystemEntry API (`webkitGetAsEntry`), which must be called while the drop event runs;
 * the entries themselves stay readable afterwards.
 */
import type { DroppedFile } from './api';

/** Minimal shapes of the FileSystemEntry API, so tests can supply fakes. */
export interface EntryLike {
  name: string;
  isFile: boolean;
  isDirectory: boolean;
  file?: (ok: (file: File) => void, fail: (err: unknown) => void) => void;
  createReader?: () => { readEntries: (ok: (entries: EntryLike[]) => void, fail: (err: unknown) => void) => void };
}

/** Grab entries synchronously inside the drop handler. Returns null when unsupported. */
export function entriesOf(dt: DataTransfer): EntryLike[] | null {
  const items = Array.from(dt.items ?? []);
  if (!items.length || typeof items[0].webkitGetAsEntry !== 'function') return null;
  const entries = items
    .filter((i) => i.kind === 'file')
    .map((i) => i.webkitGetAsEntry() as unknown as EntryLike | null)
    .filter((e): e is EntryLike => e !== null);
  return entries.length ? entries : null;
}

function readFile(entry: EntryLike): Promise<File> {
  return new Promise((resolve, reject) => entry.file!(resolve, reject));
}

async function readAll(entry: EntryLike): Promise<EntryLike[]> {
  const reader = entry.createReader!();
  const all: EntryLike[] = [];
  // readEntries returns batches (about 100 in Chrome) until an empty batch.
  for (;;) {
    const batch = await new Promise<EntryLike[]>((resolve, reject) => reader.readEntries(resolve, reject));
    if (!batch.length) return all;
    all.push(...batch);
  }
}

export async function collectEntries(entries: EntryLike[], limit = 10000): Promise<DroppedFile[]> {
  const out: DroppedFile[] = [];
  async function walk(entry: EntryLike, prefix: string) {
    if (out.length > limit) throw new Error(`more than ${limit} files dropped`);
    const path = prefix ? `${prefix}/${entry.name}` : entry.name;
    if (entry.isFile) {
      out.push({ file: await readFile(entry), path });
    } else if (entry.isDirectory) {
      for (const child of await readAll(entry)) await walk(child, path);
    }
  }
  for (const entry of entries) await walk(entry, '');
  return out;
}

/** Fallback without entries: plain files (folders cannot be read this way). */
export function plainFiles(files: File[]): DroppedFile[] {
  return files.map((file) => ({
    file,
    path: (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name,
  }));
}

/** Top-level items of a drop, for the summary shown before uploading. */
export function summarize(files: DroppedFile[]): { name: string; files: number; bytes: number; folder: boolean }[] {
  const groups = new Map<string, { name: string; files: number; bytes: number; folder: boolean }>();
  for (const { file, path } of files) {
    const [top, ...rest] = path.split('/');
    const g = groups.get(top) ?? { name: top, files: 0, bytes: 0, folder: false };
    g.files += 1;
    g.bytes += file.size;
    g.folder = g.folder || rest.length > 0;
    groups.set(top, g);
  }
  return [...groups.values()];
}
