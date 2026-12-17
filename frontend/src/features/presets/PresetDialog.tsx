/** Add, edit or delete a preset in General or the current project. */
import { useEffect, useRef, useState } from 'react';
import { api, unwrap } from '../../api/client';
import { ModelFields, RuntimeFields } from '../../app/CreateAgentDialog';
import { createAgentSections, useRegistry, type AgentDraft } from '../../app/registry';
import { Button, Checkbox, confirmAction, Dialog, ErrorText, Field, Row, Section, Select, Spacer, Stack, TextArea, TextInput } from '../../ui';
import { COLOUR_NAMES, ICON_NAMES, presetColour, PresetIcon } from '../canvas/icons';
import { BASE_SKILLS, RANKS, roleOf } from '../inspector/settings';
import { PlanModeField } from '../inspector/planMode';
import { usePresets, useProjectPresets } from '../palette/presets';
import { useSkills, wireSkillEvents } from '../skills/api';
import type { PresetInfo } from './api';
import { presetBody, presetDraft, readLogo, splitSentence, withDescription, type PresetDraft } from './draft';
import { PresetFiles } from './PresetFiles';

const ROLES = [
  { value: 'plain', label: 'Plain agent: messages over the channels drawn to it' },
  { value: 'coordinator', label: 'Coordinator: messages everyone in its scope' },
  { value: 'manager', label: 'Manager: also creates, changes and deletes agents there' },
];

/** `preset` null: a new one. */
export function PresetDialog({
  preset,
  project = null,
  onClose,
  initial,
  from,
  left = [],
}: {
  preset: PresetInfo | null;
  project?: string | null;
  onClose: () => void;
  /** A draft to start from (a node saved as a preset). */
  initial?: PresetDraft;
  /** The node it is made from, for the title. */
  from?: string;
  /** What that node has that the preset does not take. */
  left?: string[];
}) {
  const query = { project };
  const at = (id: string) => ({ params: { path: { preset_id: id }, query } });
  const sections = useRegistry(createAgentSections).filter((s) => s.presets);
  const [draft, setDraft] = useState<PresetDraft>(() => initial ?? presetDraft(preset));
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const { agent, description } = draft;
  const change = (patch: Partial<PresetDraft>) => setDraft((d) => ({ ...d, ...patch }));
  const update = (patch: Partial<AgentDraft>) => setDraft((d) => ({ ...d, agent: { ...d.agent, ...patch } }));
  const copied = withDescription(agent.role_instructions ?? '', description);

  const run = async (request: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await request();
      void (project ? useProjectPresets : usePresets).getState().load();
      onClose();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };
  const save = () => {
    const problem = (!agent.name.trim() && 'Name is required') || sections.map((s) => s.validate?.(agent)).find(Boolean);
    if (problem) return setError(problem);
    const body = presetBody(draft, preset);
    void run(() =>
      unwrap(preset ? api.PUT('/api/presets/{preset_id}', { ...at(preset.id), body }) : api.POST('/api/presets', { params: { query }, body })),
    );
  };
  const remove = async (own: PresetInfo) => {
    const ok = await confirmAction({
      title: own.overrides_builtin ? `Reset ${own.name} to the built-in preset?` : `Delete preset ${own.name}?`,
      body: own.overrides_builtin
        ? 'Your changes to this preset are lost. Agents made from it stay as they are.'
        : `It leaves the palette of ${project ? 'this project' : 'every project'}. Agents made from it stay as they are.`,
      confirmLabel: own.overrides_builtin ? 'Reset' : 'Delete',
      danger: true,
    });
    if (ok) await run(() => unwrap(api.DELETE('/api/presets/{preset_id}', at(own.id))));
  };

  return (
    <Dialog
      title={preset ? `Edit preset ${preset.name}` : from ? `Add ${from} as a preset` : 'Add preset'}
      onClose={onClose}
      footer={
        <>
          {preset?.source === 'user' && (
            <Button variant="danger" onClick={() => void remove(preset)} disabled={busy}>
              {preset.overrides_builtin ? 'Reset to built-in' : 'Delete preset'}
            </Button>
          )}
          <ErrorText error={error} />
          <Spacer />
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={save} disabled={busy}>
            {preset ? 'Save' : 'Add preset'}
          </Button>
        </>
      }
    >
      <Stack>
        <p className="pr-muted">
          Starting values for new agents in {project ? 'this project only' : 'every project'}.
          {preset && ' Agents made from it before do not change.'}
          {from &&
            ` It takes ${from}'s setup: model and thinking level, role, capabilities, skills, options, setup files and bundles. Its workspace and session stay with it.`}
          {preset?.source === 'builtin' &&
            ' This is a built-in preset: saving keeps your own version of it, which later updates do not change. You can reset it at any time.'}
        </p>
        <Field label="Name">
          {(id) => <TextInput id={id} autoFocus maxLength={100} value={agent.name} onChange={(e) => update({ name: e.target.value })} />}
        </Field>
        <LogoField
          logo={draft.logo === undefined ? (preset?.logo ?? null) : draft.logo}
          icon={draft.icon}
          onChange={(logo) => {
            setError(null);
            change({ logo });
          }}
          onError={setError}
        />
        <LookField icon={draft.icon} colour={draft.colour} onChange={change} />
        <Field label="Description" hint="Shown in the palette">
          {(id) => <TextArea id={id} rows={2} value={description} onChange={(e) => change({ description: e.target.value })} />}
        </Field>
        <Row>
          <Button size="sm" disabled={copied === (agent.role_instructions ?? '')} onClick={() => update({ role_instructions: copied })}>
            Copy description to role instructions
          </Button>
        </Row>
        <Field label="Role instructions">
          {(id) => <TextArea id={id} rows={5} value={agent.role_instructions ?? ''} onChange={(e) => update({ role_instructions: e.target.value })} />}
        </Field>
        <RoleField agent={agent} update={update} />
        <ModelFields draft={agent} update={update} inheritFrom="where the agent is created" />
        <PlanModeField
          checked={agent.options?.plan_mode ?? false}
          onChange={(plan_mode) => update({ options: { ...agent.options, plan_mode } as AgentDraft['options'] })}
        />
        <RuntimeFields draft={agent} update={update} />
      </Stack>
      {sections.map(({ id, title, component: SectionBody }) => (
        <Section key={id} title={title}>
          <SectionBody draft={agent} update={update} />
        </Section>
      ))}
      <Section title="Files and folders copied in">
        <PresetFiles value={draft.files} onChange={(files) => change({ files })} />
        {left.length > 0 && (
          <div className="pr-muted" role="note">
            Not taken along:
            <ul>
              {left.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          </div>
        )}
      </Section>
      <Section title="Skills">
        <SkillPicker value={agent.skills ?? []} onChange={(skills) => update({ skills })} />
      </Section>
      <Section title="Timer and rank">
        <TimerAndRank draft={draft} onChange={change} />
      </Section>
    </Dialog>
  );
}

function LogoField({
  logo,
  icon,
  onChange,
  onError,
}: {
  logo: string | null;
  icon?: string;
  onChange: (logo: string | null) => void;
  onError: (error: unknown) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  return (
    <Field label="Logo" hint="PNG or SVG, at most 512 KiB; without one the preset shows an icon">
      {(id) => (
        <Row>
          <span className="pr-logo">
            <PresetIcon name={icon} logo={logo} size={20} />
          </span>
          <input
            ref={input}
            id={id}
            type="file"
            accept=".png,.svg,image/png,image/svg+xml"
            hidden
            onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = ''; // the same file can be chosen again
              if (file) readLogo(file).then(onChange, onError);
            }}
          />
          <Button size="sm" onClick={() => input.current?.click()}>
            {logo ? 'Change logo…' : 'Choose logo…'}
          </Button>
          {logo && (
            <Button size="sm" variant="ghost" onClick={() => onChange(null)}>
              Remove logo
            </Button>
          )}
        </Row>
      )}
    </Field>
  );
}

/** Colour, and the icon shown when there is no logo. */
function LookField({ icon, colour, onChange }: Pick<PresetDraft, 'icon' | 'colour'> & { onChange: (patch: Partial<PresetDraft>) => void }) {
  // A name written into the file by hand stays, although it is not offered.
  const icons = ICON_NAMES.includes(icon) ? ICON_NAMES : [icon, ...ICON_NAMES];
  const colours = COLOUR_NAMES.includes(colour) ? COLOUR_NAMES : [colour, ...COLOUR_NAMES];
  return (
    <>
      <div className="pr-look" role="group" aria-label="Icon" style={{ color: presetColour(colour) }}>
        {icons.map((name) => (
          <button key={name} type="button" className="pr-look__icon" title={name} aria-label={name} aria-pressed={name === icon} onClick={() => onChange({ icon: name })}>
            <PresetIcon name={name} />
          </button>
        ))}
      </div>
      <div className="pr-look" role="group" aria-label="Colour">
        {colours.map((name) => (
          <button
            key={name}
            type="button"
            className="pr-look__colour"
            title={name}
            aria-label={name}
            aria-pressed={name === colour}
            style={{ background: presetColour(name) }}
            onClick={() => onChange({ colour: name })}
          />
        ))}
      </div>
    </>
  );
}

/** The same settings as in an agent's "Wake timer" and "Role". */
function TimerAndRank({ draft, onChange }: { draft: PresetDraft; onChange: (patch: Partial<PresetDraft>) => void }) {
  return (
    <Stack>
      <Field label="Wake interval (seconds)" hint="0 turns the timer off. Wakes only while idle, never stacked.">
        {(id) => (
          <TextInput id={id} type="number" min={0} step={1} value={String(draft.wake_interval_s)} onChange={(e) => onChange({ wake_interval_s: Number(e.target.value) })} />
        )}
      </Field>
      {draft.wake_interval_s > 0 && (
        <Field label="Wake prompt">
          {(id) => <TextArea id={id} rows={3} value={draft.wake_prompt} onChange={(e) => onChange({ wake_prompt: e.target.value })} />}
        </Field>
      )}
      {draft.wake_interval_s > 0 && draft.agent.capabilities?.includes('bridges.spawn') && (
        <Checkbox
          label="Skip the wake while no bridge is open or asked for in its scope"
          checked={draft.wake_for_bridges}
          onChange={(wake_for_bridges) => onChange({ wake_for_bridges })}
        />
      )}
      <Field label="Rank" hint="Its place in the chain of command.">
        {(id) => (
          <Select id={id} value={draft.rank ?? ''} onChange={(e) => onChange({ rank: (e.target.value || null) as PresetDraft['rank'] })} options={RANKS} />
        )}
      </Field>
      <Checkbox
        label="Limit which presets it may create"
        checked={draft.spawns !== null}
        onChange={(on) => onChange({ spawns: on ? ['worker'] : null })}
      />
      {draft.spawns !== null && (
        <Field label="May create only these presets" hint="Preset ids, separated by commas.">
          {(id) => (
            <TextInput
              id={id}
              defaultValue={draft.spawns?.join(', ')}
              onChange={(e) => onChange({ spawns: e.target.value.split(',').map((s) => s.trim()).filter(Boolean) })}
            />
          )}
        </Field>
      )}
    </Stack>
  );
}

function RoleField({ agent, update }: { agent: AgentDraft; update: (patch: Partial<AgentDraft>) => void }) {
  const { coordinator = false, manager = false } = agent.options ?? {};
  return (
    <Field label="Role in the network">
      {(id) => (
        <Select
          id={id}
          value={roleOf({ coordinator, manager })}
          onChange={(e) =>
            update({
              options: { ...agent.options, coordinator: e.target.value === 'coordinator', manager: e.target.value === 'manager' } as AgentDraft['options'],
            })
          }
          options={ROLES}
        />
      )}
    </Field>
  );
}

function SkillPicker({ value, onChange }: { value: string[]; onChange: (skills: string[]) => void }) {
  const skills = useSkills((s) => s.skills);
  const loaded = useSkills((s) => s.loaded);
  useEffect(() => {
    wireSkillEvents();
    if (!loaded) void useSkills.getState().refresh();
  }, [loaded]);
  const known = skills.filter((s) => !BASE_SKILLS.includes(s.name));
  // A skill deleted since is still listed, so it can be unticked: the server refuses it.
  const gone = loaded ? value.filter((name) => !skills.some((s) => s.name === name)) : [];
  return (
    <div className="pr-skills">
      {[...known.map((s) => ({ name: s.name, about: s.description })), ...gone.map((name) => ({ name, about: 'no longer exists' }))].map(
        ({ name, about }) => (
          <Checkbox
            key={name}
            label={<SkillLabel name={name} about={about} />}
            checked={value.includes(name)}
            onChange={(on) => onChange(on ? [...value, name] : value.filter((s) => s !== name))}
          />
        ),
      )}
    </div>
  );
}

/** Name and first sentence; the rest unfolds. A button inside a label does not tick its box. */
function SkillLabel({ name, about }: { name: string; about: string }) {
  const [open, setOpen] = useState(false);
  const [first, more] = splitSentence(about);
  return (
    <span className="ad-settings__cap">
      <code>{name}</code>
      <span className="ad-muted">
        {open ? about : first}{' '}
        {more && (
          <button type="button" className="pr-more" aria-expanded={open} aria-label={`More about ${name}`} onClick={() => setOpen(!open)}>
            {open ? '▾ Less' : '▸ More'}
          </button>
        )}
      </span>
    </span>
  );
}
