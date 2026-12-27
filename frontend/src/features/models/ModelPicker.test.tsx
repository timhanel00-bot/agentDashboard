import { act, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { dispatchEvent } from '../../app/store';
import type { ModelCatalogue } from './catalogue';
import { ModelPicker, type ModelChoice } from './ModelPicker';

const stage = (id: string) => ({ id, label: id.toUpperCase() });
const catalogue: ModelCatalogue = {
  errors: {},
  vendors: [
    {
      id: 'claude',
      name: 'Claude Code',
      default_efforts: [stage('low'), stage('high')],
      models: [
        { id: 'opus', label: 'Opus', efforts: [stage('low'), stage('max')], source: 'builtin' },
        { id: 'tiny', label: 'Tiny', efforts: [], source: 'builtin' },
      ],
    },
    {
      id: 'codex',
      name: 'Codex',
      default_efforts: [],
      models: [{ id: 'gpt-x', label: 'GPT-X', efforts: [stage('minimal'), stage('ultra')], source: 'session' }],
    },
  ],
};

function Harness({ ownStages = false, inherit = false }: { ownStages?: boolean; inherit?: boolean }) {
  const [value, setValue] = useState<ModelChoice>({ agent_cli: 'claude', model: 'opus', thinking: 'xhigh' });
  const [inherited, setInherited] = useState(inherit);
  return (
    <ModelPicker
      value={value}
      onChange={(c) => {
        setInherited(false);
        setValue((v) => ({ ...v, ...c }));
      }}
      catalogue={catalogue}
      ownStages={ownStages}
      modelInherit={inherit ? { inherited, label: 'Codex · GPT-X (project)', onInherit: () => setInherited(true) } : undefined}
    />
  );
}

const options = (label: string) =>
  [...(screen.getByLabelText(label) as HTMLSelectElement).options].map((o) => o.textContent);
const hint = () => screen.getByLabelText('Thinking level').closest('.ad-field')?.textContent ?? '';

describe('model picker', () => {
  it('refreshes an open picker when a restarted session reports its models', async () => {
    const fetch = vi.fn()
      .mockResolvedValueOnce(Response.json({ ...catalogue, vendors: [{ ...catalogue.vendors[1], models: [
        { id: 'old', label: 'Old', efforts: [], source: 'session' },
      ] }] }))
      .mockResolvedValueOnce(Response.json(catalogue));
    vi.stubGlobal('fetch', fetch);
    try {
      render(<ModelPicker value={{ agent_cli: 'codex', model: null, thinking: null }} onChange={() => {}} />);
      expect(await screen.findByRole('option', { name: 'Old' })).toBeTruthy();
      expect(options('Model')).not.toContain('GPT-X');
      act(() => dispatchEvent({ type: 'models.updated', ts: '', data: { provider: 'codex' } }));
      expect(await screen.findByRole('option', { name: 'GPT-X' })).toBeTruthy();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('keeps the thinking level across vendors and names the stage each model gets', () => {
    render(<Harness />);
    expect(options('Model')).toEqual(['CLI default', 'Opus', 'Tiny', 'Other…']);
    expect(options('Thinking level')).toEqual(['CLI default', 'Low', 'Medium', 'High', 'Extra high', 'Max']);
    expect(hint()).toContain('Claude Code gets “max”'); // Opus offers low and max: xhigh is nearer max

    fireEvent.change(screen.getByLabelText('Model'), { target: { value: 'tiny' } });
    expect(hint()).toContain('offers no thinking stages for this model');

    // Another vendor: the model goes back to the CLI default, the level stays.
    fireEvent.change(screen.getByLabelText('Provider'), { target: { value: 'codex' } });
    expect((screen.getByLabelText('Model') as HTMLSelectElement).value).toBe('');
    expect((screen.getByLabelText('Thinking level') as HTMLSelectElement).value).toBe('xhigh');
    fireEvent.change(screen.getByLabelText('Model'), { target: { value: 'gpt-x' } });
    expect(hint()).toContain('Codex gets “ultra”');

    fireEvent.change(screen.getByLabelText('Model'), { target: { value: '__other__' } });
    expect(screen.getByLabelText('Model id')).toBeTruthy();
  });

  it('offers an agent the model\'s own stages outside the scale', () => {
    render(<Harness ownStages />);
    fireEvent.change(screen.getByLabelText('Provider'), { target: { value: 'codex' } });
    fireEvent.change(screen.getByLabelText('Model'), { target: { value: 'gpt-x' } });
    expect(options('Thinking level')).toContain('ULTRA (Codex only)');
    expect(options('Thinking level')).toContain('MINIMAL (Codex only)');
  });

  it('shows the inherited provider and hides the model while it is inherited', () => {
    render(<Harness inherit />);
    expect(options('Provider')[0]).toBe('Inherited: Codex · GPT-X (project)');
    expect(screen.queryByLabelText('Model')).toBeNull();
    fireEvent.change(screen.getByLabelText('Provider'), { target: { value: 'claude' } });
    expect(screen.getByLabelText('Model')).toBeTruthy();
  });
});
