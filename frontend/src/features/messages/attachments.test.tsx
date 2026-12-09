import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { Attachments, formatSize } from './Attachments';

describe('attachments', () => {
  it('links each file and marks expired ones', () => {
    render(
      <Attachments
        messageId="m1"
        files={[
          { name: 'report.md', size: 1234 },
          { name: 'old.bin', size: 5_000_000, expired: true },
        ]}
      />,
    );
    const link = screen.getByRole('link', { name: 'report.md' });
    expect(link.getAttribute('href')).toBe('/api/messages/m1/files/0');
    expect(link.getAttribute('target')).toBe('_blank');
    expect(screen.getByText('old.bin (expired)')).toBeTruthy();
    expect(screen.queryByRole('link', { name: /old.bin/ })).toBeNull();
    expect(screen.getByText('1.2 kB')).toBeTruthy();
  });

  it('renders nothing without files', () => {
    const { container } = render(<Attachments messageId="m1" files={[]} />);
    expect(container.innerHTML).toBe('');
    expect(formatSize(999)).toBe('999 B');
  });
});
