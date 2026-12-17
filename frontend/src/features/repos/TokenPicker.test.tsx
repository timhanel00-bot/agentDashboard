import { describe, expect, it } from 'vitest';
import { chooseToken, forgeHost } from './TokenPicker';

const bot = { id: 't1', label: 'timhanel00-bot', host: 'github.com', default: true, login: null, problem: null };

describe('token picker', () => {
  it('reads the forge host of every URL form a repo takes', () => {
    expect(forgeHost('git@github.com:org/cfg.git')).toBe('github.com');
    expect(forgeHost('ssh://git@GitHub.com/org/cfg')).toBe('github.com');
    expect(forgeHost('https://code.example.org/g/p.git')).toBe('code.example.org');
    expect(forgeHost('/srv/git/local.git')).toBeNull();
    expect(forgeHost('file:///srv/git/local.git')).toBeNull();
  });

  it('gives a repo a stored token by name, a new one with its secret, or the host default', () => {
    expect(chooseToken([bot], { name: '', secret: '' }).body).toEqual({ forge_token: null });
    expect(chooseToken([bot], { name: 'TimHanel00-Bot', secret: 'ignored' })).toEqual({
      body: { forge_token: 't1' }, stored: bot, incomplete: false,
    });
    expect(chooseToken([bot], { name: 'mine', secret: '' }).incomplete).toBe(true);
    expect(chooseToken([bot], { name: ' mine ', secret: ' ghp-x ' }).body).toEqual({
      new_token: { label: 'mine', token: 'ghp-x' },
    });
  });
});

describe('ssh urls', () => {
  it('tells SSH URLs, which log in with a key, from https and local ones', async () => {
    const { isSshUrl } = await import('./SshKeyPicker');
    expect(isSshUrl('ssh://git@github.com/psychocoderHPC-bot/agent-config')).toBe(true);
    expect(isSshUrl('git@github.com:org/cfg.git')).toBe(true);
    expect(isSshUrl('https://github.com/org/cfg.git')).toBe(false);
    expect(isSshUrl('/srv/git/x.git')).toBe(false);
    expect(isSshUrl('file:///srv/git/x.git')).toBe(false);
  });
});
