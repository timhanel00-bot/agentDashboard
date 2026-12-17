import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { formatBytes } from './api';
import { collectEntries, summarize, type EntryLike } from './drop';
import { HostEmbedFlow } from './EmbedFlow';
import { EmbedView } from './EmbedView';

function fileEntry(name: string, content = 'x'): EntryLike {
  return {
    name,
    isFile: true,
    isDirectory: false,
    file: (ok) => ok(new File([content], name)),
  };
}

function dirEntry(name: string, children: EntryLike[]): EntryLike {
  return {
    name,
    isFile: false,
    isDirectory: true,
    createReader: () => {
      let done = false;
      return {
        readEntries: (ok) => {
          ok(done ? [] : children);
          done = true;
        },
      };
    },
  };
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
}

describe('drop collection', () => {
  it('walks folders into relative paths', async () => {
    const files = await collectEntries([
      dirEntry('proj', [fileEntry('a.txt'), dirEntry('sub', [fileEntry('b.txt', 'bbb')])]),
      fileEntry('single.md'),
    ]);
    expect(files.map((f) => f.path)).toEqual(['proj/a.txt', 'proj/sub/b.txt', 'single.md']);
    expect(summarize(files)).toEqual([
      { name: 'proj', files: 2, bytes: 4, folder: true },
      { name: 'single.md', files: 1, bytes: 1, folder: false },
    ]);
  });

  it('stops at the file limit', async () => {
    await expect(collectEntries([dirEntry('d', [fileEntry('a'), fileEntry('b'), fileEntry('c')])], 1)).rejects.toThrow(
      /more than 1 files/,
    );
  });

  it('formats sizes', () => {
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(1536)).toBe('1.5 KiB');
    expect(formatBytes(3 * 1024 * 1024 * 1024)).toBe('3.0 GiB');
  });
});

describe('HostEmbedFlow', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('enables Embed only after every consequence of a link is ticked', async () => {
    const requests: { url: string; body: unknown }[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (req: Request) => {
        const body: unknown = req.method === 'POST' ? await req.json() : null;
        requests.push({ url: req.url, body });
        if (req.url.endsWith('/api/embeds/preview')) {
          const link = (body as { mode: string }).mode === 'link';
          return json({
            target_kind: 'agent',
            agents: ['a1'],
            source: '/home/u/proj',
            name: 'proj',
            is_dir: true,
            is_repo: false,
            consequences: link
              ? [
                  { id: 'terok-project-mount:p', text: 'Every task of project p sees it.', confirm: true },
                  { id: 'terok-foreign-project:p', text: 'Not created by this dashboard.', confirm: true },
                ]
              : [],
          });
        }
        return json({ id: 'e1' }, 201);
      }),
    );
    const onDone = vi.fn();
    render(
      <HostEmbedFlow
        target={{ id: 'a1', kind: 'agent', name: 'worker' }}
        source={{ kind: 'path', path: '/home/u/proj', isDir: true }}
        onDone={onDone}
        onCancel={() => {}}
      />,
    );
    const button = await screen.findByRole('button', { name: 'Copy in' });
    await waitFor(() => expect((button as HTMLInputElement).disabled).toBe(false));

    fireEvent.change(screen.getByLabelText('How'), { target: { value: 'link' } });
    await screen.findByText('Every task of project p sees it.');
    expect((screen.getByRole('button', { name: 'Link read-only' }) as HTMLInputElement).disabled).toBe(true);
    const boxes = screen.getAllByLabelText('I understand');
    expect(boxes).toHaveLength(2);
    fireEvent.click(boxes[0]);
    expect((screen.getByRole('button', { name: 'Link read-only' }) as HTMLInputElement).disabled).toBe(true);
    fireEvent.click(boxes[1]);
    expect((screen.getByRole('button', { name: 'Link read-only' }) as HTMLInputElement).disabled).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: 'Link read-only' }));
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    const create = requests.find((r) => r.url.endsWith('/api/agents/a1/embeds'));
    expect(create?.body).toMatchObject({
      mode: 'link',
      confirm: ['terok-project-mount:p', 'terok-foreign-project:p'],
    });
  });

  it('sends where a copy lands, what runs after it and whether it belongs to the setup', async () => {
    const requests: { url: string; body: unknown }[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (req: Request) => {
        const body: unknown = req.method === 'POST' ? await req.json() : null;
        requests.push({ url: req.url, body });
        if (req.url.endsWith('/api/embeds/preview'))
          return json({ target_kind: 'agent', agents: ['a1'], source: '/home/u/env', name: 'env', is_dir: true, is_repo: false, consequences: [] });
        return json({ id: 'e1' }, 201);
      }),
    );
    const onDone = vi.fn();
    render(
      <HostEmbedFlow target={{ id: 'a1', kind: 'agent', name: 'worker' }} source={{ kind: 'path', path: '/home/u/env', isDir: true }}
        onDone={onDone} onCancel={() => {}} />,
    );
    const button = await screen.findByRole('button', { name: 'Copy in' });
    await waitFor(() => expect((button as HTMLInputElement).disabled).toBe(false));
    fireEvent.change(screen.getByLabelText('Put it at'), { target: { value: ' ~/.local ' } });
    fireEvent.change(screen.getByLabelText('Then run'), { target: { value: './install.sh' } });
    fireEvent.click(screen.getByLabelText(/Part of this node's setup/));
    fireEvent.click(button);
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(requests.find((r) => r.url.endsWith('/api/agents/a1/embeds'))?.body).toMatchObject({
      mode: 'copy', destination: '~/.local', run: './install.sh', fresh: true, setup: false,
    });
  });
});

describe('EmbedView', () => {
  it('draws no drawer of its own inside the shell drawer (one close button)', () => {
    render(<EmbedView params={{ node: 'gone' }} close={() => {}} />);
    expect(screen.getByText('The node no longer exists.')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Close' })).toBeNull();
    expect(document.querySelector('.ad-drawer')).toBeNull();
  });
});
