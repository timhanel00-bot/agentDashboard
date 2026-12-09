/**
 * The chat window of one agent (R16): transcript, composer with queue, permission prompts, and
 * the messages from and to other agents beside it.
 */
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { ArrowDown, ShieldAlert } from 'lucide-react';
import { api, unwrap } from '../../api/client';
import { isAgent } from '../../api/types';
import { useDashboard } from '../../app/store';
import { Button, EmptyState, ErrorText, Spinner } from '../../ui';
import { clampSize, ResizeHandle, useElementWidth, useStoredSize } from '../../ui/ResizeHandle';
import { ChatHeader } from './ChatHeader';
import { anchorId, ChatItemView, PermissionActions } from './ChatItems';
import { Composer, QueueList } from './Composer';
import { itemForSeq, locateMessage } from './locate';
import { MessagesSide } from './MessagesSide';
import { useChat, type AgentChat, type ChatMessage } from './store';
import { buildTranscript, type PermissionItem } from './transcript';
import './chat.css';

const LIVE = new Set(['idle', 'working', 'waiting', 'blocked']);
const EMPTY: AgentChat = {
  entries: [],
  hasMore: false,
  loadingOlder: false,
  loaded: false,
  queue: [],
  current: null,
  context: null,
  messages: [],
  messagesAvailable: false,
  error: null,
};
const SIDE_KEY = 'ad-chat-side';
const SIDE_WIDTH_KEY = 'ad-chat-side-width';
const SIDE_DEFAULT = 340;
const SIDE_MIN = 220;
/** The chat column never gets narrower than this; below it the Messages list moves under the chat. */
const CHAT_MIN = 300;

export function ChatPanel({ agentId, compact = false }: { agentId: string; compact?: boolean }) {
  const agent = useDashboard((s) => s.nodes[agentId]);
  const chat = useChat((s) => s.chats[agentId]) ?? EMPTY;
  const transcript = useMemo(() => buildTranscript(chat.entries), [chat.entries]);
  const [sideOpen, setSideOpen] = useState(() => !compact && localStorage.getItem(SIDE_KEY) !== 'closed');
  const [highlight, setHighlight] = useState<number | null>(null);
  const [answerError, setAnswerError] = useState<unknown>(null);
  const [answering, setAnswering] = useState(false);
  const [showJump, setShowJump] = useState(false);
  const log = useRef<HTMLDivElement>(null);
  const atBottom = useRef(true);
  const restore = useRef<{ height: number; top: number } | null>(null);
  const [bodyRef, bodyWidth] = useElementWidth<HTMLDivElement>();
  const [storedSide, setSideWidth, resetSideWidth] = useStoredSize(SIDE_WIDTH_KEY);
  // Side by side only when the chat keeps CHAT_MIN next to the narrowest Messages list.
  const stacked = bodyWidth > 0 && bodyWidth < CHAT_MIN + SIDE_MIN;
  const sideMax = bodyWidth > 0 ? bodyWidth - CHAT_MIN : SIDE_DEFAULT * 3;
  const sideWidth = clampSize(storedSide ?? SIDE_DEFAULT, SIDE_MIN, sideMax);

  useEffect(() => useChat.getState().attach(agentId), [agentId]);

  // Keep the view pinned to the bottom while the user is there; keep the position on prepend.
  useLayoutEffect(() => {
    const el = log.current;
    if (!el) return;
    if (restore.current) {
      el.scrollTop = restore.current.top + (el.scrollHeight - restore.current.height);
      restore.current = null;
    } else if (atBottom.current) {
      el.scrollTop = el.scrollHeight;
    }
  }, [transcript]);

  const loadOlder = useCallback(async () => {
    const el = log.current;
    if (el) restore.current = { height: el.scrollHeight, top: el.scrollTop };
    const loaded = await useChat.getState().loadOlder(agentId);
    if (!loaded) restore.current = null;
    return loaded;
  }, [agentId]);

  const onScroll = () => {
    const el = log.current;
    if (!el) return;
    atBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
    setShowJump(!atBottom.current);
    if (el.scrollTop < 60 && chat.hasMore && !chat.loadingOlder) void loadOlder();
  };

  const scrollToBottom = () => {
    const el = log.current;
    if (el) el.scrollTop = el.scrollHeight;
    atBottom.current = true;
    setShowJump(false);
  };

  const flash = (seq: number) => {
    const items = buildTranscript(useChat.getState().chats[agentId]?.entries ?? []).items;
    const item = itemForSeq(items, seq);
    if (!item) return;
    setHighlight(item.seq);
    setTimeout(() => setHighlight((h) => (h === item.seq ? null : h)), 2500);
    atBottom.current = false;
    requestAnimationFrame(() =>
      document.getElementById(anchorId(agentId, item.seq))?.scrollIntoView?.({ block: 'center', behavior: 'smooth' }),
    );
  };

  /** Show where a message happened, loading older pages until the transcript reaches it. */
  const jumpToMessage = async (message: ChatMessage) => {
    for (let page = 0; page < 50; page++) {
      const current = useChat.getState().chats[agentId];
      const seq = locateMessage(buildTranscript(current?.entries ?? []).items, message, agentId);
      const oldest = current?.entries[0]?.ts;
      const reaches = oldest !== undefined && Date.parse(oldest) <= Date.parse(message.created_at);
      if ((seq !== null && reaches) || !current?.hasMore) {
        if (seq !== null) flash(seq);
        return;
      }
      if (!(await loadOlder())) return;
    }
  };

  const answer = async (requestId: string, choice: string) => {
    setAnswerError(null);
    setAnswering(true);
    try {
      await unwrap(
        api.POST('/api/agents/{agent_id}/permission', {
          params: { path: { agent_id: agentId } },
          body: { request_id: requestId, choice },
        }),
      );
    } catch (err) {
      setAnswerError(err);
    } finally {
      setAnswering(false);
    }
  };

  if (!isAgent(agent)) return <EmptyState>Not an agent.</EmptyState>;
  const live = LIVE.has(agent.state);
  const busy = live && (agent.state === 'working' || agent.state === 'waiting' || transcript.inTurn || !!chat.current);
  const pending = live
    ? transcript.items.filter((i): i is PermissionItem => i.type === 'permission' && transcript.pending.includes(i.id))
    : [];

  const toggleSide = () => {
    localStorage.setItem(SIDE_KEY, sideOpen ? 'closed' : 'open');
    setSideOpen(!sideOpen);
  };

  return (
    <div className={`ad-chat ${compact ? 'ad-chat--compact' : ''}`}>
      <ChatHeader agent={agent} context={chat.context} live={live} sideOpen={sideOpen} onToggleSide={toggleSide} />
      <div className={`ad-chat-body ${stacked ? 'ad-chat-body--stacked' : 'ad-chat-body--split'}`} ref={bodyRef}>
        <div className="ad-chat-main">
          <div className="ad-chat-log" ref={log} onScroll={onScroll} aria-label="transcript" role="log">
            <div className="ad-chat-log__inner">
              {chat.hasMore && (
                <div className="ad-chat-older">
                  <Button size="sm" variant="ghost" disabled={chat.loadingOlder} onClick={() => void loadOlder()}>
                    {chat.loadingOlder ? <Spinner /> : 'Load earlier messages'}
                  </Button>
                </div>
              )}
              {!chat.loaded && <Spinner />}
              {chat.loaded && transcript.items.length === 0 && (
                <EmptyState>
                  {live ? 'No conversation yet. Prompt the agent below.' : 'No conversation yet. Start the agent to prompt it.'}
                </EmptyState>
              )}
              {transcript.items.map((item) => (
                <div
                  key={item.key}
                  id={anchorId(agentId, item.seq)}
                  className={`ad-chat-item ad-chat-item--${item.type}${highlight === item.seq ? ' ad-chat-item--highlight' : ''}`}
                >
                  <ChatItemView item={item} onAnswer={(id, choice) => void answer(id, choice)} />
                </div>
              ))}
              {agent.state === 'working' && (
                <div className="ad-chat-working" aria-live="polite">
                  <Spinner /> <span className="ad-chat-faint">working…</span>
                </div>
              )}
              <ErrorText error={chat.error} />
            </div>
          </div>
          {showJump && (
            <Button size="sm" className="ad-chat-jump" onClick={scrollToBottom} aria-label="Scroll to latest">
              <ArrowDown size={14} /> Latest
            </Button>
          )}
          {pending.length > 0 && (
            <div className="ad-chat-pending" role="alert">
              {pending.map((p) => (
                <div key={p.id} className="ad-chat-pending__item">
                  <ShieldAlert size={15} aria-hidden />
                  <span className="ad-chat-pending__title">
                    {agent.name} asks for permission: <strong>{p.title}</strong>
                  </span>
                  <PermissionActions item={p} busy={answering} onAnswer={(id, choice) => void answer(id, choice)} />
                </div>
              ))}
            </div>
          )}
          <ErrorText error={answerError} />
          <QueueList agentId={agentId} queue={chat.queue} current={busy ? chat.current : null} />
          <Composer agentId={agentId} running={live} busy={busy} onSent={scrollToBottom} />
        </div>
        {sideOpen && !stacked && (
          <ResizeHandle
            label="Resize messages list"
            size={sideWidth}
            min={SIDE_MIN}
            max={sideMax}
            direction={-1}
            onChange={setSideWidth}
            onReset={resetSideWidth}
          />
        )}
        {sideOpen && (
          <MessagesSide
            width={stacked ? undefined : sideWidth}
            agentId={agentId}
            messages={chat.messages}
            available={chat.messagesAvailable}
            onJump={(m) => void jumpToMessage(m)}
          />
        )}
      </div>
    </div>
  );
}
