/**
 * The SSH key a repo with an SSH URL logs in with. Over SSH the forge takes no token: ssh
 * offers this machine's keys (those of the SSH agent, in order) and the forge logs in as the
 * account of the first key it knows. A repo can pin one key of the agent, e.g. a bot's, by its
 * public half; the private half stays in the agent.
 */
import { useState } from 'react';
import { api, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';
import { Button, ErrorText, Select, Stack } from '../../ui';

type Keys = Schemas['SshKeys'];

/** An `ssh://` or `user@host:path` URL. */
export function isSshUrl(url: string): boolean {
  const u = url.trim();
  if (u.startsWith('ssh://')) return true;
  return /^(?:[\w.-]+@)?[\w.-]+:(?!\/\/)/.test(u) && !u.startsWith('/') && !u.startsWith('file:');
}

function keyName(line: string): string {
  const parts = line.split(' ');
  return parts.slice(2).join(' ') || `${parts[0]} …${(parts[1] ?? '').slice(-8)}`;
}

export const SSH_HELP =
  'Over SSH git logs in with an SSH key of this machine, never with a token. Without a chosen key, ssh offers the keys ' +
  'of your SSH agent in order and the forge takes the first one it knows: its account then needs access to the repo. ' +
  'Choose a key to fix the account, e.g. a bot account’s key. The dashboard keeps only the public half; the private ' +
  'key stays in your SSH agent.';

/** The key choice: “Find keys” asks the URL's host which account each key of the agent logs in as. */
export function SshKeyPicker({ url, value, onChange, label }: {
  url: string;
  value: string | null;
  onChange: (key: string | null) => void;
  label: string;
}) {
  const [keys, setKeys] = useState<Keys | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const find = async () => {
    setBusy(true);
    setError(null);
    try {
      setKeys(await unwrap(api.GET('/api/ssh-keys', { params: { query: { url: url.trim() } } })));
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const plain = keys?.default_login
    ? `No key chosen: the agent's keys in order (logs in as ${keys.default_login})`
    : 'No key chosen: the agent\u2019s keys in order';
  const options = [{ value: '', label: plain }];
  for (const k of keys?.keys ?? []) {
    const who = k.login ? `logs in as ${k.login}` : (k.problem ?? 'unknown');
    options.push({ value: k.public_key, label: `${k.comment || k.fingerprint} (${k.fingerprint.slice(7, 17)}…): ${who}` });
  }
  if (value && !options.some((o) => o.value === value)) {
    options.push({ value, label: `${keyName(value)} (chosen${keys ? '; not in your SSH agent now' : ''})` });
  }
  return (
    <Stack gap={1}>
      <div className="rp-token">
        <Select aria-label={label} options={options} value={value ?? ''} disabled={busy}
          onChange={(e) => onChange(e.target.value || null)} />
        <Button size="sm" variant="ghost" disabled={busy || !url.trim()} onClick={() => void find()}
          title="Lists the keys of your SSH agent and asks the host which account each one logs in as">
          {busy ? 'Asking…' : keys ? 'Ask again' : 'Find keys'}
        </Button>
      </div>
      {keys?.agent_problem && <span className="sh-muted">{keys.agent_problem}</span>}
      {keys && !keys.default_login && keys.default_problem && (
        <span className="sh-muted">Without a chosen key: {keys.default_problem}</span>
      )}
      <ErrorText error={error} />
    </Stack>
  );
}
