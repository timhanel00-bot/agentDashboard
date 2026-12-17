/** Chat header: agent state, context usage with auto-compaction settings, lifecycle actions. */
import { useState } from 'react';
import { Minimize2, PanelRight, Play, Power, Settings2 } from 'lucide-react';
import { startAgent } from '../../app/startAgent';
import { api, unwrap } from '../../api/client';
import type { AgentNode } from '../../api/types';
import { Button, Checkbox, ErrorText, StateBadge, TextInput } from '../../ui';
import { formatTokens } from './ChatItems';
import type { ContextUsage } from './store';

export function ContextMeter({ context }: { context: ContextUsage | null }) {
  if (!context) return null;
  const pct = Math.min(100, Math.round(context.ratio * 100));
  const tone = context.ratio >= context.threshold ? 'danger' : context.ratio >= context.threshold * 0.8 ? 'warning' : 'ok';
  const title =
    `${context.used.toLocaleString()} of ${context.size.toLocaleString()} tokens` +
    (context.estimated ? ' (estimated from the transcript size; the runtime reports no usage)' : '') +
    (context.enabled ? `; auto-compaction at ${Math.round(context.threshold * 100)} %` : '; auto-compaction off');
  return (
    <div className={`ad-chat-meter ad-chat-meter--${tone}`} title={title} aria-label={`context ${pct} percent used`}>
      <div className="ad-chat-meter__bar">
        <div className="ad-chat-meter__fill" style={{ width: `${pct}%` }} />
        {context.enabled && <div className="ad-chat-meter__threshold" style={{ left: `${context.threshold * 100}%` }} />}
      </div>
      <span className="ad-chat-meter__label">
        {context.estimated ? '~' : ''}
        {formatTokens(context.used)} / {formatTokens(context.size)} ({pct} %)
      </span>
      {context.scheduled && <span className="ad-chat-faint">compaction scheduled</span>}
    </div>
  );
}

function CompactSettings({ agent, onDone }: { agent: AgentNode; onDone: () => void }) {
  const current = agent.options.autocompact;
  const [enabled, setEnabled] = useState(current.enabled);
  const [threshold, setThreshold] = useState(String(Math.round(current.threshold * 100)));
  const [error, setError] = useState<unknown>(null);
  const save = async () => {
    const value = Number(threshold);
    if (!Number.isFinite(value) || value <= 0 || value > 100) {
      setError(new Error('Threshold must be between 1 and 100 %'));
      return;
    }
    try {
      await unwrap(
        api.PATCH('/api/nodes/{node_id}', {
          params: { path: { node_id: agent.id } },
          body: { options: { ...agent.options, autocompact: { enabled, threshold: value / 100 } } },
        }),
      );
      onDone();
    } catch (err) {
      setError(err);
    }
  };
  return (
    <div className="ad-chat-settings" role="dialog" aria-label="auto-compaction settings">
      <Checkbox label="Compact automatically" checked={enabled} onChange={setEnabled} />
      <label className="ad-chat-settings__row">
        <span>when context passes</span>
        <TextInput
          type="number"
          min={1}
          max={100}
          value={threshold}
          aria-label="threshold percent"
          onChange={(e) => setThreshold(e.target.value)}
          className="ad-chat-settings__number"
        />
        <span>%</span>
      </label>
      <p className="ad-chat-faint ad-chat-settings__hint">
        Runs at the end of a turn, before the next queued prompt. Without usage reports from the runtime the
        context is estimated from the transcript size.
      </p>
      <ErrorText error={error} />
      <div className="ad-chat-settings__actions">
        <Button size="sm" onClick={onDone}>
          Close
        </Button>
        <Button size="sm" variant="primary" onClick={() => void save()}>
          Save
        </Button>
      </div>
    </div>
  );
}

export function ChatHeader({
  agent,
  context,
  live,
  sideOpen,
  onToggleSide,
}: {
  agent: AgentNode;
  context: ContextUsage | null;
  live: boolean;
  sideOpen: boolean;
  onToggleSide: () => void;
}) {
  const [error, setError] = useState<unknown>(null);
  const [settings, setSettings] = useState(false);
  const [pending, setPending] = useState(false);
  const call = async (fn: () => Promise<unknown>) => {
    setError(null);
    setPending(true);
    try {
      await fn();
    } catch (err) {
      setError(err);
    } finally {
      setPending(false);
    }
  };
  const path = { params: { path: { agent_id: agent.id } } };
  return (
    <div className="ad-chat-header">
      <div className="ad-chat-header__main">
        <strong className="ad-chat-header__name">{agent.name}</strong>
        <StateBadge state={agent.state} />
        {live && agent.session_cli && <span className="ad-chat-faint">Provider {agent.session_cli}</span>}
        {live && agent.session_cli && agent.session_cli !== agent.agent_cli && (
          <span className="ad-chat-faint">Switch to {agent.agent_cli} pending</span>
        )}
        {agent.unrestricted && <span className="ad-chat-faint">unrestricted</span>}
        {agent.options.plan_mode && <span className="ad-chat-faint">plan mode</span>}
        <ContextMeter context={context} />
        <div className="ad-chat-header__actions">
          <div className="ad-chat-header__popover">
            <Button size="sm" variant="ghost" icon aria-label="Auto-compaction settings" title="Auto-compaction settings" onClick={() => setSettings(!settings)}>
              <Settings2 size={15} />
            </Button>
            {settings && <CompactSettings agent={agent} onDone={() => setSettings(false)} />}
          </div>
          <Button
            size="sm"
            disabled={!live || pending}
            title="Compact the context now (deferred to the end of a running turn)"
            onClick={() => void call(() => unwrap(api.POST('/api/agents/{agent_id}/compact', path)))}
          >
            <Minimize2 size={14} /> Compact
          </Button>
          {live ? (
            <Button size="sm" disabled={pending} onClick={() => void call(() => unwrap(api.POST('/api/agents/{agent_id}/stop', path)))}>
              <Power size={14} /> Stop
            </Button>
          ) : (
            <Button
              size="sm"
              variant="primary"
              disabled={pending || agent.state === 'starting'}
              onClick={() => void call(() => startAgent(agent.id))}
            >
              <Play size={14} /> Start
            </Button>
          )}
          <Button size="sm" variant={sideOpen ? 'primary' : 'ghost'} icon aria-label="Toggle messages" title="Messages beside the chat" onClick={onToggleSide}>
            <PanelRight size={15} />
          </Button>
        </div>
      </div>
      <ErrorText error={error} />
    </div>
  );
}
