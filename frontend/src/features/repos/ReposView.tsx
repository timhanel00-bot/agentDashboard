/**
 * Repos view (PLAN.md 11.10): the repos of the project by level and the form to add one by URL
 * on top, then publish requests, the pull and merge requests and the forge tokens the repos use. A line on top names waiting
 * publish requests and jumps to them.
 */
import { useEffect, useRef, useState } from 'react';
import type { ViewParams } from '../../app/store';
import { useDashboard } from '../../app/store';
import { Badge, Button, ErrorText, Field, Row, Section, Select, Spinner, Stack, TextInput } from '../../ui';
import { andReload, reposApi, useRepos, wireReposEvents } from './api';
import { ChangesSection } from './Changes';
import { ForgeAccess } from './ForgeTokens';
import { RepoList, useGroups } from './RepoList';
import { RequestsSection } from './Requests';
import { isSshUrl, SSH_HELP, SshKeyPicker } from './SshKeyPicker';
import { chooseToken, forgeHost, TokenPicker, tokenHelp, useHostTokens } from './TokenPicker';
import type { RepoCreate } from './types';

function AddRepo({ onDone }: { onDone: () => void }) {
  const projectId = useDashboard((s) => s.projectId);
  const groups = useGroups();
  const [url, setUrl] = useState('');
  const [name, setName] = useState('');
  const [branch, setBranch] = useState('');
  const [level, setLevel] = useState('');
  const [token, setToken] = useState({ name: '', secret: '' });
  const [sshKey, setSshKey] = useState<string | null>(null);
  const ssh = isSshUrl(url);
  const host = forgeHost(url);
  const tokens = useHostTokens(host);
  const choice = chooseToken(tokens, token);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function add() {
    if (!projectId) return;
    const body: RepoCreate = { project_id: projectId, url: url.trim(), level: level || null };
    if (name.trim()) body.name = name.trim();
    if (branch.trim()) body.default_branch = branch.trim();
    if (host) Object.assign(body, choice.body);
    if (ssh && sshKey) body.ssh_key = sshKey;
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
      <Field label="URL" hint="https://, ssh://, git@host:path, file:// or an absolute path. git on this machine does the fetching and pushing: an ssh:// or git@ URL logs in with an SSH key of this machine, an https:// URL with the repo's token.">
        {(id) => <TextInput id={id} placeholder="git@github.com:you/project.git" value={url} onChange={(e) => setUrl(e.target.value)} />}
      </Field>
      <Field label="Name (optional)" hint="Taken from the URL when empty.">
        {(id) => <TextInput id={id} value={name} onChange={(e) => setName(e.target.value)} />}
      </Field>
      <Field label="Default branch (optional)" hint="Taken from the remote when empty.">
        {(id) => <TextInput id={id} value={branch} onChange={(e) => setBranch(e.target.value)} />}
      </Field>
      {ssh && (
        <Field label="SSH key (optional)" hint={SSH_HELP}>
          {() => <SshKeyPicker url={url} value={sshKey} onChange={setSshKey} label="SSH key" />}
        </Field>
      )}
      {host && (
        <Field label="Token (optional)" hint={tokenHelp(host, ssh, choice, token.name)}>
          {() => <TokenPicker host={host} tokens={tokens} draft={token} onChange={setToken} label="Token" />}
        </Field>
      )}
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
      <ErrorText error={error} />
      <Row>
        <Button variant="primary" disabled={busy || !url.trim() || !projectId || (!!host && choice.incomplete)} onClick={() => void add()}>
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
  const waiting = useRepos((s) => s.requests.filter((r) => r.status === 'pending').length);
  const [adding, setAdding] = useState(false);
  const projectId = useDashboard((s) => s.projectId);
  const requestsRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    wireReposEvents();
    void useRepos.getState().load();
  }, []);

  return (
    <div className="sh-view">
      <Stack gap={4}>
        <ErrorText error={error} />
        {!loaded && <Spinner />}
        {waiting > 0 && (
          <Row>
            <Badge tone="warning">{waiting === 1 ? '1 publish request waits' : `${waiting} publish requests wait`}</Badge>
            <Button size="sm" variant="ghost" onClick={() => requestsRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })}>
              Show
            </Button>
          </Row>
        )}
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
        <div ref={requestsRef}>
          <Section title="Publish requests">
            <RequestsSection />
          </Section>
        </div>
        <Section title="Pull and merge requests">
          <ChangesSection />
        </Section>
        <Section title="Forge tokens">
          <ForgeAccess project={projectId ?? undefined} />
        </Section>
      </Stack>
    </div>
  );
}
