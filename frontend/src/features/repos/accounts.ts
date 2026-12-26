/**
 * The accounts a repo can act as on its forge: the stored tokens and the logins of this machine
 * (GitHub CLI). One list per host, shared by every place that offers a choice.
 */
import { useEffect } from 'react';
import { create } from 'zustand';
import { api, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';
import type { Repo } from './types';

export type ForgeAccounts = Schemas['ForgeAccounts'];
export type StoredToken = Schemas['ForgeTokenInfo'];
export type AccountBody = Pick<Schemas['RepoPatch'], 'forge_token' | 'forge_account' | 'new_token'>;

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

interface AccountsState {
  hosts: Record<string, ForgeAccounts>;
  /** Bumped by `reloadAccounts`, so every shown host is read again. */
  version: number;
}

const useAccountsStore = create<AccountsState>(() => ({ hosts: {}, version: 0 }));
const asked = new Map<string, number>();

/** After a change of tokens or defaults. */
export function reloadAccounts() {
  useAccountsStore.setState((s) => ({ version: s.version + 1 }));
}

export function useForgeAccounts(host: string | null): ForgeAccounts | null {
  const version = useAccountsStore((s) => s.version);
  useEffect(() => {
    if (!host || asked.get(host) === version) return;
    asked.set(host, version);
    unwrap(api.GET('/api/forges/{host}/accounts', { params: { path: { host } } })).then(
      (found) => {
        // A later question overtook this one.
        if (asked.get(host) === version) useAccountsStore.setState((s) => ({ hosts: { ...s.hosts, [host]: found } }));
      },
      () => asked.delete(host), // the next place that shows it asks again
    );
  }, [host, version]);
  return useAccountsStore((s) => (host ? (s.hosts[host] ?? null) : null));
}

/** The choice as one select value: '' the default, `token:ID`, `account:LOGIN`, or NEW. */
export const DEFAULT = '';
export const NEW = 'new';

export interface AccountDraft {
  value: string;
  // Of a new token (NEW).
  name: string;
  secret: string;
}

export const accountValue = (chosen: { token?: string | null; account?: string | null }): string =>
  chosen.token ? `token:${chosen.token}` : chosen.account ? `account:${chosen.account}` : DEFAULT;

export const repoAccount = (repo: Repo): string => accountValue({ token: repo.forge_token, account: repo.forge_account });

/** What the repo is given; null: a new token lacks its name or secret. */
export function accountBody({ value, name, secret }: AccountDraft): AccountBody | null {
  if (value === NEW) {
    if (!name.trim() || !secret.trim()) return null;
    return { forge_account: null, new_token: { label: name.trim(), token: secret.trim() } };
  }
  return {
    forge_token: value.startsWith('token:') ? value.slice('token:'.length) : null,
    forge_account: value.startsWith('account:') ? value.slice('account:'.length) : null,
  };
}

export const tokenLabel = (token: Pick<StoredToken, 'label' | 'login'>): string =>
  token.login ? `${token.login} (token “${token.label}”)` : `Token “${token.label}”`;

/** The accounts of a host as options; `value` stays listed when this machine no longer has it. */
export function accountOptions(
  found: Pick<ForgeAccounts, 'tokens' | 'accounts'> | null,
  value: string,
): { value: string; label: string }[] {
  const options = [
    ...(found?.tokens ?? []).map((t) => ({ value: `token:${t.id}`, label: tokenLabel(t) })),
    ...(found?.accounts ?? []).map((login) => ({ value: `account:${login}`, label: `${login} (GitHub CLI)` })),
  ];
  if (value !== DEFAULT && value !== NEW && !options.some((o) => o.value.toLowerCase() === value.toLowerCase())) {
    const login = value.startsWith('account:') ? value.slice('account:'.length) : null;
    // An account may be named by its login while its token is stored here.
    const known = login && found?.tokens.some((t) => t.login?.toLowerCase() === login.toLowerCase());
    const label = !found ? (login ?? 'Its own token') : login ? (known ? login : `${login} (no login here)`) : 'A removed token';
    options.push({ value, label });
  }
  return options;
}
