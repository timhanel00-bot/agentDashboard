/** Server-side path picker over `GET /api/fs`: only paths the backend's policy allows appear. */
import { useEffect, useState } from 'react';
import { Badge, Button, Checkbox, EmptyState, ErrorText, Row, Spinner, TextInput } from '../../ui';
import { formatBytes, listFs, type FsListing } from './api';
import type { HostSource } from './EmbedFlow';

export function PathPicker({ onPick, onCancel }: { onPick: (s: HostSource) => void; onCancel: () => void }) {
  const [path, setPath] = useState<string | undefined>(undefined);
  const [typed, setTyped] = useState('');
  const [hidden, setHidden] = useState(false);
  const [listing, setListing] = useState<FsListing | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    let live = true;
    setError(null);
    listFs(path, hidden)
      .then((l) => {
        if (!live) return;
        setListing(l);
        setTyped(l.path);
      })
      .catch((e: unknown) => live && setError(e));
    return () => {
      live = false;
    };
  }, [path, hidden]);

  return (
    <div className="ad-picker">
      <Row>
        <Button size="sm" disabled={!listing?.parent} onClick={() => listing?.parent && setPath(listing.parent)}>
          ↑ Up
        </Button>
        <form
          className="ad-picker__path"
          onSubmit={(e) => {
            e.preventDefault();
            setPath(typed);
          }}
        >
          <TextInput aria-label="Path" value={typed} onChange={(e) => setTyped(e.target.value)} />
        </form>
        <Checkbox label="Hidden" checked={hidden} onChange={setHidden} />
      </Row>
      <ErrorText error={error} />
      {!listing && !error && <Spinner />}
      {listing && (
        <>
          <ul className="ad-picker__list" aria-label="Folder contents">
            {listing.entries.length === 0 && <EmptyState>Empty, or nothing here may be shared.</EmptyState>}
            {listing.entries.map((e) => (
              <li key={e.path} className="ad-picker__entry">
                {e.kind === 'dir' ? (
                  <button type="button" className="ad-picker__name" onClick={() => setPath(e.path)}>
                    📁 {e.name}
                  </button>
                ) : (
                  <span className="ad-picker__name">📄 {e.name}</span>
                )}
                {e.symlink && <Badge>link</Badge>}
                {e.is_repo && <Badge tone="accent">git</Badge>}
                {e.size != null && <span className="ad-picker__size">{formatBytes(e.size)}</span>}
                {e.kind !== 'other' && (
                  <Button
                    size="sm"
                    onClick={() =>
                      onPick({ kind: e.is_repo ? 'repo' : 'path', path: e.path, isDir: e.kind === 'dir' })
                    }
                  >
                    Choose
                  </Button>
                )}
              </li>
            ))}
          </ul>
          {listing.truncated && <div className="ad-picker__size">Only the first entries are shown.</div>}
          <Row>
            <Button
              variant="primary"
              onClick={() => onPick({ kind: 'path', path: listing.path, isDir: true })}
            >
              Choose this folder
            </Button>
            <Button variant="ghost" onClick={onCancel}>
              Cancel
            </Button>
          </Row>
          <div className="ad-picker__size">Shared roots: {listing.roots.join(', ')}. Credential folders are hidden.</div>
        </>
      )}
    </div>
  );
}
