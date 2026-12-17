/** Presets and control: what each preset role is, its capabilities, and the control audit log. */
import { useEffect, useState } from 'react';
import type { ViewParams } from '../../app/store';
import { useDashboard, useServerEvent } from '../../app/store';
import { Badge, Button, EmptyState, ErrorText, Row, Select, Spinner, Stack, Tabs } from '../../ui';
import { PresetDialog } from './PresetDialog';
import { presetsApi, useCapabilities, type AuditEntry, type PresetInfo } from './api';

export function PresetsView({ params }: { params: ViewParams; close: () => void }) {
  const project = useDashboard((s) => s.projectId);
  return (
    <Tabs
      active={params.tab === 'audit' ? 'audit' : undefined}
      tabs={[
        { id: 'presets', title: 'Presets', content: (
          <Tabs tabs={[
            { id: 'general', title: 'General', content: <PresetList key="general" project={null} /> },
            { id: 'project', title: 'Project', content: project && <PresetList key={project} project={project} /> },
          ]} />
        ) },
        { id: 'capabilities', title: 'Capabilities', content: <CapabilityList /> },
        { id: 'audit', title: 'Control audit', content: <AuditLog /> },
      ]}
    />
  );
}

function PresetList({ project }: { project: string | null }) {
  const [presets, setPresets] = useState<PresetInfo[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  /** The preset in the dialog; null: a new one, undefined: closed. */
  const [editing, setEditing] = useState<PresetInfo | null>();
  const load = () => void presetsApi.list(project).then(setPresets, setError);
  useEffect(load, [project]);
  useServerEvent('preset', load);
  if (!presets) return error ? <ErrorText error={error} /> : <Spinner />;
  return (
    <Stack gap={2}>
      <p className="pr-muted">
        {project
          ? 'These presets are available only in this project.'
          : 'General presets are available in every project. Edit a built-in preset to save your own version.'}
      </p>
      <Row>
        <Button size="sm" onClick={() => setEditing(null)}>
          Add preset…
        </Button>
      </Row>
      <ul className="pr-list">
        {presets.map((p) => (
          <li key={p.id} className="pr-item">
            <Row>
              <strong>{p.name}</strong>
              <Badge>{p.id}</Badge>
              {p.source === 'user' && <Badge tone="accent">user{p.overrides_builtin ? ' override' : ''}</Badge>}
              {p.manager && (
                <Badge tone="warning" title="Creates, edits, deletes, starts and stops nodes in its scope">
                  manager
                </Badge>
              )}
              {p.coordinator && !p.manager && (
                <Badge tone="accent" title="Messages every node in its scope, changes nothing">
                  coordinator
                </Badge>
              )}
              {p.wake_interval_s > 0 && <Badge>wakes every {Math.round(p.wake_interval_s / 60)} min</Badge>}
              <span className="pr-spacer" />
              <Button size="sm" variant="ghost" aria-label={`Edit preset ${p.name}`} onClick={() => setEditing(p)}>
                Edit
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setOpen(open === p.id ? null : p.id)}>
                {open === p.id ? 'Hide instructions' : 'Instructions'}
              </Button>
            </Row>
            <div className="pr-muted">{p.description}</div>
            <PresetGrants preset={p} />
            {open === p.id && <pre className="pr-pre">{p.instructions}</pre>}
          </li>
        ))}
      </ul>
      {editing !== undefined && <PresetDialog project={project} preset={editing} onClose={() => setEditing(undefined)} />}
    </Stack>
  );
}

/** The preset's own capabilities and skills, and those its role brings (marked "role"). */
export function PresetGrants({ preset: p }: { preset: PresetInfo }) {
  const role = p.manager ? 'manager' : p.coordinator ? 'coordinator' : '';
  const ownCaps = p.capabilities.filter((c) => !p.role_capabilities.includes(c));
  const ownSkills = p.skills.filter((s) => !p.role_skills.includes(s));
  const fromRole = `Comes with the ${role} role`;
  if (!ownCaps.length && !ownSkills.length && !p.role_capabilities.length && !p.role_skills.length) {
    return <span className="pr-muted">messages only</span>;
  }
  return (
    <Row>
      {ownCaps.map((c) => (
        <Badge key={c} tone="accent">
          {c}
        </Badge>
      ))}
      {p.role_capabilities.map((c) => (
        <span key={c} className="pr-role" title={fromRole}>
          <Badge tone="accent">
            {c} <span className="pr-role__mark">· role</span>
          </Badge>
        </span>
      ))}
      {ownSkills.map((s) => (
        <Badge key={s}>skill {s}</Badge>
      ))}
      {p.role_skills.map((s) => (
        <span key={s} className="pr-role" title={fromRole}>
          <Badge>
            skill {s} <span className="pr-role__mark">· role</span>
          </Badge>
        </span>
      ))}
    </Row>
  );
}

function CapabilityList() {
  const { capabilities, loaded, load } = useCapabilities();
  useEffect(() => void load(), [load]);
  if (!loaded) return <Spinner />;
  return (
    <ul className="pr-list">
      {capabilities.map((c) => (
        <li key={c.id} className="pr-item">
          <Row>
            <Badge tone="accent">{c.id}</Badge>
            <span>{c.description}</span>
          </Row>
          <ul className="pr-ops">
            {c.operations.map((op) => (
              <li key={op.name}>
                <code>anet ctl {op.name}</code> <span className="pr-muted">{op.summary}</span>
              </li>
            ))}
          </ul>
        </li>
      ))}
    </ul>
  );
}

function AuditLog() {
  const nodes = useDashboard((s) => s.nodes);
  const [rows, setRows] = useState<AuditEntry[] | null>(null);
  const [outcome, setOutcome] = useState('');
  const [error, setError] = useState<unknown>(null);
  const [tick, setTick] = useState(0);
  useServerEvent('control.audit', () => setTick((t) => t + 1));
  useEffect(() => {
    presetsApi.audit(outcome ? { outcome, limit: 300 } : { limit: 300 }).then(setRows, setError);
  }, [outcome, tick]);
  return (
    <Stack gap={2}>
      <Row>
        <Select
          aria-label="Outcome"
          value={outcome}
          onChange={(e) => setOutcome(e.target.value)}
          options={[
            { value: '', label: 'All outcomes' },
            { value: 'ok', label: 'ok' },
            { value: 'denied', label: 'denied' },
            { value: 'error', label: 'error' },
          ]}
        />
      </Row>
      <ErrorText error={error} />
      {!rows ? (
        <Spinner />
      ) : rows.length === 0 ? (
        <EmptyState>No control requests yet.</EmptyState>
      ) : (
        <table className="pr-table">
          <thead>
            <tr>
              <th>Time</th>
              <th>Agent</th>
              <th>Operation</th>
              <th>Outcome</th>
              <th>Arguments / detail</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td>{new Date(r.ts).toLocaleString()}</td>
                <td>{nodes[r.agent]?.name ?? r.agent}</td>
                <td>
                  <code>{r.operation}</code>
                </td>
                <td>
                  <Badge tone={r.outcome === 'ok' ? 'success' : r.outcome === 'denied' ? 'danger' : 'warning'}>
                    {r.outcome}
                  </Badge>
                </td>
                <td>
                  <code className="pr-args">{r.args}</code>
                  {r.detail && <div className="pr-muted">{r.detail}</div>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Stack>
  );
}
