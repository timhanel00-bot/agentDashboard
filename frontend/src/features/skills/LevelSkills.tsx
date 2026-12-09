/**
 * Skills assigned at the project level (every agent of the project) and the shared level (every
 * agent of every project), PLAN.md 11.3.
 */
import { useEffect, useState } from 'react';
import { api, unwrap } from '../../api/client';
import { useDashboard } from '../../app/store';
import { Button, ErrorText, Row, Select } from '../../ui';
import { useSkills } from './api';

type Scope = { kind: 'shared' } | { kind: 'project'; id: string };

function load(scope: Scope) {
  return scope.kind === 'shared'
    ? unwrap(api.GET('/api/skill-levels/shared'))
    : unwrap(api.GET('/api/skill-levels/project/{project_id}', { params: { path: { project_id: scope.id } } }));
}

function save(scope: Scope, skills: string[]) {
  return scope.kind === 'shared'
    ? unwrap(api.PUT('/api/skill-levels/shared', { body: { skills } }))
    : unwrap(
        api.PUT('/api/skill-levels/project/{project_id}', { params: { path: { project_id: scope.id } }, body: { skills } }),
      );
}

function LevelList({ scope, title }: { scope: Scope; title: string }) {
  const all = useSkills((s) => s.skills);
  const version = useSkills((s) => s.version);
  const [skills, setSkills] = useState<string[] | null>(null);
  const [adding, setAdding] = useState('');
  const [error, setError] = useState<unknown>(null);
  const key = scope.kind === 'shared' ? 'shared' : scope.id;

  useEffect(() => {
    let live = true;
    load(scope).then(
      (r) => live && setSkills(r.skills ?? []),
      (e: unknown) => live && setError(e),
    );
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, version]);

  const update = async (next: string[]) => {
    setError(null);
    try {
      setSkills((await save(scope, next)).skills ?? []);
    } catch (e) {
      setError(e);
    }
  };
  const own = skills ?? [];
  const addable = all.filter((s) => !own.includes(s.name)).map((s) => ({ value: s.name, label: s.name }));
  return (
    <div className="sk-level" data-testid={`skill-level-${scope.kind}`}>
      <div className="sk-muted">{title}</div>
      <ul className="sk-assigned">
        {own.map((name) => (
          <li key={name}>
            {name}
            <Button size="sm" variant="ghost" aria-label={`Remove ${name} from ${title}`} onClick={() => void update(own.filter((s) => s !== name))}>
              Remove
            </Button>
          </li>
        ))}
      </ul>
      <Row>
        <Select
          aria-label={`Skill for ${title}`}
          value={adding}
          onChange={(e) => setAdding(e.target.value)}
          options={[{ value: '', label: addable.length ? 'Add a skill…' : 'No more skills' }, ...addable]}
        />
        <Button
          size="sm"
          disabled={!adding}
          onClick={() => {
            void update([...own, adding]);
            setAdding('');
          }}
        >
          Add
        </Button>
      </Row>
      <ErrorText error={error} />
    </div>
  );
}

/** Both levels for a project (the one in view when none is given). */
export function LevelSkills({ project }: { project?: string }) {
  const current = useDashboard((s) => s.projectId);
  const projects = useDashboard((s) => s.projects);
  const id = project ?? current;
  const name = projects.find((p) => p.id === id)?.name ?? 'this project';
  return (
    <>
      {id && <LevelList scope={{ kind: 'project', id }} title={`Every agent of project ${name}`} />}
      <LevelList scope={{ kind: 'shared' }} title="Every agent in every project" />
    </>
  );
}
