/** Skills view: list, read, edit, create, import, history with revert, and who uses a skill. */
import { useEffect, useMemo, useState } from 'react';
import type { ViewParams } from '../../app/store';
import { useDashboard } from '../../app/store';
import {
  Badge,
  Button,
  Checkbox,
  Dialog,
  EmptyState,
  ErrorText,
  Field,
  Row,
  Select,
  Spinner,
  Stack,
  Tabs,
  TextArea,
  TextInput,
  confirmAction,
} from '../../ui';
import {
  SKILL_NAME,
  skillStub,
  skillsApi,
  useSkills,
  wireSkillEvents,
  type ImportCandidate,
  type ImportOutcome,
  type SkillDetail,
  type SkillFile,
  type SkillRevision,
  type SkillUser,
} from './api';
import { growthOf, growthText, sizeText, sparkPoints } from './size';

export function SkillsView({ params }: { params: ViewParams; close: () => void }) {
  const { skills, loaded, error, refresh } = useSkills();
  const [selected, setSelected] = useState<string | null>(
    typeof params.skill === 'string' ? params.skill : null,
  );
  const [filter, setFilter] = useState('');
  const [dialog, setDialog] = useState<'new' | 'import' | null>(null);

  useEffect(() => {
    wireSkillEvents();
    void refresh();
  }, [refresh]);
  useEffect(() => {
    if (typeof params.skill === 'string') setSelected(params.skill);
  }, [params.skill]);

  const shown = useMemo(() => {
    const q = filter.trim().toLowerCase();
    return skills.filter(
      (s) => !q || s.name.includes(q) || s.description.toLowerCase().includes(q),
    );
  }, [skills, filter]);

  return (
    <div className="sk-view">
      <div className="sk-list">
        <Row>
          <Button variant="primary" size="sm" onClick={() => setDialog('new')}>
            New skill
          </Button>
          <Button size="sm" onClick={() => setDialog('import')}>
            Import…
          </Button>
        </Row>
        <TextInput
          placeholder="Filter skills"
          aria-label="Filter skills"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        />
        <ErrorText error={error} />
        {!loaded && <Spinner />}
        {loaded && shown.length === 0 && <EmptyState>No skills.</EmptyState>}
        <ul className="sk-items" role="listbox" aria-label="Skills">
          {shown.map((s) => (
            <li key={s.name}>
              <button
                role="option"
                aria-selected={s.name === selected}
                className="sk-item"
                onClick={() => setSelected(s.name)}
              >
                <span className="sk-item__name">
                  {s.name}
                  {s.over_limit && (
                    <Badge tone="warning" title={`SKILL.md is above the soft limit of ${s.soft_limit} words: trimming is due`}>
                      over {s.soft_limit} words
                    </Badge>
                  )}
                </span>
                <span className="sk-item__size">{sizeText(s.words, s.files.length)}</span>
                <span className="sk-item__desc">{s.description}</span>
              </button>
            </li>
          ))}
        </ul>
      </div>
      <div className="sk-detail">
        {selected ? (
          <SkillPanel key={selected} name={selected} onDeleted={() => setSelected(null)} />
        ) : (
          <EmptyState>Select a skill to read or edit it.</EmptyState>
        )}
      </div>
      {dialog === 'new' && (
        <NewSkillDialog
          onClose={() => setDialog(null)}
          onCreated={(n) => {
            setDialog(null);
            setSelected(n);
            void refresh();
          }}
        />
      )}
      {dialog === 'import' && (
        <ImportDialog
          onClose={() => {
            setDialog(null);
            void refresh();
          }}
        />
      )}
    </div>
  );
}

function SkillPanel({ name, onDeleted }: { name: string; onDeleted: () => void }) {
  const version = useSkills((s) => s.version);
  const [detail, setDetail] = useState<SkillDetail | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [tab, setTab] = useState('files');
  const [revisions, setRevisions] = useState<SkillRevision[] | null>(null);

  useEffect(() => {
    let live = true;
    skillsApi.get(name).then(
      (d) => live && (setDetail(d), setError(null)),
      (e) => live && setError(e),
    );
    skillsApi.history(name).then(
      (r) => live && setRevisions(r),
      () => live && setRevisions([]),
    );
    return () => {
      live = false;
    };
  }, [name, version]);
  const growth = detail && revisions ? growthOf(detail.words, revisions) : null;
  const spark = growth ? sparkPoints(growth.series) : null;

  const remove = async () => {
    const ok = await confirmAction({
      title: `Delete skill ${name}?`,
      body: 'Agents lose it at their next sync. The history keeps it, so it can be restored.',
      confirmLabel: 'Delete',
      danger: true,
    });
    if (!ok) return;
    try {
      await skillsApi.remove(name);
      await useSkills.getState().refresh();
      onDeleted();
    } catch (e) {
      setError(e);
    }
  };

  if (error && !detail) return <ErrorText error={error} />;
  if (!detail) return <Spinner />;
  return (
    <Stack gap={3}>
      <Row>
        <h3 className="sk-title">{detail.name}</h3>
        <Badge>{detail.revisions} revisions</Badge>
        <span className="sk-spacer" />
        <Button variant="danger" size="sm" onClick={remove}>
          Delete
        </Button>
      </Row>
      <p className="sk-muted">{detail.description}</p>
      <Row>
        <span data-testid="sk-size">{sizeText(detail.words, detail.files.length)}</span>
        {detail.over_limit ? (
          <Badge tone="warning">over the soft limit of {detail.soft_limit} words: trimming is due</Badge>
        ) : (
          <span className="sk-muted">soft limit {detail.soft_limit} words</span>
        )}
        {growth && (
          <span className="sk-muted" data-testid="sk-growth">
            {growthText(growth)}
          </span>
        )}
        {spark && (
          <svg className="sk-spark" width={80} height={18} viewBox="0 0 80 18" aria-hidden="true">
            <polyline points={spark} />
          </svg>
        )}
      </Row>
      <ErrorText error={error} />
      <Tabs
        active={tab}
        onChange={setTab}
        tabs={[
          { id: 'files', title: 'Files', content: <FilesEditor detail={detail} onSaved={setDetail} /> },
          { id: 'history', title: 'History', content: <History name={name} /> },
          { id: 'usage', title: 'Used by', content: <Usage name={name} /> },
        ]}
      />
    </Stack>
  );
}

function FilesEditor({
  detail,
  onSaved,
}: {
  detail: SkillDetail;
  onSaved: (d: SkillDetail) => void;
}) {
  const [path, setPath] = useState('SKILL.md');
  const [original, setOriginal] = useState(detail.content);
  const [text, setText] = useState(detail.content);
  const [why, setWhy] = useState('');
  const [newPath, setNewPath] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    let live = true;
    if (path === 'SKILL.md') {
      setOriginal(detail.content);
      setText(detail.content);
      return;
    }
    if (!detail.files.includes(path)) return;
    skillsApi.file(detail.name, path).then(
      (f) => live && (setOriginal(f.content), setText(f.content)),
      (e) => live && setError(e),
    );
    return () => {
      live = false;
    };
  }, [detail, path]);

  const dirty = text !== original;
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      const saved = await skillsApi.update(detail.name, { files: { [path]: text }, delete: [], why });
      setWhy('');
      setOriginal(text);
      onSaved(saved);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const removeFile = async () => {
    if (!(await confirmAction({ title: `Delete ${path}?`, confirmLabel: 'Delete', danger: true })))
      return;
    try {
      onSaved(await skillsApi.update(detail.name, { files: {}, delete: [path], why }));
      setPath('SKILL.md');
    } catch (e) {
      setError(e);
    }
  };
  const addFile = () => {
    const p = newPath.trim();
    if (!p) return;
    setPath(p);
    setOriginal('');
    setText('');
    setNewPath('');
  };

  const files = detail.files.includes(path) ? detail.files : [...detail.files, path];
  return (
    <Stack gap={2}>
      <Row>
        <Select
          aria-label="File"
          value={path}
          onChange={(e) => setPath(e.target.value)}
          options={files.map((f) => ({ value: f, label: f }))}
        />
        {path !== 'SKILL.md' && detail.files.includes(path) && (
          <Button size="sm" variant="ghost" onClick={removeFile}>
            Delete file
          </Button>
        )}
        <span className="sk-spacer" />
        <TextInput
          placeholder="references/new.md"
          aria-label="New file path"
          value={newPath}
          onChange={(e) => setNewPath(e.target.value)}
        />
        <Button size="sm" onClick={addFile} disabled={!newPath.trim()}>
          Add file
        </Button>
      </Row>
      <TextArea
        aria-label="File content"
        className="sk-editor"
        value={text}
        spellCheck={false}
        onChange={(e) => setText(e.target.value)}
      />
      <Row>
        <TextInput
          className="sk-why"
          placeholder="What changed and why (stored with the revision)"
          aria-label="Reason"
          value={why}
          onChange={(e) => setWhy(e.target.value)}
        />
        <Button onClick={() => setText(original)} disabled={!dirty || busy}>
          Discard
        </Button>
        <Button variant="primary" onClick={save} disabled={!dirty || busy}>
          Save
        </Button>
      </Row>
      <ErrorText error={error} />
    </Stack>
  );
}

function History({ name }: { name: string }) {
  const version = useSkills((s) => s.version);
  const [revisions, setRevisions] = useState<SkillRevision[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [files, setFiles] = useState<SkillFile[] | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    skillsApi.history(name).then(setRevisions, setError);
  }, [name, version]);
  useEffect(() => {
    setFiles(null);
    if (open) skillsApi.revision(name, open).then(setFiles, setError);
  }, [name, open]);

  const revert = async (r: SkillRevision) => {
    const ok = await confirmAction({
      title: r.existed ? 'Restore this version?' : 'Revert to before the skill existed?',
      body: r.existed
        ? `The skill goes back to how it was before the change of ${formatTs(r.created_at)}. This is recorded as a new revision.`
        : 'This deletes the skill. The history keeps it.',
      confirmLabel: r.existed ? 'Restore' : 'Delete skill',
      danger: !r.existed,
    });
    if (!ok) return;
    try {
      await skillsApi.revert(name, r.id);
      await useSkills.getState().refresh();
    } catch (e) {
      setError(e);
    }
  };

  if (!revisions) return error ? <ErrorText error={error} /> : <Spinner />;
  if (revisions.length === 0) return <EmptyState>No recorded changes.</EmptyState>;
  return (
    <Stack gap={2}>
      <ErrorText error={error} />
      <p className="sk-muted">
        Each entry is a change. Restoring an entry brings back the version that change replaced.
      </p>
      <ul className="sk-history">
        {revisions.map((r) => (
          <li key={r.id} className="sk-rev">
            <Row>
              <Badge tone={r.action === 'revert' ? 'warning' : r.action === 'delete' ? 'danger' : 'neutral'}>
                {r.action}
              </Badge>
              <span className="sk-rev__time">{formatTs(r.created_at)}</span>
              <span className="sk-rev__author">by {r.author}</span>
              <span className="sk-muted">
                {r.words === null ? 'new skill' : `replaced ${r.words} words`}
              </span>
              <span className="sk-spacer" />
              <Button size="sm" variant="ghost" onClick={() => setOpen(open === r.id ? null : r.id)}>
                {open === r.id ? 'Hide' : 'Show previous'}
              </Button>
              <Button size="sm" onClick={() => revert(r)}>
                Restore
              </Button>
            </Row>
            {r.why && <div className="sk-rev__why">{r.why}</div>}
            {open === r.id &&
              (files === null ? (
                <Spinner />
              ) : files.length === 0 ? (
                <EmptyState>The skill did not exist before this change.</EmptyState>
              ) : (
                files.map((f) => (
                  <details key={f.path} open={f.path === 'SKILL.md'}>
                    <summary>{f.path}</summary>
                    <pre className="sk-pre">{f.content}</pre>
                  </details>
                ))
              ))}
          </li>
        ))}
      </ul>
    </Stack>
  );
}

function Usage({ name }: { name: string }) {
  const version = useSkills((s) => s.version);
  const nodesVersion = useDashboard((s) => s.nodes);
  const select = useDashboard((s) => s.select);
  const [users, setUsers] = useState<SkillUser[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    skillsApi.usage(name).then(setUsers, setError);
  }, [name, version, nodesVersion]);
  if (!users) return error ? <ErrorText error={error} /> : <Spinner />;
  if (users.length === 0) return <EmptyState>Nobody uses this skill yet.</EmptyState>;
  return (
    <ul className="sk-usage">
      {users.map((u) => (
        <li key={`${u.kind}:${u.id}`}>
          <Badge tone={u.kind === 'preset' ? 'accent' : 'neutral'}>{u.kind}</Badge>{' '}
          {u.kind === 'preset' ? (
            <span>{u.name}</span>
          ) : (
            <button className="sk-link" onClick={() => select(u.id)}>
              {u.name}
            </button>
          )}{' '}
          <span className="sk-muted">{u.direct ? 'assigned directly' : 'inherited'}</span>
        </li>
      ))}
    </ul>
  );
}

function NewSkillDialog({ onClose, onCreated }: { onClose: () => void; onCreated: (name: string) => void }) {
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [error, setError] = useState<unknown>(null);
  const valid = SKILL_NAME.test(name);
  const submit = async () => {
    try {
      await skillsApi.create({
        name,
        description,
        content: skillStub(name, description),
        files: {},
        why: 'created in the dashboard',
      });
      onCreated(name);
    } catch (e) {
      setError(e);
    }
  };
  return (
    <Dialog
      title="New skill"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={!valid} onClick={submit}>
            Create
          </Button>
        </>
      }
    >
      <Stack gap={3}>
        <Field label="Name" hint="Lowercase letters, digits and '-'.">
          {(id) => <TextInput id={id} value={name} onChange={(e) => setName(e.target.value.trim())} autoFocus />}
        </Field>
        <Field label="Description" hint="What the skill does and when an agent should use it.">
          {(id) => (
            <TextArea id={id} rows={3} value={description} onChange={(e) => setDescription(e.target.value)} />
          )}
        </Field>
        <ErrorText error={error} />
      </Stack>
    </Dialog>
  );
}

function ImportDialog({ onClose }: { onClose: () => void }) {
  const [path, setPath] = useState('');
  const [candidates, setCandidates] = useState<ImportCandidate[] | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [overwrite, setOverwrite] = useState(false);
  const [outcomes, setOutcomes] = useState<ImportOutcome[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  const scan = async () => {
    setError(null);
    setOutcomes(null);
    try {
      const found = await skillsApi.scan(path.trim());
      setCandidates(found);
      setPicked(new Set(found.filter((c) => c.valid && !c.identical).map((c) => c.name)));
    } catch (e) {
      setCandidates(null);
      setError(e);
    }
  };
  const run = async () => {
    setBusy(true);
    try {
      setOutcomes(await skillsApi.import({ path: path.trim(), names: [...picked], overwrite }));
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const toggle = (n: string, on: boolean) =>
    setPicked((s) => {
      const next = new Set(s);
      if (on) next.add(n);
      else next.delete(n);
      return next;
    });

  return (
    <Dialog
      title="Import skills from a host folder"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>{outcomes ? 'Done' : 'Cancel'}</Button>
          <Button variant="primary" disabled={!picked.size || busy || !!outcomes} onClick={run}>
            Import {picked.size || ''}
          </Button>
        </>
      }
    >
      <Stack gap={3}>
        <Field label="Folder" hint="A folder of skill folders (each with a SKILL.md), or one skill folder.">
          {(id) => (
            <Row>
              <TextInput
                id={id}
                className="sk-why"
                placeholder="~/skripts/skills"
                value={path}
                onChange={(e) => setPath(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && path.trim() && void scan()}
              />
              <Button onClick={scan} disabled={!path.trim()}>
                Scan
              </Button>
            </Row>
          )}
        </Field>
        <ErrorText error={error} />
        {candidates && candidates.length === 0 && <EmptyState>No skills found there.</EmptyState>}
        {candidates && candidates.length > 0 && (
          <ul className="sk-import">
            {candidates.map((c) => (
              <li key={c.path}>
                <Checkbox
                  label={
                    <>
                      <strong>{c.name}</strong>{' '}
                      {!c.valid && <Badge tone="danger">invalid</Badge>}
                      {c.identical && <Badge>unchanged</Badge>}
                      {c.exists && !c.identical && <Badge tone="warning">exists</Badge>}
                      <div className="sk-muted">{c.valid ? c.description : c.error}</div>
                    </>
                  }
                  checked={picked.has(c.name)}
                  disabled={!c.valid}
                  onChange={(on) => toggle(c.name, on)}
                />
              </li>
            ))}
          </ul>
        )}
        {candidates?.some((c) => c.exists && !c.identical) && (
          <Checkbox label="Overwrite skills that already exist (recorded as a revision)" checked={overwrite} onChange={setOverwrite} />
        )}
        {outcomes && (
          <ul className="sk-import">
            {outcomes.map((o) => (
              <li key={o.name}>
                <Badge tone={o.outcome === 'error' ? 'danger' : o.outcome === 'exists' ? 'warning' : 'success'}>
                  {o.outcome}
                </Badge>{' '}
                {o.name} {o.detail && <span className="sk-muted">{o.detail}</span>}
              </li>
            ))}
          </ul>
        )}
      </Stack>
    </Dialog>
  );
}

export function formatTs(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}
