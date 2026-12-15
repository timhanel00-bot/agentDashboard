/** Settings for every project (Dashboard settings); a project can override each of them. */
import { useEffect, useState } from 'react';
import { api, unwrap } from '../../api/client';
import { Checkbox, ErrorText, Stack, Topic } from '../../ui';
import { useDashboard } from '../../app/store';
import { ModelPicker } from '../models/ModelPicker';
import { GuidanceField } from './Guidance';
import { TokensField, tokensProblem, type Settings } from './SettingsFields';

export function GeneralSettings() {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    void unwrap(api.GET('/api/settings')).then(setSettings, setError);
  }, []);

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
    <Topic title="Agents of all projects">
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
            <GuidanceField
              label="Guidance for every agent"
              hint="Goes into the instructions of every agent of every project, before the project's own guidance."
              value={settings.guidance ?? ''}
              onCommit={(guidance) => save({ guidance })}
            />
          </>
        )}
        <ErrorText error={error} />
      </Stack>
    </Topic>
  );
}
