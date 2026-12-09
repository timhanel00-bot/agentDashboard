import { fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { describe, expect, it } from 'vitest';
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

function Harness() {
  const [value, setValue] = useState<ModelChoice>({ agent_cli: 'claude', model: 'opus', effort: 'max' });
  return <ModelPicker value={value} onChange={(c) => setValue((v) => ({ ...v, ...c }))} catalogue={catalogue} />;
}

const options = (label: string) =>
  [...(screen.getByLabelText(label) as HTMLSelectElement).options].map((o) => o.textContent);

describe('model picker', () => {
  it('lists the vendor models and lets the effort stages follow the model', () => {
    render(<Harness />);
    expect(options('Model')).toEqual(['CLI default', 'Opus', 'Tiny', 'Other…']);
    expect(options('Effort')).toEqual(['CLI default', 'LOW', 'MAX']);

    // A model without stages hides Effort.
    fireEvent.change(screen.getByLabelText('Model'), { target: { value: 'tiny' } });
    expect(screen.queryByLabelText('Effort')).toBeNull();

    // Another vendor: its models, model and effort back to the CLI default.
    fireEvent.change(screen.getByLabelText('Provider'), { target: { value: 'codex' } });
    expect(options('Model')).toEqual(['CLI default', 'GPT-X', 'Other…']);
    expect((screen.getByLabelText('Model') as HTMLSelectElement).value).toBe('');
    expect(screen.queryByLabelText('Effort')).toBeNull(); // codex names no default stages

    fireEvent.change(screen.getByLabelText('Model'), { target: { value: 'gpt-x' } });
    expect(options('Effort')).toEqual(['CLI default', 'MINIMAL', 'ULTRA']);

    fireEvent.change(screen.getByLabelText('Model'), { target: { value: '__other__' } });
    expect(screen.getByLabelText('Model id')).toBeTruthy();
  });
});
