/** Settings for every project (Dashboard settings); a project can override each of them. */
import { useEffect, useState } from 'react';
import { api, unwrap } from '../../api/client';
import { Checkbox, ErrorText, Field, Section, Stack } from '../../ui';
import { useDashboard } from '../../app/store';
import { useBridge } from '../bridge/store';
import { ModelPicker } from '../models/ModelPicker';
import { TargetsField, TokensField, tokensProblem, type Settings } from './SettingsFields';

export function GeneralSettings() {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [error, setError] = useState<unknown>(null);
  // Removing a compute target also drops it from the defaults, so read them again.
  const targets = useBridge((s) => s.targets?.targets.join());
  useEffect(() => {
    void unwrap(api.GET('/api/settings')).then(setSettings, setError);
  }, [targets]);

  const save = async (change: Partial<Settings>) => {
    if (!settings) return;
    const next = { ...settings, ...change };
    const problem = tokensProblem(next.autocompact_tokens);
    setError(problem);
    if (problem) return;
    setSettings(next);
    try {
      await unwrap(api.PUT('/api/settings', { body: next }));
    } catch (err) {
      setSettings(settings);
      setError(err);
      return;
    }
    // What projects inherit changed with it (the create dialog reads that).
    await useDashboard.getState().loadProjects().catch(setError);
  };

  return (
    <Section title="All projects">
      <Stack gap={2}>
        <span className="ad-muted">
          Every project uses these values unless its own settings say otherwise.
        </span>
        {settings && (
          <>
            <TokensField
              value={settings.autocompact_tokens}
              onCommit={(tokens) => tokens !== null && void save({ autocompact_tokens: tokens })}
            />
            <Checkbox
              label="New agents run without tool approvals"
              checked={settings.unrestricted}
              onChange={(unrestricted) => void save({ unrestricted })}
            />
            <ModelPicker
              value={{ agent_cli: settings.agent_cli, model: settings.model, effort: settings.effort }}
              onChange={(choice) => void save(choice)}
              hint="For new agents; presets that name a model keep it."
            />
            <Field
              label="Compute targets of new agents"
              hint="New agents start with these ticked. Agents that exist already keep their own setting."
            >
              <TargetsField value={settings.bridge_targets} onChange={(bridge_targets) => void save({ bridge_targets })} />
            </Field>
          </>
        )}
        <ErrorText error={error} />
      </Stack>
    </Section>
  );
}
