/** Slash commands of the agent's CLI (`GET /api/agents/{id}/commands`): suggested while the
 * prompt is `/` plus a name, and sent unchanged like any prompt, so the CLI runs them. */
import { useEffect, useState } from 'react';
import { api, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';

export type SlashCommand = Schemas['SlashCommand'];

/** The commands the running session announced; loaded once the prompt starts with `/`. */
export function useSlashCommands(agentId: string, running: boolean, wanted: boolean): SlashCommand[] {
  const [loaded, setLoaded] = useState<{ key: string; commands: SlashCommand[] } | null>(null);
  const key = `${agentId}:${running}`;
  useEffect(() => {
    if (!running || !wanted || loaded?.key === key) return;
    let live = true;
    unwrap(api.GET('/api/agents/{agent_id}/commands', { params: { path: { agent_id: agentId } } }))
      .then((commands) => live && setLoaded({ key, commands }))
      .catch(() => live && setLoaded({ key, commands: [] }));
    return () => {
      live = false;
    };
  }, [agentId, running, wanted, key, loaded?.key]);
  return loaded?.key === key ? loaded.commands : [];
}

/** The commands that fit `text` while it is `/` and the start of a name (no argument yet). */
export function matching(commands: SlashCommand[], text: string): SlashCommand[] {
  const typed = /^\/(\S*)$/.exec(text);
  if (!typed) return [];
  const prefix = typed[1].toLowerCase();
  return commands.filter((c) => c.name.toLowerCase().startsWith(prefix));
}

export function CommandList({
  commands,
  active,
  onPick,
}: {
  commands: SlashCommand[];
  active: number;
  onPick: (command: SlashCommand) => void;
}) {
  if (!commands.length) return null;
  return (
    <ul className="ad-chat-commands" role="listbox" aria-label="slash commands">
      {commands.map((command, index) => (
        <li
          key={command.name}
          role="option"
          aria-selected={index === active}
          className="ad-chat-commands__item"
          // mousedown, not click: the prompt keeps the focus.
          onMouseDown={(e) => {
            e.preventDefault();
            onPick(command);
          }}
        >
          <span className="ad-chat-commands__name">/{command.name}</span>
          {command.hint && <span className="ad-chat-commands__hint">{command.hint}</span>}
          {command.description && <span className="ad-chat-commands__about">{command.description}</span>}
        </li>
      ))}
    </ul>
  );
}
