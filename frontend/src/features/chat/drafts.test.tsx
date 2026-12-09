import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { Composer } from './Composer';

describe('composer drafts', () => {
  it('keeps an unsent prompt per agent when the composer goes away and comes back', () => {
    const first = render(<Composer agentId="a1" running busy={false} />);
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'half a prompt' } });
    first.unmount();
    const other = render(<Composer agentId="a2" running busy={false} />);
    expect((screen.getByRole('textbox') as HTMLTextAreaElement).value).toBe('');
    other.unmount();
    render(<Composer agentId="a1" running busy={false} />);
    expect((screen.getByRole('textbox') as HTMLTextAreaElement).value).toBe('half a prompt');
  });
});
