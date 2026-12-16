/** Inspector "Group" tab: name, members (select, move out) and the channels reaching it. */
import { LogOut, Plug, Users } from 'lucide-react';
import { useMemo, useState } from 'react';
import { isGroup, type Edge, type GraphNode, type GroupNode } from '../../api/types';
import { useDashboard } from '../../app/store';
import { Badge, Button, EmptyState, ErrorText, Field, Row, Section, TextInput, Topic } from '../../ui';
import { moveNode, renameNode, setGroupModel } from '../canvas/actions';
import { useInherited } from '../../app/CreateAgentDialog';
import { useModelCatalogue } from '../models/catalogue';
import { ModelPicker, modelLabel, thinkingLabel } from '../models/ModelPicker';
import { useCanvas } from '../canvas/canvasStore';
import { ScopeBridges } from '../bridge/ScopeBridges';
import { childrenOf, derivePorts } from '../canvas/model';

export function GroupSettings({ node }: { node: GraphNode }) {
  if (!isGroup(node)) return null;
  return <GroupForm key={node.id} group={node} />;
}

function GroupForm({ group }: { group: GroupNode }) {
  const nodes = useDashboard((s) => s.nodes) as Record<string, GraphNode>;
  const edges = useDashboard((s) => s.edges);
  const channels = useDashboard((s) => s.channels);
  const select = useDashboard((s) => s.select);
  const scope = useCanvas((s) => s.scope);
  const enter = useCanvas((s) => s.enter);
  const [name, setName] = useState(group.name);
  const inherited = useInherited(group.project, group.parent);
  const catalogue = useModelCatalogue();
  const [error, setError] = useState<unknown>(null);
  const members = useMemo(() => childrenOf(Object.values(nodes), group.id), [nodes, group.id]);
  const ports = useMemo(() => derivePorts(group, Object.values(edges) as Edge[], channels), [group, edges, channels]);

  const run = async (p: Promise<unknown>) => {
    setError(null);
    try {
      await p;
    } catch (err) {
      setError(err);
    }
  };

  return (
    <>
      <Section title="Group">
        <form
          className="ad-row"
          onSubmit={(e) => {
            e.preventDefault();
            if (name.trim() && name.trim() !== group.name) void run(renameNode(group.id, name.trim()));
          }}
        >
          <Field label="Name">
            {(id) => <TextInput id={id} value={name} onChange={(e) => setName(e.target.value)} />}
          </Field>
          <Button type="submit" size="sm" className="ad-settings__inline-save" disabled={!name.trim() || name.trim() === group.name}>
            Rename
          </Button>
        </form>
        {scope !== group.id && (
          <Button size="sm" onClick={() => enter(group.id, group.parent ?? null)}>
            <Users size={13} /> Expand group
          </Button>
        )}
      </Section>
      <Section title="Model and thinking level">
        <p className="ad-muted">For the agents inside that inherit them, groups inside included unless they set their own. Agents take a change at their next start.</p>
        <ModelPicker
          value={{
            agent_cli: group.agent_cli ?? inherited.agent_cli,
            model: group.agent_cli ? (group.model ?? null) : inherited.model,
            thinking: group.thinking ?? inherited.thinking,
          }}
          cliDefault={false}
          modelInherit={{
            inherited: !group.agent_cli,
            label: `${modelLabel(catalogue, inherited.agent_cli, inherited.model)} (${inherited.modelFrom})`,
            onInherit: () => void run(setGroupModel(group.id, { agent_cli: null })),
          }}
          thinkingInherit={{
            inherited: !group.thinking,
            label: `${thinkingLabel(inherited.thinking)} (${inherited.thinkingFrom})`,
            onInherit: () => void run(setGroupModel(group.id, { thinking: null })),
          }}
          onChange={(c) => {
            if (c.agent_cli !== undefined || c.model !== undefined)
              void run(setGroupModel(group.id, {
                agent_cli: c.agent_cli ?? group.agent_cli ?? inherited.agent_cli,
                model: c.model !== undefined ? c.model : c.agent_cli ? null : (group.model ?? inherited.model),
              }));
            if (c.thinking !== undefined) void run(setGroupModel(group.id, { thinking: c.thinking }));
          }}
        />
      </Section>
      <Section title={`Members (${members.length})`}>
        {!members.length && <EmptyState>Drop agents onto this group to add them.</EmptyState>}
        <ul className="ad-member-list">
          {members.map((m) => (
            <li key={m.id}>
              <button
                type="button"
                className="ad-member-list__name"
                onClick={() => {
                  enter(group.id, group.parent ?? null);
                  select(m.id);
                }}
              >
                {m.kind === 'agent' ? (
                  <span className="ad-dot" style={{ background: `var(--state-${m.state})` }} />
                ) : (
                  <Users size={12} />
                )}
                {m.name}
              </button>
              {m.kind === 'agent' && <span className="ad-muted ad-member-list__meta">{m.state}</span>}
              <button
                type="button"
                className="ad-icon-btn"
                title={`Move ${m.name} out of ${group.name}`}
                aria-label={`Move ${m.name} out`}
                onClick={() => void run(moveNode(m.id, group.parent ?? null))}
              >
                <LogOut size={13} />
              </button>
            </li>
          ))}
        </ul>
        {members.length > 0 && (
          <div className="ad-muted ad-settings__note">A group left with one member dissolves.</div>
        )}
      </Section>
      <Topic title="Bridges">
        <ScopeBridges scope={`node:${group.id}`} kind="group" />
      </Topic>
      <Section title="Ports">
        {!ports.length && <div className="ad-muted">No channel reaches this group from outside.</div>}
        {ports.map((p) => (
          <Row key={p.channel}>
            <Plug size={13} className="ad-muted" />
            <span>{p.channelName}</span>
            <span className="ad-spacer" />
            {p.connected ? <Badge tone="success">wired</Badge> : <Badge tone="warning">delivers to nobody</Badge>}
          </Row>
        ))}
      </Section>
      <ErrorText error={error} />
    </>
  );
}
