/**
 * Add, change or delete a user preset (PLAN.md 6.2): the create dialog's fields, kept for every
 * project instead of making one agent, plus a description and a logo.
 */
import { useEffect, useRef, useState } from 'react';
import { api, unwrap } from '../../api/client';
import { ModelFields, RuntimeFields } from '../../app/CreateAgentDialog';
import { createAgentSections, useRegistry, type AgentDraft } from '../../app/registry';
import { Button, Checkbox, confirmAction, Dialog, ErrorText, Field, Row, Section, Select, Spacer, Stack, TextArea, TextInput } from '../../ui';
import { PresetIcon } from '../canvas/icons';
import { BASE_SKILLS, roleOf } from '../inspector/settings';
import { usePresets } from '../palette/presets';
import { useSkills, wireSkillEvents } from '../skills/api';
import type { PresetInfo } from './api';
import { presetBody, presetDraft, readLogo, splitSentence, withDescription, type PresetDraft } from './draft';

const ROLES = [
  { value: 'plain', label: 'Plain agent: messages over the channels drawn to it' },
  { value: 'coordinator', label: 'Coordinator: messages everyone in its scope' },
  { value: 'manager', label: 'Manager: also creates, changes and deletes agents there' },
];

const at = (id: string) => ({ params: { path: { preset_id: id } } });

/** `preset` null: a new one. */
export function PresetDialog({ preset, onClose }: { preset: PresetInfo | null; onClose: () => void }) {
  const sections = useRegistry(createAgentSections).filter((s) => s.presets);
  const [draft, setDraft] = useState<PresetDraft>(() => presetDraft(preset));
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
      void usePresets.getState().load();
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
      unwrap(preset ? api.PUT('/api/presets/{preset_id}', { ...at(preset.id), body }) : api.POST('/api/presets', { body })),
    );
  };
  const remove = async (own: PresetInfo) => {
    const ok = await confirmAction({
      title: `Delete preset ${own.name}?`,
      body: own.overrides_builtin
        ? 'The built-in preset of the same id takes its place again. Agents made from it stay as they are.'
        : 'It leaves the palette of every project. Agents made from it stay as they are.',
      confirmLabel: 'Delete',
      danger: true,
    });
    if (ok) await run(() => unwrap(api.DELETE('/api/presets/{preset_id}', at(own.id))));
  };

  return (
    <Dialog
      title={preset ? `Edit preset ${preset.name}` : 'Add preset'}
      onClose={onClose}
      footer={
        <>
          {preset && (
            <Button variant="danger" onClick={() => void remove(preset)} disabled={busy}>
              Delete preset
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
          Starting values for new agents, in the palette of every project.
          {preset && ' Agents made from it before do not change.'}
        </p>
        <Field label="Name">
          {(id) => <TextInput id={id} autoFocus maxLength={100} value={agent.name} onChange={(e) => update({ name: e.target.value })} />}
        </Field>
        <LogoField
          logo={draft.logo === undefined ? (preset?.logo ?? null) : draft.logo}
          icon={preset?.icon}
          onChange={(logo) => {
            setError(null);
            change({ logo });
          }}
          onError={setError}
        />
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
        <Checkbox label="Use the project's model" checked={draft.projectModel} onChange={(projectModel) => change({ projectModel })} />
        {!draft.projectModel && <ModelFields draft={agent} update={update} />}
        <RuntimeFields draft={agent} update={update} />
      </Stack>
      {sections.map(({ id, title, component: SectionBody }) => (
        <Section key={id} title={title}>
          <SectionBody draft={agent} update={update} />
        </Section>
      ))}
      <Section title="Skills">
        <SkillPicker value={agent.skills ?? []} onChange={(skills) => update({ skills })} />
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
