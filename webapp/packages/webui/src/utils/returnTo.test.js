import { describe, expect, it } from 'vitest';
import { loginPath, returnPath, safePath } from './returnTo';

const at = (url) => { const u = new URL(url, 'https://gov.example'); return { pathname: u.pathname, search: u.search, hash: u.hash }; };

describe('returning to the page asked for', () => {
  it('carries the whole address through the sign-in page', () => {
    for (const url of ['/run/abc?tab=details', '/memories/rai?tab=triage&run=a%2Fb', '/x#part']) {
      expect(returnPath(at(loginPath(at(url))))).toBe(url);
    }
    expect(loginPath(at('/'))).toBe('/login');
    expect(returnPath(at('/login'))).toBe('/');
  });

  it('never leaves the site, and never returns to the sign-in page', () => {
    for (const bad of ['//evil.example', '/\\evil.example', 'https://evil.example', 'javascript:alert(1)', '', null, '/login', '/login?returnTo=/login']) {
      expect(safePath(bad)).toBe('/');
    }
    expect(returnPath({ pathname: '/login', search: `?returnTo=${encodeURIComponent('//evil.example')}` })).toBe('/');
    expect(safePath('/logins')).toBe('/logins');
  });
});
