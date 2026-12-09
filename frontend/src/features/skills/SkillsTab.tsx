/** Inspector tab for agents and groups: assign skills and see the effective set with sources. */
import { useEffect, useMemo, useState } from 'react';
import { api, unwrap } from '../../api/client';
import type { GraphNode } from '../../api/types';
import { useDashboard } from '../../app/store';
import { Badge, Button, EmptyState, ErrorText, Row, Section, Select, Spinner, Stack } from '../../ui';
import { skillsApi, useSkills, wireSkillEvents, type EffectiveSkill } from './api';
import { LevelSkills } from './LevelSkills';

export function SkillsTab({ node }: { node: GraphNode }) {
  const skills = useSkills((s) => s.skills);
  const version = useSkills((s) => s.version);
  const refresh = useSkills((s) => s.refresh);
  const nodes = useDashboard((s) => s.nodes);
  const openView = useDashboard((s) => s.openView);
  const [effective, setEffective] = useState<EffectiveSkill[] | null>(null);
  const [adding, setAdding] = useState('');
  const [levels, setLevels] = useState(false);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    wireSkillEvents();
    if (!useSkills.getState().loaded) void refresh();
  }, [refresh]);

  // Refetch when this node, any ancestor or the repository changes.
  useEffect(() => {
    let live = true;
    skillsApi.effective(node.id).then(
      (e) => live && setEffective(e),
      (e) => live && setError(e),
    );
    return () => {
      live = false;
    };
  }, [node.id, nodes, version]);

  const own = node.skills;
  // Skills the node gets through another source (a group, its preset, every agent): shown as
  // included and never offered again.
  const inherited = useMemo(
    () => (effective ?? []).filter((e) => e.sources.some((src) => src.id !== node.id)),
    [effective, node.id],
  );
  const addable = useMemo(() => {
    const taken = new Set([...own, ...inherited.map((e) => e.name)]);
    return skills.filter((s) => !taken.has(s.name)).map((s) => ({ value: s.name, label: s.name }));
  }, [skills, own, inherited]);
  const sourceLabel = (src: EffectiveSkill['sources'][number]) =>
    src.id === node.id
      ? 'own'
      : src.kind === 'network'
        ? 'every agent (always included)'
        : src.kind === 'role'
          ? `${src.name} (comes and goes with the option)`
          : src.kind === 'shared'
            ? 'every project'
            : src.kind === 'project'
              ? `project ${src.name}`
              : `${src.kind} ${nodes[src.id]?.name ?? src.name}`;

  const setSkills = async (next: string[]) => {
    setError(null);
    try {
      const updated = await unwrap(
        api.PATCH('/api/nodes/{node_id}', { params: { path: { node_id: node.id } }, body: { skills: next } }),
      );
      useDashboard.setState((s) => ({ nodes: { ...s.nodes, [updated.id]: updated } }));
    } catch (e) {
      setError(e);
    }
  };

  return (
    <Stack gap={4}>
      <Section
        title={node.kind === 'group' ? 'Skills shared with all members' : 'Assigned skills'}
        actions={
          <Button size="sm" variant="ghost" onClick={() => openView('skills', {})}>
            Skill repository
          </Button>
        }
      >
        {own.length === 0 && <EmptyState>None assigned directly.</EmptyState>}
        <ul className="sk-assigned">
          {own.filter((name) => !inherited.some((e) => e.name === name)).map((name) => (
            <li key={name}>
              <button className="sk-link" onClick={() => openView('skills', { skill: name })}>
                {name}
              </button>
              <Button
                size="sm"
                variant="ghost"
                aria-label={`Remove ${name}`}
                onClick={() => setSkills(own.filter((s) => s !== name))}
              >
                Remove
              </Button>
            </li>
          ))}
        </ul>
        <Row>
          <Select
            aria-label="Skill to add"
            value={adding}
            onChange={(e) => setAdding(e.target.value)}
            options={[{ value: '', label: addable.length ? 'Add a skill…' : 'No more skills' }, ...addable]}
          />
          <Button
            size="sm"
            disabled={!adding}
            onClick={() => {
              void setSkills([...own, adding]);
              setAdding('');
            }}
          >
            Add
          </Button>
        </Row>
        {inherited.length > 0 && (
          <div className="sk-muted" data-testid="sk-included">
            Already included, cannot be added again:{' '}
            {inherited
              .map((e) => `${e.name} (${e.sources.filter((src) => src.id !== node.id).map(sourceLabel).join(', ')})`)
              .join('; ')}
            . Base skills apply to every agent and preset skills to every agent of that preset; neither
            can be removed for one agent. A role skill comes with the coordinator or manager option and
            goes away when the option is switched off.
          </div>
        )}
      </Section>
      <Section
        title="Project and every project"
        actions={
          <Button size="sm" variant="ghost" onClick={() => setLevels(!levels)}>
            {levels ? 'Done' : 'Edit'}
          </Button>
        }
      >
        {levels ? (
          <LevelSkills project={node.project} />
        ) : (
          <div className="sk-muted">Skills for every agent of the project or of every project; listed under Effective skills with their source.</div>
        )}
      </Section>
      <Section title="Effective skills">
        <ErrorText error={error} />
        {effective === null ? (
          <Spinner />
        ) : effective.length === 0 ? (
          <EmptyState>No skills.</EmptyState>
        ) : (
          <ul className="sk-effective">
            {effective.map((e) => (
              <li key={e.name}>
                <Row>
                  <button className="sk-link" onClick={() => openView('skills', { skill: e.name })}>
                    {e.name}
                  </button>
                  {e.missing && (
                    <Badge tone="danger" title="Assigned but not in the repository">
                      missing
                    </Badge>
                  )}
                  {e.sources.map((s) => (
                    <Badge key={`${s.kind}:${s.id}`} tone={s.id === node.id ? 'accent' : 'neutral'}>
                      {sourceLabel(s)}
                    </Badge>
                  ))}
                </Row>
                {e.description && <div className="sk-muted">{e.description}</div>}
              </li>
            ))}
          </ul>
        )}
      </Section>
    </Stack>
  );
}
