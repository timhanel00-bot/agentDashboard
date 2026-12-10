/** New project: name and settings may be changed, but nothing has to be. */
import { useEffect, useState } from 'react';
import { api, unwrap } from '../api/client';
import { NO_OVERRIDES, OverrideFields, tokensProblem, type Settings } from '../features/settings/SettingsFields';
import { Button, Dialog, ErrorText, Field, Stack, TextInput } from '../ui';
import { createProject } from './ProjectTabs';

export function NewProjectDialog({ onClose }: { onClose: () => void }) {
  const [name, setName] = useState('');
  const [general, setGeneral] = useState<Settings | null>(null);
  const [overrides, setOverrides] = useState(NO_OVERRIDES);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    void unwrap(api.GET('/api/settings')).then(setGeneral, setError);
  }, []);

  const create = async () => {
    const problem = tokensProblem(overrides.autocompact_tokens);
    setError(problem);
    if (problem) return;
    setBusy(true);
    try {
      await createProject({ name: name.trim() || null, settings: overrides });
      onClose();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };

  return (
    <Dialog
      title="New project"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={busy} onClick={() => void create()}>
            Create project
          </Button>
        </>
      }
    >
      <Stack>
        <Field label="Name" hint="Can be changed later">
          {(id) => (
            <TextInput
              id={id}
              autoFocus
              value={name}
              maxLength={80}
              placeholder="new_project"
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && !busy && void create()}
            />
          )}
        </Field>
        {general && (
          <details className="ad-advanced">
            <summary>Settings: as the dashboard, unless changed here</summary>
            <Stack>
              <OverrideFields value={overrides} general={general} onChange={setOverrides} />
            </Stack>
          </details>
        )}
        <ErrorText error={error} />
      </Stack>
    </Dialog>
  );
}
