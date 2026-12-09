/**
 * A subagent opened from the canvas: its own transcript live, its prompt and answer, its
 * permission requests, Stop, and a message box that says plainly that the message goes through
 * the parent agent (there is no direct line to a subagent, PLAN.md 11.4.1).
 */
import { Bot, Send, Square } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { api, unwrap } from '../../api/client';
import { useDashboard } from '../../app/store';
import { Badge, Button, EmptyState, ErrorText, TextArea } from '../../ui';
import { ChatItemView } from '../chat/ChatItems';
import { buildTranscript } from '../chat/transcript';
import { useSubagents, type SubagentRelay } from './store';

const RELAY_TEXT: Record<SubagentRelay['state'], string> = {
  queued: 'waiting in the parent’s queue',
  handed_over: 'handed over to the parent',
  forwarded: 'passed on to the subagent by the parent',
  failed: 'not handed over',
};

export function SubagentView({ id }: { id: string }) {
  const sub = useSubagents((s) => s.byId[id]);
  const rows = useSubagents((s) => s.transcripts[id]);
  const parent = useDashboard((s) => (sub ? s.nodes[sub.parent_agent] : undefined));
  const parentSub = useSubagents((s) => (sub?.parent_subagent ? s.byId[sub.parent_subagent] : undefined));
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    void useSubagents.getState().loadTranscript(id).catch(setError);
  }, [id]);
  const transcript = useMemo(() => buildTranscript(rows ?? []), [rows]);

  if (!sub) return <EmptyState>This subagent is gone (its parent was deleted, or it was cleaned up).</EmptyState>;
  const live = sub.state === 'working' || sub.state === 'waiting';
  const parentName = parent?.name ?? 'the parent agent';

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };
  const answer = (requestId: string, choice: string) =>
    void run(() =>
      unwrap(
        api.POST('/api/subagents/{sub_id}/permission', {
          params: { path: { sub_id: id } },
          body: { request_id: requestId, choice },
        }),
      ),
    );
  const stop = () => void run(() => unwrap(api.POST('/api/subagents/{sub_id}/cancel', { params: { path: { sub_id: id } } })));
  const send = () =>
    void run(async () => {
      await unwrap(
        api.POST('/api/subagents/{sub_id}/message', { params: { path: { sub_id: id } }, body: { text } }),
      );
      setText('');
    });

  return (
    <div className="ad-subview" data-testid="subagent-view">
      <header className="ad-subview__head">
        <Bot size={18} aria-hidden />
        <div className="ad-subview__titles">
          <h2>{sub.title}</h2>
          <div className="ad-chat-faint">
            Subagent{sub.description ? ` (${sub.description})` : ''} inside the task of{' '}
            <button type="button" className="ad-link" onClick={() => useDashboard.getState().openView('chat', { agent: sub.parent_agent })}>
              {parentName}
            </button>
            {parentSub ? (
              <>
                , spawned by subagent{' '}
                <button type="button" className="ad-link" onClick={() => useDashboard.getState().openView('subagent', { id: parentSub.id })}>
                  {parentSub.title}
                </button>
              </>
            ) : null}
            {sub.background ? ', in the background' : ''}. It shares the parent’s task, files, skills and bridge.
          </div>
        </div>
        <Badge>{sub.state}</Badge>
        <Button
          size="sm"
          variant="danger"
          disabled={!live || !sub.can_cancel || busy}
          title={sub.can_cancel ? 'Stop this subagent' : 'The agent’s adapter cannot stop a single subagent; ask the parent instead'}
          onClick={stop}
        >
          <Square size={12} /> Stop
        </Button>
      </header>
      {sub.error ? <div className="ad-chat-error" role="alert">{sub.error}</div> : null}
      <details className="ad-subview__prompt" open={!rows?.length}>
        <summary>Instruction from its parent</summary>
        <pre>{sub.prompt || '(not reported)'}</pre>
      </details>
      {sub.result ? (
        <details className="ad-subview__prompt" open>
          <summary>Answer</summary>
          <pre>{sub.result}</pre>
        </details>
      ) : null}
      <div className="ad-subview__log">
        {transcript.items.length ? (
          transcript.items.map((item) => <ChatItemView key={item.key} item={item} onAnswer={answer} />)
        ) : (
          <EmptyState>Nothing reported yet.</EmptyState>
        )}
      </div>
      <footer className="ad-subview__compose">
        <p className="ad-subview__note" data-testid="subagent-relay-note">
          There is no direct line to a subagent. Your message goes to <strong>{parentName}</strong>, which is asked to pass it
          on unchanged (with its SendMessage tool). If {parentName} is busy it is steered into its running turn, otherwise it
          waits in its queue.
        </p>
        {sub.relays.length ? (
          <ul className="ad-subview__relays">
            {sub.relays.map((r) => (
              <li key={r.id} className={`ad-subview__relay ad-subview__relay--${r.state}`}>
                <span className="ad-subview__relay-text">{r.text}</span>
                <span className="ad-chat-faint" data-testid="relay-state">
                  {RELAY_TEXT[r.state]}
                  {r.via === 'steering' ? ' (into its running turn)' : ''}
                </span>
              </li>
            ))}
          </ul>
        ) : null}
        <TextArea
          value={text}
          rows={2}
          placeholder={`Message for ${sub.title}, sent through ${parentName}`}
          onChange={(e) => setText(e.target.value)}
        />
        <Button variant="primary" size="sm" disabled={!text.trim() || busy || parent?.kind !== 'agent'} onClick={send}>
          <Send size={12} /> Send through {parentName}
        </Button>
        <ErrorText error={error} />
      </footer>
    </div>
  );
}
