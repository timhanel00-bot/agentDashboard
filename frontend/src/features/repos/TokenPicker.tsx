/**
 * The forge token a repo uses, chosen with the repo: type a stored token's name (the stored
 * tokens of the repo's host are offered as you type) or a new name and its secret, which is
 * stored with the forge tokens (Dashboard settings → Forge tokens) and used by this repo.
 * Empty: the host's default token, else what this machine has.
 */
import { useEffect, useId, useState } from 'react';
import { api, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';
import { TextInput } from '../../ui';

export type StoredToken = Schemas['ForgeTokenInfo'];
export type TokenBody = Pick<Schemas['RepoPatch'], 'forge_token' | 'new_token'>;

/** The forge host of a repo URL (`git@host:path`, `ssh://` or `https://`); null: not on a forge. */
export function forgeHost(url: string): string | null {
  const scp = /^[\w.-]+@([\w.-]+):(?!\/\/)/.exec(url.trim());
  if (scp) return scp[1].toLowerCase();
  try {
    const parts = new URL(url.trim());
    return (parts.protocol === 'https:' || parts.protocol === 'ssh:') && parts.hostname ? parts.hostname.toLowerCase() : null;
  } catch {
    return null;
  }
}

/** The stored tokens of `host`, loaded again when `reload` changes. */
export function useHostTokens(host: string | null, reload?: unknown): StoredToken[] {
  const [tokens, setTokens] = useState<StoredToken[]>([]);
  useEffect(() => {
    if (!host) {
      setTokens([]);
      return;
    }
    let live = true;
    unwrap(api.GET('/api/forge-tokens', { params: { query: { host } } })).then(
      (found) => live && setTokens(found),
      () => live && setTokens([]),
    );
    return () => {
      live = false;
    };
  }, [host, reload]);
  return tokens;
}

export interface TokenDraft {
  name: string;
  secret: string;
}

export interface TokenChoice {
  // What the repo is given: a stored token, a new one, or (forge_token null) the host's default.
  body: TokenBody;
  // A stored token of that name.
  stored: StoredToken | null;
  // A new name without its secret yet.
  incomplete: boolean;
}

export function chooseToken(tokens: StoredToken[], draft: TokenDraft): TokenChoice {
  const name = draft.name.trim();
  if (!name) return { body: { forge_token: null }, stored: null, incomplete: false };
  const stored = tokens.find((t) => t.label.toLowerCase() === name.toLowerCase()) ?? null;
  if (stored) return { body: { forge_token: stored.id }, stored, incomplete: false };
  const secret = draft.secret.trim();
  return { body: { new_token: { label: name, token: secret } }, stored: null, incomplete: !secret };
}

/** What the token field says: what the token is used for, given the URL's transport. */
export function tokenHelp(host: string, ssh: boolean, choice: TokenChoice, name: string): string {
  const use = ssh
    ? 'This URL is SSH: git logs in with an SSH key, NOT with this token. The token serves CI and pull requests.'
    : 'Git fetches and pushes over https with this token; it also serves CI and pull requests.';
  if (choice.stored) return `Uses the stored token ${choice.stored.label}. ${use}`;
  if (name.trim()) return `A new token for ${host}, stored under Forge tokens and used by this repo. ${use}`;
  return `Type the name of a stored token for ${host} (they are offered as you type), or a new name and its secret. Empty: the host's default token for CI and pull requests, this machine's credentials for git. ${use}`;
}

/** The name field with the host's stored tokens as suggestions, and the secret field for a new name. */
export function TokenPicker({ host, tokens, draft, onChange, label }: {
  host: string;
  tokens: StoredToken[];
  draft: TokenDraft;
  onChange: (next: TokenDraft) => void;
  label: string;
}) {
  const list = useId();
  const choice = chooseToken(tokens, draft);
  const fallback = tokens.find((t) => t.default);
  return (
    <>
      <TextInput
        aria-label={label}
        list={list}
        autoComplete="off"
        spellCheck={false}
        placeholder={fallback ? `empty: ${fallback.label} (default for ${host})` : `empty: what this machine has for ${host}`}
        value={draft.name}
        onChange={(e) => onChange({ ...draft, name: e.target.value })}
      />
      <datalist id={list}>
        {tokens.map((t) => (
          <option key={t.id} value={t.label}>
            {t.default ? `${t.label} (default for ${host})` : t.label}
          </option>
        ))}
      </datalist>
      {draft.name.trim() && !choice.stored && (
        <TextInput
          aria-label={`Secret of the new token ${draft.name.trim()}`}
          type="password"
          autoComplete="off"
          spellCheck={false}
          placeholder={`secret of the new token for ${host}`}
          value={draft.secret}
          onChange={(e) => onChange({ ...draft, secret: e.target.value })}
        />
      )}
    </>
  );
}
