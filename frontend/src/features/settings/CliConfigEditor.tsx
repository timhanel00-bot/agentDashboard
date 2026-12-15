/**
 * An agent CLI's config file, edited in place (PLAN.md 9.9): the JSON as it is on disk, literal
 * secrets shown as "<hidden N>" and kept as they are when saved. Saving is refused when the file
 * changed meanwhile, so nothing written elsewhere is lost.
 */
import { FileCode2 } from 'lucide-react';
import { useEffect, useState } from 'react';
import { api, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';
import { Button, Dialog, ErrorText, Spinner, TextArea } from '../../ui';
import './settings.css';

type CliConfigFile = Schemas['CliConfigFile'];

function jsonProblem(text: string): string | null {
  try {
    const value: unknown = JSON.parse(text);
    return value && typeof value === 'object' && !Array.isArray(value) ? null : 'The file must hold one JSON object.';
  } catch (err) {
    return `Not valid JSON: ${(err as Error).message}`;
  }
}

export function CliConfigEditor({ cli, onClose }: { cli: string; onClose: () => void }) {
  const [file, setFile] = useState<CliConfigFile | null>(null);
  const [text, setText] = useState('');
  const [error, setError] = useState<unknown>(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);

  const load = async () => {
    setError(null);
    try {
      const loaded = await unwrap(api.GET('/api/cli-config/{cli}', { params: { path: { cli } } }));
      setFile(loaded);
      setText(loaded.text);
    } catch (err) {
      setError(err);
    }
  };
  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cli]);

  const problem = file ? jsonProblem(text) : null;
  const dirty = !!file && text !== file.text;

  const save = async () => {
    if (!file || problem) return;
    setSaving(true);
    setError(null);
    try {
      const next = await unwrap(
        api.PUT('/api/cli-config/{cli}', { params: { path: { cli } }, body: { text, sha: file.sha } }),
      );
      setFile(next);
      setText(next.text);
      setSaved(true);
    } catch (err) {
      setError(err);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog
      title={file ? file.label : `${cli} config`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={() => void load()} disabled={saving}>Reload</Button>
          <Button onClick={onClose}>Close</Button>
          <Button variant="primary" onClick={() => void save()} disabled={!dirty || !!problem || saving}>
            Save
          </Button>
        </>
      }
    >
      {!file && !error && <Spinner />}
      {file && (
        <div className="ad-cli-config">
          <p className="ad-muted">
            <FileCode2 size={14} /> <code>{file.path}</code>, in every task as <code>{file.container_path}</code>.
            Literal keys show as <code>&lt;hidden N&gt;</code> and stay as they are; prefer{' '}
            <code>{'{file:…}'}</code> or <code>{'{env:…}'}</code> for new ones. Agents read it when their session starts.
          </p>
          <TextArea
            aria-label={`${cli} config`}
            className="ad-cli-config__text"
            spellCheck={false}
            rows={24}
            value={text}
            onChange={(event) => {
              setText(event.target.value);
              setSaved(false);
            }}
          />
          {problem && <p className="ad-error">{problem}</p>}
          {saved && !dirty && <p role="status">Saved.</p>}
        </div>
      )}
      <ErrorText error={error} />
    </Dialog>
  );
}
