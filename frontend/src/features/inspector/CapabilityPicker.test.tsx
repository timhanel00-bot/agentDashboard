import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { asksAtCreation, type Preset } from '../palette/presets';
import { CapabilityPicker, toggleCapability } from './CapabilityPicker';

describe('capability options', () => {
  it('groups related capabilities and opens only the groups with something ticked', () => {
    const { container, rerender } = render(<CapabilityPicker value={['skills.read']} role="plain" onChange={vi.fn()} />);
    const groups = () =>
      [...container.querySelectorAll('details')].map((d) => [d.querySelector('summary')!.textContent, d.open]);
    expect(groups()).toEqual([
      ['Network 0 of 5 on', false],
      ['Agents 0 of 4 on', false],
      ['Presets 0 of 1 on', false],
      ['Skills 1 of 2 on', true],
      ['Repositories 0 of 12 on', false],
      ['Compute 0 of 5 on', false],
    ]);
    expect(screen.getByRole('checkbox', { name: /attention\.manage/ }).closest('details')).toBeNull();
    // Unticking the last box keeps the group open; a role that grants some opens theirs.
    rerender(<CapabilityPicker value={[]} role="manager" onChange={vi.fn()} />);
    expect(groups()).toEqual([
      ['Network 3 of 5 on', true],
      ['Agents 3 of 4 on', true],
      ['Presets 0 of 1 on', false],
      ['Skills 0 of 2 on', true],
      ['Repositories 0 of 12 on', false],
      ['Compute 0 of 5 on', false],
    ]);
  });

  it('shows what lets a coordinator message its scope, ticked and locked', () => {
    const box = () => screen.getByRole('checkbox', { name: /messages\.scope/ }) as HTMLInputElement;
    const { rerender } = render(<CapabilityPicker value={[]} role="coordinator" onChange={vi.fn()} />);
    expect([box().checked, box().disabled]).toEqual([true, true]);
    expect(screen.getByText(/from the coordinator role/)).toBeTruthy();
    rerender(<CapabilityPicker value={[]} role="plain" onChange={vi.fn()} />);
    expect([box().checked, box().disabled]).toEqual([false, false]);
  });

  it('offers agents.tune below agents.configure, which a manager holds by its role', () => {
    const onChange = vi.fn();
    const { rerender } = render(<CapabilityPicker value={[]} role="manager" onChange={onChange} />);
    const box = () => screen.getByRole('checkbox', { name: /agents\.tune/ }) as HTMLInputElement;
    expect([box().checked, box().disabled]).toEqual([false, false]);
    expect(box().closest('details')?.querySelector('summary')?.textContent).toBe('Agents 3 of 4 on');
    fireEvent.click(box());
    expect(onChange).toHaveBeenLastCalledWith(['agents.tune']); // the role's own is not added
    rerender(<CapabilityPicker value={[]} role="plain" onChange={onChange} />);
    fireEvent.click(box());
    expect(onChange).toHaveBeenLastCalledWith(['agents.configure', 'agents.tune']);
  });

  it('shows the repo options below repos.manage, each with its own box and off by default', () => {
    const onChange = vi.fn();
    render(<CapabilityPicker value={['repos.manage']} role="plain" onChange={onChange} />);
    expect(screen.getByText('1 of 12 on')).toBeTruthy();
    for (const name of [/repos\.publish/, /repos\.pr/, /repos\.comment/, /repos\.approve/, /repos\.automerge/, /repos\.merge/])
      expect((screen.getByRole('checkbox', { name }) as HTMLInputElement).checked).toBe(false);
    fireEvent.click(screen.getByRole('checkbox', { name: /repos\.pr/ }));
    expect(onChange).toHaveBeenCalledWith(['repos.manage', 'repos.pr']);
  });

  it('offers bridges.spawn in its own Compute group, off by default, with both modes to choose from', () => {
    const onChange = vi.fn();
    const { container } = render(<CapabilityPicker value={[]} role="manager" onChange={onChange} />);
    const box = screen.getByRole('checkbox', { name: /bridges\.spawn/ }) as HTMLInputElement;
    expect(box.closest('details')?.querySelector('summary')?.textContent).toBe('Compute 0 of 5 on');
    // Not part of any role: off for a manager too, and the user may tick it on any agent.
    expect([box.checked, box.disabled]).toEqual([false, false]);
    expect(container.textContent).toMatch(/No tick below: asks you for every request/);
    expect(container.textContent).toMatch(/after one approval per machine/);
    fireEvent.click(box);
    expect(onChange).toHaveBeenCalledWith(['bridges.spawn']);
    fireEvent.click(screen.getByRole('checkbox', { name: /after one approval per machine/ }));
    expect(onChange).toHaveBeenCalledWith(['bridges.spawn', 'bridges.manage']);
  });

  it('stresses the mode that counts, and says when an option has no effect', () => {
    const { rerender } = render(<CapabilityPicker value={['bridges.spawn']} role="plain" onChange={() => undefined} />);
    expect(screen.getByText(/asks you for every request/).tagName).toBe('STRONG');
    rerender(<CapabilityPicker value={['bridges.spawn', 'bridges.manage']} role="plain" onChange={() => undefined} />);
    expect(screen.getByText(/asks you for every request/).tagName).not.toBe('STRONG');
    rerender(<CapabilityPicker value={['bridges.spawn', 'bridges.inspect']} role="plain" onChange={() => undefined} />);
    expect(screen.getByText(/no effect now: bridges\.manage is off/)).toBeTruthy();
  });

  it('opens the create dialog for presets the user decides on', () => {
    expect(asksAtCreation({ capabilities: ['network.read', 'bridges.spawn'] } as Preset)).toBe(true);
    expect(asksAtCreation({ capabilities: ['repos.manage'] } as Preset)).toBe(true);
    expect(asksAtCreation({ capabilities: ['network.read'] } as Preset)).toBe(false);
  });

  it('ticks the base with an option and unticks the options with the base', () => {
    expect(toggleCapability([], 'repos.merge', true)).toEqual(['repos.manage', 'repos.merge']);
    expect(toggleCapability(['skills.read', 'repos.manage', 'repos.pr'], 'repos.manage', false)).toEqual(['skills.read']);
    expect(toggleCapability(['repos.manage', 'repos.pr'], 'repos.pr', false)).toEqual(['repos.manage']);
  });

  it('brings transcripts.read along with tasks.observe and drops it with its base', () => {
    expect(toggleCapability([], 'tasks.observe', true)).toEqual(['transcripts.read', 'tasks.observe']);
    expect(toggleCapability(['transcripts.read', 'tasks.observe'], 'transcripts.read', false)).toEqual([]);
    expect(toggleCapability(['transcripts.read', 'tasks.observe'], 'tasks.observe', false)).toEqual(['transcripts.read']);
  });
});

it('lets every manager get repos.publish, a top-level one too', () => {
  const onChange = vi.fn();
  render(<CapabilityPicker value={['repos.manage']} role="manager" onChange={onChange} />);
  const box = screen.getByRole('checkbox', { name: /^repos\.publish/ }) as HTMLInputElement;
  expect(box.disabled).toBe(false);
  fireEvent.click(box);
  expect(onChange).toHaveBeenCalledWith(['repos.manage', 'repos.publish']);
});
