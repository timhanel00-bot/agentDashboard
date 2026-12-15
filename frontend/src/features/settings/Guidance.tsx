/**
 * Guidance every agent gets in its instructions, whatever its CLI or vendor (PLAN.md 9.8): the
 * dashboard-wide text and, after it, the project's. Saved when the field loses focus; running
 * agents read it when their session starts next.
 */
import { useEffect, useState } from 'react';
import { api, unwrap } from '../../api/client';
import { Button, ErrorText, Field, Stack, TextArea, TextInput, Topic } from '../../ui';

export function GuidanceField({
  value,
  onCommit,
  label,
  hint,
}: {
  value: string;
  onCommit: (text: string) => Promise<void> | void;
  label: string;
  hint: string;
}) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  return (
    <Field label={label} hint={hint}>
      {(id) => (
        <TextArea
          id={id}
          rows={6}
          maxLength={20000}
          value={text}
          placeholder="Plain Markdown, for every agent CLI alike."
          onChange={(event) => setText(event.target.value)}
          onBlur={() => {
            if (text.trim() !== value.trim()) void onCommit(text);
          }}
        />
      )}
    </Field>
  );
}

/** The token that gives Claude agents a Claude folder of their own (no shared memory). */
export function ClaudeLogin() {
  const [status, setStatus] = useState<{ set: boolean; config_dir: string } | null>(null);
  const [token, setToken] = useState('');
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    void unwrap(api.GET('/api/settings/claude-login')).then(setStatus, () => setStatus(null));
  }, []);
  if (!status) return null;
  const run = async (call: () => Promise<{ set: boolean; config_dir: string }>) => {
    setError(null);
    try {
      setStatus(await call());
      setToken('');
    } catch (err) {
      setError(err);
    }
  };
  return (
    <Topic title="Claude agents">
      <Stack gap={2}>
        <span className="ad-muted">
          {status.set
            ? `Claude agents run in a folder of their own (${status.config_dir}): no shared memory, CLAUDE.md or MCP servers. Restart an agent to apply.`
            : 'Claude agents share the Claude folder of terok, with its memory, CLAUDE.md and MCP servers. Run `claude setup-token` and paste the token to give each agent its own.'}
        </span>
        <form
          className="ad-row"
          onSubmit={(event) => {
            event.preventDefault();
            void run(() => unwrap(api.PUT('/api/settings/claude-login', { body: { token } })));
          }}
        >
          <TextInput
            type="password"
            aria-label="Claude token"
            autoComplete="off"
            placeholder={status.set ? 'Replace the token' : 'sk-ant-oat…'}
            value={token}
            onChange={(event) => setToken(event.target.value)}
          />
          <Button size="sm" type="submit" disabled={!token.trim()}>Save</Button>
          {status.set && (
            <Button size="sm" type="button" onClick={() => void run(() => unwrap(api.DELETE('/api/settings/claude-login')))}>
              Remove
            </Button>
          )}
        </form>
        <ErrorText error={error} />
      </Stack>
    </Topic>
  );
}
