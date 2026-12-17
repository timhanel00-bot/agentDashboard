/** Prompt input with the prompt queue above it. */
import { useLayoutEffect, useRef, useState } from 'react';
import { useDrafts } from './drafts';
import { Send, Square, X, Zap } from 'lucide-react';
import { api, unwrap } from '../../api/client';
import type { QueueEntry } from '../../api/types';
import { Badge, Button, ErrorText } from '../../ui';
import { CommandList, matching, useSlashCommands, type SlashCommand } from './commands';
import { preview, SOURCE_LABEL, type PromptSource } from './transcript';

export function QueueList({
  agentId,
  queue,
  current,
}: {
  agentId: string;
  queue: QueueEntry[];
  current: QueueEntry | null;
}) {
  const [error, setError] = useState<unknown>(null);
  if (!queue.length && !current) return null;
  const remove = async (entry: QueueEntry) => {
    setError(null);
    try {
      await unwrap(
        api.DELETE('/api/agents/{agent_id}/queue/{entry_id}', {
          params: { path: { agent_id: agentId, entry_id: entry.id } },
        }),
      );
    } catch (err) {
      setError(err);
    }
  };
  return (
    <div className="ad-chat-queue" aria-label="prompt queue">
      {current && (
        <div className="ad-chat-queue__item ad-chat-queue__item--current">
          <Badge tone="warning">running</Badge>
          <Badge>{SOURCE_LABEL[current.source as PromptSource] ?? current.source}</Badge>
          <span className="ad-chat-queue__text">{preview(current.text, 140)}</span>
        </div>
      )}
      {queue.map((entry, index) => (
        <div key={entry.id} className="ad-chat-queue__item" data-testid="queued">
          <Badge tone="accent">#{index + 1}</Badge>
          <Badge>{SOURCE_LABEL[entry.source as PromptSource] ?? entry.source}</Badge>
          <span className="ad-chat-queue__text" title={entry.text}>
            {preview(entry.text, 140)}
          </span>
          <Button size="sm" variant="ghost" icon aria-label="Remove from queue" title="Remove from queue" onClick={() => void remove(entry)}>
            <X size={14} />
          </Button>
        </div>
      ))}
      <ErrorText error={error} />
    </div>
  );
}

export function Composer({
  agentId,
  running,
  busy,
  onSent,
}: {
  agentId: string;
  /** The agent has a live session (prompts can be sent). */
  running: boolean;
  /** A turn runs: show cancel, and say that a prompt is queued. */
  busy: boolean;
  onSent?: () => void;
}) {
  // The draft lives in a store, so it survives switching to another node and back.
  const text = useDrafts((s) => s.drafts[agentId] ?? '');
  const setDraft = useDrafts((s) => s.setDraft);
  const setText = (value: string) => setDraft(agentId, value);
  const [error, setError] = useState<unknown>(null);
  const [sending, setSending] = useState(false);
  const area = useRef<HTMLTextAreaElement>(null);
  // Slash commands of the CLI: suggested while the prompt is `/` and the start of a name.
  const commands = useSlashCommands(agentId, running, text.startsWith('/'));
  const [active, setActive] = useState(0);
  const [dismissed, setDismissed] = useState<string | null>(null);
  const suggested = dismissed === text ? [] : matching(commands, text);
  const shown = Math.min(active, Math.max(0, suggested.length - 1));
  const pick = (command: SlashCommand) => {
    setText(`/${command.name} `);
    setActive(0);
    area.current?.focus();
  };

  useLayoutEffect(() => {
    const el = area.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 320)}px`;
  }, [text]);

  /** `queue` (the default) waits for the running turn; `command` cancels it and runs first. */
  const send = async (mode: 'queue' | 'command' = 'queue') => {
    if (!text.trim() || sending || !running) return;
    setError(null);
    setSending(true);
    try {
      await unwrap(
        api.POST('/api/agents/{agent_id}/prompt', {
          params: { path: { agent_id: agentId } },
          body: { text, source: 'user', mode },
        }),
      );
      // Clear only what was sent: text typed while sending stays.
      if (useDrafts.getState().drafts[agentId] === text) setText('');
      onSent?.();
    } catch (err) {
      setError(err);
    } finally {
      setSending(false);
      area.current?.focus();
    }
  };

  const cancel = async () => {
    setError(null);
    try {
      await unwrap(api.POST('/api/agents/{agent_id}/cancel', { params: { path: { agent_id: agentId } } }));
    } catch (err) {
      setError(err);
    }
  };

  return (
    <div className="ad-chat-composer">
      <ErrorText error={error} />
      <CommandList commands={suggested} active={shown} onPick={pick} />
      <div className="ad-chat-composer__row">
        <textarea
          ref={area}
          className="ad-input ad-chat-composer__input"
          aria-label="prompt"
          rows={2}
          value={text}
          disabled={!running}
          placeholder={
            !running
              ? 'Start the agent to prompt it'
              : busy
                ? 'The agent is busy: Enter queues your prompt, Ctrl+Enter commands (stops the turn, runs it first)'
                : 'Prompt the agent (Enter to send, Shift+Enter for a new line)'
          }
          onChange={(e) => {
            setText(e.target.value);
            setActive(0);
          }}
          onKeyDown={(e) => {
            if (suggested.length && !e.nativeEvent.isComposing) {
              const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
              if (step) {
                e.preventDefault();
                setActive((shown + step + suggested.length) % suggested.length);
                return;
              }
              if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey && !e.ctrlKey && !e.metaKey)) {
                e.preventDefault();
                pick(suggested[shown]);
                return;
              }
              if (e.key === 'Escape') {
                e.preventDefault();
                setDismissed(text);
                return;
              }
            }
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void send(busy && (e.ctrlKey || e.metaKey) ? 'command' : 'queue');
            }
          }}
        />
        <div className="ad-chat-composer__buttons">
          {busy && (
            <Button variant="danger" onClick={() => void cancel()} title="Cancel the running turn">
              <Square size={14} /> Cancel
            </Button>
          )}
          {busy && (
            <Button
              className="ad-chat-composer__command"
              onClick={() => void send('command')}
              disabled={!running || !text.trim() || sending}
              title="Stop what the agent is doing and run this prompt first (Ctrl+Enter)"
            >
              <Zap size={14} /> Command
            </Button>
          )}
          <Button
            variant="primary"
            onClick={() => void send()}
            disabled={!running || !text.trim() || sending}
            title={busy ? 'Run this prompt after the current turn (default, Enter)' : 'Send (Enter)'}
          >
            <Send size={14} /> {busy ? 'Queue' : 'Send'}
          </Button>
        </div>
      </div>
    </div>
  );
}
