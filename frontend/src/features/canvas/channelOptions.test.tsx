import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Channel } from '../../api/types';
import { ChannelOptionsPanel, describeOptions } from './channelOptions';
import { curve } from './edges';

const channel = (options: Partial<Channel['options']> = {}): Channel =>
  ({
    id: 'c1',
    name: 'A',
    kind: 'static',
    open: !options.paused,
    opened_by: null,
    project: 'p1',
    peer_project: null,
    options: { direction: 'both', files: true, max_file_mb: 20, paused: false, ...options },
  }) as Channel;

describe('channel options', () => {
  let patches: unknown[] = [];
  beforeEach(() => {
    patches = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (req: Request) => {
        patches.push(await req.json());
        return new Response(JSON.stringify(channel()), { status: 200, headers: { 'content-type': 'application/json' } });
      }),
    );
  });
  afterEach(() => vi.unstubAllGlobals());

  it('describes the options in words', () => {
    expect(describeOptions(channel().options)).toBe('two-way, files up to 20 MB');
    expect(describeOptions(channel({ direction: 'one_way', files: false, paused: true }).options)).toBe(
      'one-way, no files, paused',
    );
  });

  it('changes direction, files, limit and paused, and flips', async () => {
    const onError = vi.fn();
    const { rerender } = render(<ChannelOptionsPanel channel={channel()} from="alice" to="bob" onError={onError} />);
    expect((screen.getByRole('button', { name: 'Flip direction' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('radio', { name: 'One-way' }));
    await waitFor(() => expect(patches).toEqual([{ options: { direction: 'one_way' } }]));
    rerender(<ChannelOptionsPanel channel={channel({ direction: 'one_way' })} from="alice" to="bob" onError={onError} />);
    expect(screen.getByTestId('channel-direction').textContent).toBe('alice → bob');
    fireEvent.click(screen.getByRole('button', { name: 'Flip direction' }));
    fireEvent.click(screen.getByLabelText('Paused'));
    fireEvent.change(screen.getByLabelText('File size limit per message (MB)'), { target: { value: '5' } });
    fireEvent.blur(screen.getByLabelText('File size limit per message (MB)'));
    fireEvent.click(screen.getByLabelText('Files allowed'));
    await waitFor(() => expect(patches).toHaveLength(5));
    expect(patches.slice(1)).toEqual([
      { flip: true },
      { options: { paused: true } },
      { options: { max_file_mb: 5 } },
      { options: { files: false } },
    ]);
    fireEvent.change(screen.getByLabelText('File size limit per message (MB)'), { target: { value: '0' } });
    fireEvent.blur(screen.getByLabelText('File size limit per message (MB)'));
    expect(onError).toHaveBeenLastCalledWith('The size limit is 1 to 1000 MB.');
  });

  it('gives the arrival angle for the arrowhead', () => {
    expect(curve({ x: 0, y: 0 }, { x: 100, y: 0 }, 0).angle).toBeCloseTo(0);
    expect(curve({ x: 0, y: 100 }, { x: 0, y: 0 }, 0).angle).toBeCloseTo(-90);
  });
});
