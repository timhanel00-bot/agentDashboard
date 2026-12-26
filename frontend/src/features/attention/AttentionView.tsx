/** Attention list (drawer) and its header count badge. */
import { CircleAlert, CircleArrowUp, CircleHelp, FolderGit2, FolderKey, GitPullRequestArrow, KeyRound, Network, OctagonAlert, Server, ToggleLeft, Trash2, type LucideIcon } from 'lucide-react';
import { useEffect, useState } from 'react';
import type { GraphNode } from '../../api/types';
import { useDashboard } from '../../app/store';
import { isSetupError, SetUpTerokButton, SignInButton } from '../../app/repair';
import { isVaultError, UnlockVaultButton } from '../../app/vault';
import { Button, EmptyState, ErrorText, Select } from '../../ui';
import { CleanupActions } from '../board/Cleanup';
import { BridgeRequestActions } from '../bridge/BridgeRequests';
import { FolderRequestActions } from '../bridge/FolderRequests';
import { useCanvas } from '../canvas/canvasStore';
import { ProgramActions } from '../programs/ProgramActions';
import { ChangeRequestActions } from '../repos/Changes';
import { ForgeRequestActions } from '../repos/ForgeRequests';
import { PublishRequestActions } from '../repos/Requests';
import { RoleActions, withoutRepo } from '../repos/RepoRole';
import { OptionActions } from './OptionActions';
import { openItems, useAttention, useItemAgent, type AttentionItem } from './store';
import './attention.css';

const KINDS: Record<string, { icon: LucideIcon; label: string }> = {
  blocker: { icon: OctagonAlert, label: 'Blocker' },
  question: { icon: CircleHelp, label: 'Question' },
  permission: { icon: KeyRound, label: 'Permission' },
  error: { icon: CircleAlert, label: 'Error' },
  publish: { icon: GitPullRequestArrow, label: 'Publish' },
  change: { icon: GitPullRequestArrow, label: 'Pull request' },
  forge: { icon: FolderGit2, label: 'Forge repository' },
  option: { icon: ToggleLeft, label: 'Option' },
  role: { icon: GitPullRequestArrow, label: 'Push waits' },
  fanout: { icon: Network, label: 'Fan-out' },
  bridge: { icon: Server, label: 'Compute request' },
  folder: { icon: FolderKey, label: 'Cluster folder' },
  cleanup: { icon: Trash2, label: 'Task done' },
  signin: { icon: KeyRound, label: 'Sign-in' },
  update: { icon: CircleArrowUp, label: 'Update' },
};

export function relativeTime(iso: string, now = Date.now()): string {
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return '';
  const s = Math.max(0, Math.round((now - t) / 1000));
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}

/** Load once and again on every reconnect of the event stream. */
function useAttentionLoaded() {
  const connection = useDashboard((s) => s.connection);
  const load = useAttention((s) => s.load);
  useEffect(() => {
    if (connection === 'open') void load();
  }, [connection, load]);
}

export function AttentionBadge() {
  useAttentionLoaded();
  const count = useAttention((s) => openItems(s.items).length);
  if (!count) return null;
  return (
    <span className="ad-attention-count" aria-label={`${count} open`}>
      {count}
    </span>
  );
}

/** Open the agent's project, select it and show the scope it lives in (an open area gives way). */
export async function revealAgent(agentId: string, project = '') {
  if (project && project !== useDashboard.getState().projectId) await useDashboard.getState().setProject(project);
  const { nodes, select, area, openArea } = useDashboard.getState();
  const node = nodes[agentId] as GraphNode | undefined;
  if (!node) return;
  if (area) openArea(null);
  const parent = node.parent ?? null;
  const grand = parent ? ((nodes[parent] as GraphNode | undefined)?.parent ?? null) : null;
  useCanvas.getState().enter(parent, grand);
  select(agentId);
}

/** One item with its actions; `project` names the project it belongs to where several are listed. */
export function AttentionRow({ item, agentName, project }: { item: AttentionItem; agentName?: string; project?: string }) {
  const agent = useItemAgent(item);
  const resolve = useAttention((s) => s.resolve);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const kind = KINDS[item.kind] ?? { icon: CircleAlert, label: item.kind };
  const Icon = kind.icon;
  return (
    <li className="ad-attention__item" data-kind={item.kind}>
      <span className="ad-attention__icon">
        <Icon size={16} />
      </span>
      <div className="ad-attention__body">
        <div className="ad-attention__head">
          <span className="ad-attention__kind">{kind.label}</span>
          {item.kind !== 'update' && (
            <button
              type="button"
              className="ad-attention__agent"
              onClick={() => void revealAgent(item.agent, item.project)}
              disabled={!agent}
              title={agent ? 'Show this agent on the canvas' : 'Agent no longer exists'}
            >
              {agent?.name ?? agentName ?? item.agent}
            </button>
          )}
          {project && <span className="ad-attention__project">{project}</span>}
          <span className="ad-spacer" />
          <time className="ad-attention__time" dateTime={item.created_at} title={item.created_at}>
            {relativeTime(item.created_at)}
          </time>
        </div>
        {item.kind === 'publish' ? (
          <PublishRequestActions
            itemId={item.id}
            summary={<div className="ad-attention__summary">{item.summary}</div>}
          />
        ) : item.kind === 'change' ? (
          <ChangeRequestActions
            itemId={item.id}
            summary={<div className="ad-attention__summary">{item.summary}</div>}
          />
        ) : item.kind === 'forge' ? (
          <ForgeRequestActions
            itemId={item.id}
            summary={<div className="ad-attention__summary">{item.summary}</div>}
          />
        ) : (
          <div className="ad-attention__summary">{item.kind === 'role' ? withoutRepo(item.summary) : item.summary}</div>
        )}
        {isVaultError(item.summary) && agent?.kind === 'agent' && agent.state === 'error' && <UnlockVaultButton />}
        {isSetupError(item.summary) && <SetUpTerokButton />}
        {item.kind === 'signin' && agent?.kind === 'agent' && <SignInButton agent={agent} />}
        {item.kind === 'option' && <OptionActions agent={agent} summary={item.summary} />}
        {item.kind === 'role' && <RoleActions summary={item.summary} />}
        {item.kind === 'bridge' && <BridgeRequestActions itemId={item.id} />}
        {item.kind === 'folder' && <FolderRequestActions itemId={item.id} />}
        {item.kind === 'cleanup' && <CleanupActions itemId={item.id} />}
        {item.kind === 'update' && <ProgramActions itemId={item.id} />}
        <ErrorText error={error} />
      </div>
      {/* Keep and Discard answer these: no second button for the same. */}
      {item.kind !== 'cleanup' && item.kind !== 'update' && (
        <Button
          size="sm"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            setError(null);
            try {
              await resolve(item.id);
            } catch (err) {
              setError(err);
            } finally {
              setBusy(false);
            }
          }}
        >
          Resolve
        </Button>
      )}
    </li>
  );
}

export function AttentionView() {
  useAttentionLoaded();
  const items = useAttention((s) => s.items);
  const available = useAttention((s) => s.available);
  const loaded = useAttention((s) => s.loaded);
  const projects = useDashboard((s) => s.projects);
  const chosen = useAttention((s) => s.project);
  const names = Object.fromEntries(projects.map((p) => [p.id, p.name]));
  const project = chosen in names ? chosen : ''; // a deleted project gives way to all
  const count = (id: string) => openItems(items, id).length;
  const label = (name: string, id: string) => (count(id) ? `${name} (${count(id)})` : name);
  const open = openItems(items, project);
  return (
    <>
      {projects.length > 1 && (
        <div className="ad-attention__bar">
          <Select
            aria-label="Project"
            value={project}
            onChange={(e) => useAttention.setState({ project: e.target.value })}
            options={[{ value: '', label: label('All projects', '') }, ...projects.map((p) => ({ value: p.id, label: label(p.name, p.id) }))]}
          />
        </div>
      )}
      {open.length ? (
        <ul className="ad-attention">
          {open.map((item) => (
            <AttentionRow key={item.id} item={item} project={project || projects.length < 2 ? undefined : names[item.project]} />
          ))}
        </ul>
      ) : (
        <EmptyState>
          {loaded && !available
            ? 'Attention items appear here once the messaging service is available.'
            : project
              ? 'Nothing needs you in this project right now.'
              : 'Nothing needs you right now.'}
        </EmptyState>
      )}
    </>
  );
}
