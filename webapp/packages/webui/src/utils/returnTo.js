// Where to go after signing in. The page someone asked for travels as
// /login?returnTo=<path>, then as return_to through the sign-in itself.

// A path on this site, else '/'. "//host" and "/\host" are other hosts to a
// browser, and /login would only bring them back here.
export function safePath(value) {
  if (typeof value !== 'string' || !value.startsWith('/') || value.startsWith('//') || value.includes('\\')) return '/';
  return /^\/login(?=$|[/?#])/.test(value) ? '/' : value;
}

/** The sign-in page, remembering a location: {pathname, search, hash}. */
export function loginPath({ pathname = '/', search = '', hash = '' }) {
  const path = safePath(`${pathname}${search}${hash}`);
  return path === '/' ? '/login' : `/login?returnTo=${encodeURIComponent(path)}`;
}

/** Where someone at this location should land once signed in. */
export function returnPath({ pathname = '/', search = '', hash = '' }) {
  return pathname === '/login' ? safePath(new URLSearchParams(search).get('returnTo')) : safePath(`${pathname}${search}${hash}`);
}
