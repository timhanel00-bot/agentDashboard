import { useEffect, useState } from 'react';
import { api, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';
import { Button, ErrorText, Field, Section, TextInput } from '../../ui';

type Status = Schemas['ClaudeApiStatus'];

export function ClaudeApiSettings({ projectId }: { projectId?: string }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [key, setKey] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState('');

  useEffect(() => {
    let active = true;
    void unwrap(api.GET('/api/runtimes/claude-api/settings', {
      params: { query: { project_id: projectId } },
    })).then((result) => { if (active) setStatus(result); }, (err) => { if (active) setError(err); });
    return () => { active = false; };
  }, [projectId]);

  const save = async (apiKey: string) => {
    setSaving(true);
    setError(null);
    setSaved('');
    try {
      setStatus(await unwrap(api.PUT('/api/runtimes/claude-api/settings', {
        params: { query: { project_id: projectId } },
        body: { api_key: apiKey },
      })));
      setKey('');
      setSaved(apiKey ? 'Key saved in the Terok vault.' : 'Key removed.');
    } catch (err) {
      setError(err);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Section title="Claude API">
      <p>Runs headless Claude inside the agent’s Terok container and bills the Anthropic API key stored in the Terok vault.</p>
      {status && <p role="note">{status.key_set === null ? 'Terok vault status unavailable.' : status.key_set ? 'Key set.' : 'No key set.'}</p>}
      <form className="ad-settings" onSubmit={(event) => {
        event.preventDefault();
        if (!saving && key.trim()) void save(key.trim());
      }}>
        <Field label="API key">
          {(fieldId) => (
            <TextInput id={fieldId} type="password" autoComplete="off" spellCheck={false}
              placeholder={status?.key_set ? 'Enter a new key to replace it' : 'sk-ant-…'}
              value={key} onChange={(event) => setKey(event.target.value)} />
          )}
        </Field>
        <div className="ad-row">
          <Button type="submit" variant="primary" disabled={saving || !key.trim()}>Save key</Button>
          {status?.key_set && (
            <Button type="button" disabled={saving} onClick={() => void save('')}>Remove key</Button>
          )}
        </div>
      </form>
      {saved && <p role="status">{saved}</p>}
      <ErrorText error={error} />
    </Section>
  );
}
