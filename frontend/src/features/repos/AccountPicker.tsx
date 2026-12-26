/**
 * The one control for whom the host acts as: the host's default, a stored token, an account of the
 * GitHub CLI, or a new token entered on the spot (stored under Dashboard settings → Forge accounts).
 */
import { useDashboard } from '../../app/store';
import { Button, Select, TextInput } from '../../ui';
import { type AccountDraft, accountOptions, DEFAULT, NEW, useForgeAccounts } from './accounts';

export function openForgeAccounts() {
  useDashboard.getState().openView('dashboard-settings', { section: 'forge-accounts' });
}

/** What the chosen account is used for, given how git reaches the repo. */
export function accountUse(ssh: boolean, isDefault: boolean): string {
  if (ssh) return 'Used for pull requests and CI. This URL is SSH, so the SSH key decides who pushes.';
  return isDefault
    ? 'Used for pull requests and CI. Git pushes with this machine’s own credentials until you choose an account.'
    : 'Used for pushes, pull requests and CI.';
}

export function AccountPicker({ host, draft, onChange, label, disabled, settings = false }: {
  host: string;
  draft: AccountDraft;
  onChange: (next: AccountDraft) => void;
  label: string;
  disabled?: boolean;
  /** Shown in the settings, below the default itself: no link to it. */
  settings?: boolean;
}) {
  const found = useForgeAccounts(host);
  const options = [
    { value: DEFAULT, label: found?.default_login ? `Default: ${found.default_login}` : `Default of ${host}` },
    ...accountOptions(found, draft.value),
    { value: NEW, label: 'Another account (enter a token)…' },
  ];
  // Logins ignore case: show the option the stored spelling means.
  const shown = options.find((o) => o.value.toLowerCase() === draft.value.toLowerCase())?.value ?? draft.value;
  return (
    <>
      <Select aria-label={label} options={options} value={shown} disabled={disabled}
        onChange={(e) => onChange({ value: e.target.value, name: '', secret: '' })} />
      {draft.value === NEW ? (
        <>
          <TextInput aria-label={`Name of the new token for ${label}`} placeholder="name, e.g. bot" autoComplete="off"
            value={draft.name} disabled={disabled} onChange={(e) => onChange({ ...draft, name: e.target.value })} />
          <TextInput aria-label={`Secret of the new token for ${label}`} type="password" placeholder="personal access token"
            autoComplete="off" spellCheck={false} value={draft.secret} disabled={disabled}
            onChange={(e) => onChange({ ...draft, secret: e.target.value })} />
        </>
      ) : (
        draft.value === DEFAULT && !settings && (
          <Button size="sm" variant="ghost" onClick={openForgeAccounts} title={`The account every repo on ${host} uses unless it has its own`}>
            Change default…
          </Button>
        )
      )}
    </>
  );
}
