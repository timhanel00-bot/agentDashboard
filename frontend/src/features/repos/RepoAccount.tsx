/** The account of an existing repo: a choice is saved at once, a new token with its Save button. */
import { useEffect, useState } from 'react';
import { Button, Stack } from '../../ui';
import { type AccountBody, accountBody, DEFAULT, forgeHost, NEW, reloadAccounts, repoAccount, useForgeAccounts } from './accounts';
import { AccountPicker, accountUse } from './AccountPicker';
import { isSshUrl } from './SshKeyPicker';
import type { Repo } from './types';

export function RepoAccount({ repo, save, busy }: { repo: Repo; save: (body: AccountBody) => Promise<boolean>; busy: boolean }) {
  const host = forgeHost(repo.url);
  const current = repoAccount(repo);
  const [draft, setDraft] = useState({ value: current, name: '', secret: '' });
  useEffect(() => setDraft({ value: current, name: '', secret: '' }), [current]);
  const token = useForgeAccounts(host)?.tokens.find((t) => t.id === repo.forge_token);
  if (!host) return null;
  const submit = async (next: typeof draft) => {
    const body = accountBody(next);
    if (!body || busy) return;
    const ok = await save(body);
    if (!ok) setDraft((d) => (d.value === NEW ? d : { value: current, name: '', secret: '' }));
    else if (body.new_token) reloadAccounts();
  };
  // Set by an agent beside a token of someone else: writes are refused until one of them goes.
  const clash = repo.forge_account && token?.login && token.login.toLowerCase() !== repo.forge_account.toLowerCase();
  return (
    <Stack gap={1}>
      <form className="rp-token" onSubmit={(e) => (e.preventDefault(), void submit(draft))}>
        <span className="sh-muted">Account:</span>
        <AccountPicker host={host} draft={draft} disabled={busy} label={`Account of ${repo.name}`}
          onChange={(next) => {
            setDraft(next);
            if (next.value !== NEW && next.value !== draft.value) void submit(next);
          }} />
        {draft.value === NEW && (
          <>
            <Button size="sm" variant="primary" type="submit" disabled={busy || !accountBody(draft)}>
              Save
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setDraft({ value: current, name: '', secret: '' })}>
              Cancel
            </Button>
          </>
        )}
      </form>
      {clash && (
        <span className="ad-error">
          The repo should act as {repo.forge_account}, but this token belongs to {token.login}, so pull requests are refused.{' '}
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => void save({ forge_token: null })}>
            Use {repo.forge_account}
          </Button>
        </span>
      )}
      <span className="sh-muted">{accountUse(isSshUrl(repo.url), draft.value === DEFAULT)}</span>
    </Stack>
  );
}
