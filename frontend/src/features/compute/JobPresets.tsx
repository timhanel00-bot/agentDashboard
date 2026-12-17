/**
 * Job presets and job profiles. A preset is a named set of further sbatch options in the
 * dashboard's library (generic ones of the dashboard, and the user's own). Dropped on a unit that
 * runs in Slurm jobs it becomes one of that unit's job profiles: computeMCP's
 * `job-profiles.<name>` in the machine's file. A job then picks a profile by name, and gets its
 * options over the machine's Slurm settings.
 */
import { Copy, Pencil, Plus, Timer, Trash2, X } from 'lucide-react';
import { motion } from 'motion/react';
import { useEffect, useState, type PointerEvent as ReactPointerEvent } from 'react';
import { Button, ErrorText, Field, Spinner, TextInput, confirmAction } from '../../ui';
import type { Model, Unit } from './derive';
import { optionsOf, rowsOf, type Row } from './slurm';
import {
  deleteJobPreset,
  removeJobProfile,
  saveJobPreset,
  saveJobProfile,
  useCompute,
  type JobPreset,
  type ProfileDraft,
  type ProfileOption,
} from './store';

const OPTION = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
export const PROFILE_NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;
const RESERVED = ['parsable', 'quiet', 'wrap', 'mapping'];

/** "--partition=gpu --time=01:00:00": what a profile adds to sbatch. */
export function optionsText(options: ProfileOption[]): string {
  const out: string[] = [];
  for (const { key, value } of options) {
    if (value === false) continue;
    const items = Array.isArray(value) ? value : [value];
    for (const item of items) out.push(item === true || item === '' ? `--${key}` : `--${key}=${item}`);
  }
  return out.join(' ') || 'no options';
}

/** A profile name made from a preset's name. */
export function profileName(text: string): string {
  return (
    text
      .toLowerCase()
      .replace(/[^a-z0-9_.-]+/g, '-')
      .replace(/^[^a-z0-9]+/, '')
      .slice(0, 64) || 'profile'
  );
}

function rowProblem(row: Row): string {
  const key = row.key.trim();
  if (!key) return row.value.trim() ? 'Give the option a name.' : '';
  if (key.startsWith('-')) return 'Without the leading dashes.';
  if (!OPTION.test(key)) return 'Letters, digits, - and _ only.';
  if (RESERVED.includes(key.toLowerCase())) return 'The gateway sets this one itself.';
  return '';
}

/** Option rows: name and value, one row per value of a repeated option. */
function OptionRows({ rows, onChange, disabled }: { rows: Row[]; onChange: (rows: Row[]) => void; disabled?: boolean }) {
  const set = (i: number, change: Partial<Row>) => onChange(rows.map((r, j) => (j === i ? { ...r, ...change } : r)));
  return (
    <div className="cx-profile__rows">
      {rows.map((row, i) => {
        const problem = rowProblem(row);
        return (
          <div key={i} className="cx-profile__row">
            <span className="cx-profile__dashes">--</span>
            <TextInput
              aria-label={`Option ${i + 1}`}
              placeholder="partition"
              value={row.key}
              disabled={disabled}
              onChange={(e) => set(i, { key: e.target.value })}
            />
            <span className="cx-profile__dashes">=</span>
            <TextInput
              aria-label={`Value of option ${i + 1}`}
              placeholder="(none: a switch)"
              value={row.value}
              disabled={disabled}
              onChange={(e) => set(i, { value: e.target.value })}
            />
            <button
              type="button"
              className="cx-icon-btn cx-icon-btn--small"
              aria-label={`Remove option ${i + 1}`}
              disabled={disabled}
              onClick={() => onChange(rows.filter((_, j) => j !== i))}
            >
              <X size={12} />
            </button>
            {problem && <span className="cx-profile__problem">{problem}</span>}
          </div>
        );
      })}
      <button type="button" className="cx-link" disabled={disabled} onClick={() => onChange([...rows, { key: '', value: '' }])}>
        <Plus size={11} /> option
      </button>
    </div>
  );
}

const rowsOk = (rows: Row[]) => rows.some((r) => r.key.trim()) && rows.every((r) => !rowProblem(r));

// ------------------------------------------------------------------------------------- shelf

export function PresetCartridges({ onPick }: { onPick: (preset: JobPreset, e: ReactPointerEvent) => void }) {
  const presets = useCompute((s) => s.presets);
  const loadPresets = useCompute((s) => s.loadPresets);
  const select = useCompute((s) => s.select);
  useEffect(() => {
    if (presets === null) loadPresets().catch(() => undefined);
  }, [presets, loadPresets]);
  return (
    <div className="cx-shelf__row">
      {(presets ?? []).map((preset) => (
        <div
          key={preset.id}
          className={`cx-cartridge cx-cartridge--job${preset.builtin ? '' : ' cx-cartridge--own'}`}
          role="button"
          tabIndex={-1}
          title={`${preset.name}: ${optionsText(preset.options)}. Drag onto a unit that runs in Slurm jobs; click to see or change it.`}
          aria-label={`Job preset ${preset.name}`}
          onPointerDown={(e) => onPick(preset, e)}
        >
          <span className="cx-cartridge__notch" />
          <Timer size={14} className="cx-cartridge__icon" />
          <span className="cx-cartridge__name">{preset.name}</span>
          <span className="cx-cartridge__gpu">{preset.builtin ? 'preset' : 'yours'}</span>
        </div>
      ))}
      <button
        type="button"
        className="cx-cartridge cx-cartridge--job cx-cartridge--custom cx-cartridge--add"
        aria-label="New job preset"
        title="A job preset of your own, for example with your cluster's GPU partition"
        onClick={() => select({ kind: 'job-preset', id: 'new' })}
      >
        <Plus size={14} className="cx-cartridge__icon" />
        <span className="cx-cartridge__name">preset</span>
      </button>
    </div>
  );
}

export function PresetGhost({ preset, x, y }: { preset: JobPreset; x: number; y: number }) {
  return (
    <motion.div
      className="cx-cartridge cx-cartridge--job cx-cartridge--ghost"
      style={{ left: x, top: y }}
      initial={{ scale: 1, rotate: 0 }}
      animate={{ scale: 1.08, rotate: -4 }}
      transition={{ type: 'spring', stiffness: 400, damping: 22 }}
    >
      <span className="cx-cartridge__notch" />
      <Timer size={14} className="cx-cartridge__icon" />
      <span className="cx-cartridge__name">{preset.name}</span>
    </motion.div>
  );
}

/** The draft a preset proposes for a unit. */
export function draftOf(preset: JobPreset, unit: Unit): ProfileDraft {
  const taken = new Set(unit.job_profiles.map((p) => p.name));
  let name = preset.profile;
  for (let n = 2; taken.has(name); n++) name = `${preset.profile}-${n}`;
  return { unit: unit.id, name, options: preset.options, editing: false, from: preset.name };
}

// ------------------------------------------------------------------------------- preset sheet

export function PresetSheet({ id, from }: { id: string; from?: string }) {
  const presets = useCompute((s) => s.presets);
  const select = useCompute((s) => s.select);
  const existing = presets?.find((p) => p.id === id) ?? null;
  const source = presets?.find((p) => p.id === from) ?? null;
  const start = existing ?? source;
  const readOnly = !!existing?.builtin;
  const [name, setName] = useState(start ? (source ? `${start.name} (copy)` : start.name) : '');
  const [profile, setProfile] = useState(start?.profile ?? '');
  const [description, setDescription] = useState(start?.description ?? '');
  const [rows, setRows] = useState<Row[]>(start ? rowsOf(start.options) : [{ key: 'partition', value: '' }]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  if (id !== 'new' && !existing) return presets === null ? <Spinner /> : <div className="cx-sheet__note">This preset is gone.</div>;
  const profileOk = PROFILE_NAME.test(profile.trim() || profileName(name));
  const ok = name.trim() && profileOk && rowsOk(rows);

  async function save() {
    setBusy(true);
    setError(null);
    try {
      const body = {
        name: name.trim(),
        profile: profile.trim() || profileName(name),
        description: description.trim(),
        options: optionsOf(rows) as ProfileOption[],
      };
      const saved = await saveJobPreset(existing ? existing.id : null, body);
      select({ kind: 'job-preset', id: saved.id });
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  async function remove() {
    if (!existing) return;
    const ok = await confirmAction({
      title: `Remove the preset ${existing.name}?`,
      body: 'Only the preset goes. Profiles made from it stay on their units.',
      confirmLabel: 'Remove',
      danger: true,
    });
    if (!ok) return;
    try {
      await deleteJobPreset(existing.id);
      select(null);
    } catch (e) {
      setError(e);
    }
  }

  return (
    <>
      <div className="cx-sheet__head">
        <span className="cx-sheet__icon">
          <Timer size={16} />
        </span>
        <div className="cx-sheet__titles">
          <div className="cx-sheet__title">{existing ? existing.name : 'New job preset'}</div>
          <div className="cx-sheet__sub">{readOnly ? 'a preset of the dashboard' : 'a job preset of yours'}</div>
        </div>
      </div>
      <section className="cx-sheet__section">
        <div className="cx-sheet__note">
          A job preset is a set of further <code>sbatch</code> options. Drag it onto a unit that runs in Slurm jobs: it becomes a{' '}
          <b>job profile</b> of that unit. When the shared job starts, or an agent submits a private job, it can pick the profile;
          the job then gets these options on top of the machine’s Slurm settings, and an option here replaces the machine’s value of
          the same name.
        </div>
        {readOnly ? (
          <>
            {existing?.description && <div className="cx-sheet__note">{existing.description}</div>}
            <dl className="cx-facts">
              <dt>Profile name</dt>
              <dd>
                <code>{existing?.profile}</code>
              </dd>
              <dt>sbatch gets</dt>
              <dd>
                <code>{optionsText(existing?.options ?? [])}</code>
              </dd>
            </dl>
            <div className="cx-sheet__row">
              <Button size="sm" onClick={() => select({ kind: 'job-preset', id: 'new', from: existing?.id })}>
                <Copy size={13} /> Copy and change
              </Button>
            </div>
          </>
        ) : (
          <>
            <Field label="Name" hint="As the shelf shows it.">
              {(id) => <TextInput id={id} value={name} maxLength={60} disabled={busy} onChange={(e) => setName(e.target.value)} />}
            </Field>
            <Field
              label="Profile name"
              hint="The name a unit's profile gets, and that jobs pick it by. Letters, digits, '.', '_' and '-'."
            >
              {(id) => (
                <TextInput
                  id={id}
                  value={profile}
                  placeholder={profileName(name || 'profile')}
                  maxLength={64}
                  disabled={busy}
                  onChange={(e) => setProfile(e.target.value)}
                />
              )}
            </Field>
            <Field label="What it is for" hint="Optional; shown with the preset.">
              {(id) => (
                <TextInput id={id} value={description} maxLength={300} disabled={busy} onChange={(e) => setDescription(e.target.value)} />
              )}
            </Field>
            <div className="cx-sheet__h">sbatch options</div>
            <OptionRows rows={rows} onChange={setRows} disabled={busy} />
            <div className="cx-sheet__note">
              <code>sinfo</code> on the login host lists the partitions. <code>account</code> replaces the machine’s account for these
              jobs.
            </div>
            <div className="cx-sheet__row">
              <Button size="sm" variant="primary" disabled={busy || !ok} onClick={() => void save()}>
                Save preset
              </Button>
              {existing && (
                <Button size="sm" variant="danger" disabled={busy} onClick={() => void remove()}>
                  <Trash2 size={13} /> Remove
                </Button>
              )}
              {busy && <Spinner />}
            </div>
          </>
        )}
        <ErrorText error={error} />
      </section>
    </>
  );
}

// ------------------------------------------------------------------------------- unit profiles

/** A Slurm unit's job profiles in its sheet: list, edit, remove, and the form a drop opens. */
export function UnitProfiles({ unit, m }: { unit: Unit; m: Model }) {
  const draft = useCompute((s) => (s.draft?.unit === unit.id ? s.draft : null));
  const setDraft = useCompute((s) => s.setDraft);
  const presets = useCompute((s) => s.presets);
  const [error, setError] = useState<unknown>(null);
  const machine = unit.parent ? m.units[unit.parent] : unit;
  const editable = !!machine?.own_file;
  const known = m.topology.gateway.job_profiles;

  async function remove(name: string) {
    const ok = await confirmAction({
      title: `Remove the job profile ${name}?`,
      body: 'Jobs that run keep their options. New jobs can no longer pick it.',
      confirmLabel: 'Remove',
      danger: true,
    });
    if (!ok) return;
    try {
      setError(null);
      await removeJobProfile(unit.id, name);
    } catch (e) {
      setError(e);
    }
  }

  return (
    <section className="cx-sheet__section">
      <h3 className="cx-sheet__h">Job profiles</h3>
      <div className="cx-sheet__note">
        Further <code>sbatch</code> options a job of {unit.name} can pick, such as another partition or a longer time limit.{' '}
        {unit.parent ? 'This environment has its own; it does not get those of the machine.' : 'Its environments have their own.'} Drag
        a job preset from the shelf onto it to add one.
      </div>
      {!known && <div className="cx-sheet__note cx-sheet__note--warn">The gateway on this computer does not know job profiles yet: update computeMCP first.</div>}
      {unit.job_profiles.length > 0 && (
        <dl className="cx-facts cx-profile__list">
          {unit.job_profiles.map((p) => (
            <div key={p.name} className="cx-profile__item">
              <dt>
                <code>{p.name}</code>
              </dt>
              <dd>
                <code>{optionsText(p.options)}</code>
                {editable && known && (
                  <span className="cx-profile__actions">
                    <button
                      type="button"
                      className="cx-icon-btn cx-icon-btn--small"
                      aria-label={`Change the job profile ${p.name}`}
                      onClick={() => setDraft({ unit: unit.id, name: p.name, options: p.options, editing: true, from: '' })}
                    >
                      <Pencil size={11} />
                    </button>
                    <button
                      type="button"
                      className="cx-icon-btn cx-icon-btn--small"
                      aria-label={`Remove the job profile ${p.name}`}
                      onClick={() => void remove(p.name)}
                    >
                      <Trash2 size={11} />
                    </button>
                  </span>
                )}
              </dd>
            </div>
          ))}
        </dl>
      )}
      {!editable && <div className="cx-sheet__note">The machine is not a file of its own: change its job profiles in its configuration file.</div>}
      {draft && <ProfileForm key={`${draft.name}:${draft.from}`} draft={draft} unit={unit} onDone={() => setDraft(null)} />}
      {!draft && editable && known && (
        <div className="cx-sheet__row">
          {(presets ?? []).length > 0 && (
            <select
              className="ad-input cx-profile__pick"
              aria-label={`Add a job profile to ${unit.name} from a preset`}
              value=""
              onChange={(e) => {
                const preset = presets?.find((p) => p.id === e.target.value);
                if (preset) setDraft(draftOf(preset, unit));
              }}
            >
              <option value="">Add from a preset…</option>
              {(presets ?? []).map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          )}
        </div>
      )}
      <ErrorText error={error} />
    </section>
  );
}

function ProfileForm({ draft, unit, onDone }: { draft: ProfileDraft; unit: Unit; onDone: () => void }) {
  const [name, setName] = useState(draft.name);
  const [rows, setRows] = useState<Row[]>(rowsOf(draft.options));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const taken = !draft.editing && unit.job_profiles.some((p) => p.name === name.trim());
  const empty = rows.some((r) => r.key.trim() && !r.value.trim() && ['partition', 'time', 'qos', 'constraint', 'account'].includes(r.key.trim()));
  const ok = PROFILE_NAME.test(name.trim()) && !taken && rowsOk(rows) && !empty;

  async function save() {
    setBusy(true);
    setError(null);
    try {
      await saveJobProfile(unit.id, name.trim(), optionsOf(rows) as ProfileOption[]);
      onDone();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="cx-profile__form">
      {draft.from && (
        <div className="cx-sheet__note">
          From the preset <b>{draft.from}</b>. Check the values, then save: the profile is written into the machine’s file and the
          gateway reloads.
        </div>
      )}
      <Field label="Profile name" hint={taken ? `${unit.name} has a profile of this name already.` : 'Jobs pick it by this name.'}>
        {(id) => (
          <TextInput id={id} value={name} maxLength={64} disabled={busy || draft.editing} onChange={(e) => setName(e.target.value)} />
        )}
      </Field>
      <OptionRows rows={rows} onChange={setRows} disabled={busy} />
      {empty && <div className="cx-sheet__note cx-sheet__note--warn">Fill in the empty values (partition, time, …): sbatch needs one.</div>}
      <div className="cx-sheet__row">
        <Button size="sm" variant="primary" disabled={busy || !ok} onClick={() => void save()}>
          {draft.editing ? 'Save profile' : `Add to ${unit.name}`}
        </Button>
        <Button size="sm" disabled={busy} onClick={onDone}>
          Cancel
        </Button>
        {busy && <Spinner />}
      </div>
      <ErrorText error={error} />
    </div>
  );
}
