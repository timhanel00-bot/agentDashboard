/**
 * Repos view (PLAN.md 11.10): pending publish requests on top, recent results, then the repos of
 * the project by level, and the form to add one by URL.
 */
import { useEffect, useState } from 'react';
import type { ViewParams } from '../../app/store';
import { useDashboard } from '../../app/store';
import { Button, ErrorText, Field, Row, Section, Select, Spinner, Stack, TextInput } from '../../ui';
import { andReload, reposApi, useRepos, wireReposEvents } from './api';
import { RepoList, useGroups } from './RepoList';
import { RequestsSection } from './Requests';
import type { PublishPolicy, RepoCreate } from './types';

function AddRepo({ onDone }: { onDone: () => void }) {
  const projectId = useDashboard((s) => s.projectId);
  const groups = useGroups();
  const [url, setUrl] = useState('');
  const [name, setName] = useState('');
  const [branch, setBranch] = useState('');
  const [level, setLevel] = useState('');
  const [policy, setPolicy] = useState<PublishPolicy>('ask');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function add() {
    if (!projectId) return;
    const body: RepoCreate = { project_id: projectId, url: url.trim(), level: level || null, publish: policy };
    if (name.trim()) body.name = name.trim();
    if (branch.trim()) body.default_branch = branch.trim();
    setBusy(true);
    setError(null);
    try {
      await andReload(() => reposApi.create(body));
      onDone();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Stack gap={2}>
      <Field label="URL" hint="https://, ssh://, git@host:path, file:// or an absolute path. git on this machine does the fetching and pushing.">
        {(id) => <TextInput id={id} placeholder="git@github.com:you/project.git" value={url} onChange={(e) => setUrl(e.target.value)} />}
      </Field>
      <Field label="Name (optional)" hint="Taken from the URL when empty.">
        {(id) => <TextInput id={id} value={name} onChange={(e) => setName(e.target.value)} />}
      </Field>
      <Field label="Default branch (optional)" hint="Taken from the remote when empty.">
        {(id) => <TextInput id={id} value={branch} onChange={(e) => setBranch(e.target.value)} />}
      </Field>
      <Field label="Level" hint="Agents at this level and below see the repository.">
        {(id) => (
          <Select
            id={id}
            value={level}
            onChange={(e) => setLevel(e.target.value)}
            options={[{ value: '', label: 'Top level of the project' }, ...groups.map((g) => ({ value: g.id, label: `Group ${g.name}` }))]}
          />
        )}
      </Field>
      <Field label="Publishing">
        {(id) => (
          <Select
            id={id}
            value={policy}
            onChange={(e) => setPolicy(e.target.value as PublishPolicy)}
            options={[
              { value: 'ask', label: 'Ask me before publishing' },
              { value: 'auto', label: 'Publish at once (protected and forced still ask)' },
            ]}
          />
        )}
      </Field>
      <ErrorText error={error} />
      <Row>
        <Button variant="primary" disabled={busy || !url.trim() || !projectId} onClick={() => void add()}>
          Add repository
        </Button>
        <Button variant="ghost" onClick={onDone}>
          Cancel
        </Button>
      </Row>
    </Stack>
  );
}

export function ReposView(_props: { params: ViewParams; close: () => void }) {
  const loaded = useRepos((s) => s.loaded);
  const error = useRepos((s) => s.error);
  const [adding, setAdding] = useState(false);

  useEffect(() => {
    wireReposEvents();
    void useRepos.getState().load();
  }, []);

  return (
    <div className="sh-view">
      <Stack gap={4}>
        <ErrorText error={error} />
        {!loaded && <Spinner />}
        <Section title="Publish requests">
          <RequestsSection />
        </Section>
        <Section
          title="Repositories"
          actions={
            !adding && (
              <Button size="sm" onClick={() => setAdding(true)}>
                Add repository
              </Button>
            )
          }
        >
          {adding && <AddRepo onDone={() => setAdding(false)} />}
          <div className="sh-muted">
            Agents clone from <code>/agentdash/repos/&lt;name&gt;.git</code> and hand work in with <code>anet repo submit</code>.
          </div>
        </Section>
        <RepoList />
      </Stack>
    </div>
  );
}
