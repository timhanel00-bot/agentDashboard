/** Rendering of chat items: prompts, markdown text, thoughts, tool rows, permissions, markers. */
import { memo, useState, type ReactNode } from 'react';
import Markdown from 'react-markdown';
import {
  AlarmClock,
  Brain,
  ChevronDown,
  ChevronRight,
  CircleAlert,
  Cog,
  Minimize2,
  Network,
  ShieldAlert,
  User,
  Wrench,
} from 'lucide-react';
import { Badge, Button } from '../../ui';
import {
  formatValue,
  preview,
  SOURCE_LABEL,
  type ChatItem,
  type CompactionItem,
  type PermissionItem,
  type PromptItem,
  type ToolItem,
} from './transcript';

export function anchorId(agentId: string, seq: number): string {
  return `chat-${agentId}-${seq}`;
}

export function formatTokens(n: number | null | undefined): string {
  if (n === null || n === undefined) return '?';
  return n >= 1000 ? `${(n / 1000).toFixed(n >= 10000 ? 0 : 1)}k` : String(n);
}

function time(ts: string): string {
  const date = new Date(ts);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

const SOURCE_ICON = { user: User, message: Network, wake: AlarmClock, system: Cog };

function Prompt({ item }: { item: PromptItem }) {
  const Icon = SOURCE_ICON[item.source] ?? User;
  const own = item.source === 'user';
  return (
    <div className={`ad-chat-prompt ad-chat-prompt--${item.source}`}>
      <div className="ad-chat-prompt__meta">
        <Icon size={13} aria-hidden />
        <span>{SOURCE_LABEL[item.source] ?? item.source}</span>
        <span className="ad-chat-faint">{time(item.ts)}</span>
      </div>
      <div className={own ? 'ad-chat-prompt__text' : 'ad-chat-prompt__text ad-chat-prompt__text--other'}>{item.text}</div>
    </div>
  );
}

export const MarkdownText = memo(function MarkdownText({ text }: { text: string }) {
  return (
    <div className="ad-chat-md">
      <Markdown
        components={{
          a: ({ children, href }) => (
            <a href={href} target="_blank" rel="noreferrer noopener">
              {children}
            </a>
          ),
        }}
      >
        {text}
      </Markdown>
    </div>
  );
});

function Collapsible({
  icon,
  label,
  summary,
  className,
  defaultOpen = false,
  children,
}: {
  icon: ReactNode;
  label: ReactNode;
  summary?: ReactNode;
  className?: string;
  defaultOpen?: boolean;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className={`ad-chat-row ${className ?? ''}`}>
      <button type="button" className="ad-chat-row__head" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? <ChevronDown size={14} aria-hidden /> : <ChevronRight size={14} aria-hidden />}
        {icon}
        <span className="ad-chat-row__label">{label}</span>
        {!open && summary && <span className="ad-chat-row__summary">{summary}</span>}
      </button>
      {open && <div className="ad-chat-row__body">{children}</div>}
    </div>
  );
}

const STATUS_TONE: Record<string, 'success' | 'danger' | 'warning' | 'neutral'> = {
  completed: 'success',
  failed: 'danger',
  in_progress: 'warning',
  pending: 'neutral',
};

function Tool({ item }: { item: ToolItem }) {
  const input = formatValue(item.input);
  const output = formatValue(item.output);
  return (
    <Collapsible
      className="ad-chat-tool"
      icon={<Wrench size={13} aria-hidden />}
      label={item.title}
      summary={
        <>
          <Badge tone={STATUS_TONE[item.status] ?? 'neutral'}>{item.status.replace('_', ' ')}</Badge>
          {preview(item.output, 80) && <span className="ad-chat-faint"> {preview(item.output, 80)}</span>}
        </>
      }
    >
      <div className="ad-chat-tool__status">
        <Badge tone={STATUS_TONE[item.status] ?? 'neutral'}>{item.status.replace('_', ' ')}</Badge>
        <span className="ad-chat-faint">{item.kind}</span>
      </div>
      {input && (
        <>
          <div className="ad-chat-faint">Input</div>
          <pre className="ad-chat-pre">{input}</pre>
        </>
      )}
      {output && (
        <>
          <div className="ad-chat-faint">Output</div>
          <pre className="ad-chat-pre">{output}</pre>
        </>
      )}
      {!input && !output && <div className="ad-chat-faint">No input or output reported.</div>}
    </Collapsible>
  );
}

export function PermissionActions({
  item,
  onAnswer,
  busy,
}: {
  item: PermissionItem;
  onAnswer: (requestId: string, choice: string) => void;
  busy?: boolean;
}) {
  return (
    <div className="ad-chat-permission__actions">
      {item.options.map((option) => (
        <Button
          key={option.id}
          size="sm"
          disabled={busy}
          variant={option.kind?.startsWith('allow') ? 'primary' : option.kind?.startsWith('reject') ? 'danger' : 'default'}
          onClick={() => onAnswer(item.id, option.id)}
        >
          {option.label || option.id}
        </Button>
      ))}
    </div>
  );
}

function Permission({ item, onAnswer }: { item: PermissionItem; onAnswer: (requestId: string, choice: string) => void }) {
  const label = item.options.find((o) => o.id === item.choice)?.label ?? item.choice;
  return (
    <div className={`ad-chat-permission ${item.choice === undefined ? 'ad-chat-permission--pending' : ''}`}>
      <div className="ad-chat-permission__title">
        <ShieldAlert size={14} aria-hidden />
        <span>Permission: {item.title}</span>
      </div>
      {item.choice === undefined ? (
        <PermissionActions item={item} onAnswer={onAnswer} />
      ) : (
        <div className="ad-chat-faint">{item.choice === null ? 'No longer pending (the turn ended)' : `Answered: ${label}`}</div>
      )}
    </div>
  );
}

function Compaction({ item }: { item: CompactionItem }) {
  const before = item.before ? `${formatTokens(item.before.used)}${item.before.estimated ? ' (estimated)' : ''}` : '';
  const after = item.after?.used !== undefined && item.after?.used !== null ? formatTokens(item.after.used) : '';
  const text =
    item.status === 'scheduled'
      ? 'Compaction scheduled for the end of this turn'
      : item.status === 'started'
        ? `Compacting context${before ? ` (${before} tokens)` : ''}…`
        : item.status === 'failed'
          ? `Compaction failed: ${item.error ?? 'unknown error'}`
          : `Context compacted${before ? `: ${before}` : ''}${after ? ` → ${after} tokens` : ''}`;
  return (
    <div className={`ad-chat-marker ad-chat-marker--compaction ad-chat-marker--${item.status}`} role="separator">
      <Minimize2 size={13} aria-hidden />
      <span>
        {item.trigger === 'auto' ? 'Auto' : 'Manual'}: {text}
      </span>
    </div>
  );
}

export function ChatItemView({
  item,
  onAnswer,
}: {
  item: ChatItem;
  onAnswer: (requestId: string, choice: string) => void;
}) {
  switch (item.type) {
    case 'prompt':
      return <Prompt item={item} />;
    case 'text':
      return <MarkdownText text={item.text} />;
    case 'thought':
      return (
        <Collapsible
          className="ad-chat-thought"
          icon={<Brain size={13} aria-hidden />}
          label="Thinking"
          summary={<span className="ad-chat-faint">{preview(item.text, 90)}</span>}
        >
          <div className="ad-chat-thought__text">{item.text}</div>
        </Collapsible>
      );
    case 'tool':
      return <Tool item={item} />;
    case 'permission':
      return <Permission item={item} onAnswer={onAnswer} />;
    case 'compaction':
      return <Compaction item={item} />;
    case 'error':
      return (
        <div className="ad-chat-error" role="alert">
          <CircleAlert size={14} aria-hidden />
          <span>{item.message}</span>
        </div>
      );
    case 'turn_end':
      return (
        <div className={`ad-chat-turn-end ${item.stopReason !== 'end_turn' ? 'ad-chat-turn-end--abnormal' : ''}`} role="separator">
          <span>{item.stopReason === 'end_turn' ? 'turn ended' : `turn ended: ${item.stopReason}`}</span>
          <span className="ad-chat-faint">{time(item.ts)}</span>
        </div>
      );
  }
}
