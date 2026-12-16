/** Dashboard settings: the token each forge host of the repos is read and written with. */
import { useEffect, useState } from 'react';
import { api, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';
import { Badge, Button, ErrorText, Field, Stack, TextInput, Topic } from '../../ui';

type Status = Schemas['ForgeStatus'];

function sourceText(status: Status): string {
  if (!status.source) return 'No token.';
  const as = status.login ? ` Signed in as ${status.login}.` : '';
  return status.source === 'dashboard'
    ? `Token entered here.${as}`
    : `Token from the ${status.source}; one entered here comes first.${as}`;
}

function ForgeHost({ status, onChange }: { status: Status; onChange: (next: Status) => void }) {
  const [token, setToken] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const save = async (value: string) => {
    setSaving(true);
    setError(null);
    try {
      onChange(await unwrap(api.PUT('/api/forges/{host}/token', {
        params: { path: { host: status.host } },
        body: { token: value },
      })));
      setToken('');
    } catch (err) {
      setError(err);
    } finally {
      setSaving(false);
    }
  };

  return (
    <form className="ad-settings" aria-label={`Token for ${status.host}`} onSubmit={(event) => {
      event.preventDefault();
      if (!saving && token.trim()) void save(token.trim());
    }}>
      <strong>{status.host}</strong>
      <span className="ad-muted">
        {status.kind === 'gitlab' ? 'GitLab' : 'GitHub'}
        {status.repos.length > 0 && `, repos: ${status.repos.join(', ')}`}
      </span>
      <p role="note">{sourceText(status)}</p>
      {status.problem && <p role="alert"><Badge tone="warning">Warning</Badge> {status.problem}</p>}
      <Field label="Token">
        {(fieldId) => (
          <TextInput id={fieldId} type="password" autoComplete="off" spellCheck={false}
            placeholder={status.token_set ? 'Enter a new token to replace it' : 'Personal access token'}
            value={token} onChange={(event) => setToken(event.target.value)} />
        )}
      </Field>
      <div className="ad-row">
        <Button type="submit" variant="primary" disabled={saving || !token.trim()}>Save token</Button>
        {status.token_set && (
          <Button type="button" disabled={saving} onClick={() => void save('')}>Remove token</Button>
        )}
      </div>
      <ErrorText error={error} />
    </form>
  );
}

export function ForgeTokens() {
  const [hosts, setHosts] = useState<Status[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    let active = true;
    void unwrap(api.GET('/api/forges')).then(
      (found) => { if (active) setHosts(found); },
      (err) => { if (active) setError(err); },
    );
    return () => { active = false; };
  }, []);

  return (
    <Topic title="Forge tokens">
      <Stack gap={2}>
        <span className="ad-muted">
          The host reads CI and opens merge or pull requests with these tokens. They stay in the
          dashboard&apos;s own state, never in a backup or an agent&apos;s folder, and are never shown again.
          GitLab merge requests need Merge request write on the project they are opened in.
        </span>
        {hosts?.length === 0 && <span className="ad-muted">No repo is on a forge yet.</span>}
        {hosts?.map((status) => (
          <ForgeHost key={status.host} status={status}
            onChange={(next) => setHosts((all) => (all ?? []).map((s) => (s.host === next.host ? next : s)))} />
        ))}
        <ErrorText error={error} />
      </Stack>
    </Topic>
  );
}
