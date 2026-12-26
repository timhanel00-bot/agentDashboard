/** Repairs that run in a terminal on the desktop: terok's own setup, and a provider's sign-in. */
import { KeyRound, Wrench } from 'lucide-react';
import { useState, type ReactNode } from 'react';
import { api, unwrap } from '../api/client';
import type { AgentNode } from '../api/types';
import { Button, ErrorText } from '../ui';
import { useDashboard } from './store';

/** The start error of an outdated terok setup (runtime/terok/cli.py SETUP_HINT names it). */
export const isSetupError = (error: string | null | undefined) => !!error && error.includes('press Set up terok');

function TerminalButton({ open, title, after, children }: { open: () => Promise<unknown>; title: string; after?: string; children: ReactNode }) {
  const [error, setError] = useState<unknown>(null);
  const [opened, setOpened] = useState(false);
  const [busy, setBusy] = useState(false);
  return (
    <>
      <Button
        size="sm"
        disabled={busy}
        title={title}
        onClick={async (e) => {
          e.stopPropagation();
          setBusy(true);
          setError(null);
          try {
            await open();
            setOpened(true);
          } catch (err) {
            setError(err);
          } finally {
            setBusy(false);
          }
        }}
      >
        {children}
      </Button>
      {opened && (
        <span className="ad-muted" role="status">
          Terminal opened: follow it there.{after && ` ${after}`}
        </span>
      )}
      <ErrorText error={error} />
    </>
  );
}

export function SetUpTerokButton() {
  return (
    <TerminalButton
      title="Opens a terminal running `terok setup`, which repairs terok's own files"
      open={() => unwrap(api.POST('/api/runtimes/terok/setup'))}
    >
      <Wrench size={12} /> Set up terok
    </TerminalButton>
  );
}

const TERMINAL_SIGN_IN = ['claude', 'codex', 'opencode', 'blablador', 'kisski', 'openrouter', 'opper'] as const;

/** Sign in to the provider of an agent, with the credentials its project uses. */
export function SignInButton({ agent }: { agent: AgentNode }) {
  const project = useDashboard((s) => s.projects.find((p) => p.id === agent.project));
  const provider = TERMINAL_SIGN_IN.find((p) => p === agent.agent_cli);
  if (!provider) return null;
  const bound = project?.runtime_binding.status === 'ready' && !!project.runtime_binding.target;
  return (
    <TerminalButton
      title="Opens a terminal with the provider's sign-in"
      after={provider === 'claude' ? 'If Claude Code stays open in it after the sign-in, type /exit.' : undefined}
      open={() =>
        unwrap(
          api.POST('/api/runtimes/terok/auth/{provider}', {
            params: { path: { provider } },
            body: provider === 'opencode' ? { project_id: agent.project, agent_id: agent.id } : { project_id: bound ? agent.project : null },
          }),
        )
      }
    >
      <KeyRound size={12} /> Sign in
    </TerminalButton>
  );
}
