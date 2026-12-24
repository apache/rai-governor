// Whose work is on screen: yours ("me"), a project's, or the shared space.
//
// The top bar's space switcher sets it, and the places in the bar
// (Workloads, Findings, Knowledge) open that space's view. A page
// whose URL names a space (a project's workloads, a memory domain, a run)
// follows it, so the switcher always says what the page shows.
import { createContext, useContext, useEffect } from 'react';

export const ME = 'me';
export const SHARED = 'shared';

export const SpaceContext = createContext(null);

const NONE = {
  space: ME,
  projects: [],
  domains: [],
  memoryOn: false,
  siteAdmin: false,
  follow: () => {},
};

/** The space and what it holds. Outside the provider (a page under test on
 * its own): "me", with nothing to switch to. */
export function useSpace() {
  return useContext(SpaceContext) || NONE;
}

/** A page whose URL names its space: the switcher follows it. */
export function useFollowSpace(space) {
  const { follow } = useSpace();
  useEffect(() => {
    if (space) follow(space);
  }, [space, follow]);
}

export function spaceLabel(space) {
  if (space === ME) return 'Me';
  if (space === SHARED) return 'Shared';
  return space;
}

export const isProject = (space) => !!space && space !== ME && space !== SHARED;

/** The space a memory domain belongs to. */
export function spaceOfDomain(domain, domains) {
  const d = (domains || []).find((x) => x.domain === domain);
  if (d) return d.kind === 'project' ? d.domain : SHARED;
  return null;
}

/** The shared memory domains this person reads (dom-scan, open domains). */
export const sharedDomains = (domains) => (domains || []).filter((d) => d.kind !== 'project');

/** Where each place in the bar goes for a space, or null where the space has
 * nothing there for this person: a project's findings, knowledge and data
 * are its PMC's (and site admins'); there is no personal memory yet; the
 * shared space has knowledge and findings but no workloads or data. */
export function placesFor({ space, projects, domains, memoryOn, siteAdmin }) {
  const enc = encodeURIComponent;
  const role = (projects || []).find((p) => p.project === space)?.role;
  const pmc = siteAdmin || role === 'admin';
  const hasDomain = (name) => (domains || []).some((d) => d.domain === name);
  const shared = sharedDomains(domains);
  if (isProject(space)) {
    const memory = memoryOn && hasDomain(space);
    return {
      workloads: `/projects/${enc(space)}/workloads`,
      findings: memory ? `/memories/${enc(space)}?tab=triage` : null,
      knowledge: memory ? `/memories/${enc(space)}` : null,
      runs: `/jobs?project=${enc(space)}`,
      data: pmc ? `/data-stores?project=${enc(space)}` : null,
    };
  }
  if (space === SHARED) {
    const first = shared[0]?.domain;
    return {
      workloads: null,
      findings: memoryOn && first ? `/memories/${enc(first)}?tab=triage` : null,
      knowledge: memoryOn && first ? `/memories/${enc(first)}` : null,
      runs: null,
      data: null,
    };
  }
  return { workloads: null, findings: null, knowledge: null, runs: '/jobs', data: '/data-stores' };
}

/** Which place a URL is, so switching space can stay on it. */
export function placeOf(pathname, search) {
  if (pathname.startsWith('/projects')) return 'workloads';
  if (pathname.startsWith('/memories/entries')) return 'knowledge';
  if (pathname.startsWith('/memories')) return new URLSearchParams(search).get('tab') === 'triage' ? 'findings' : 'knowledge';
  if (pathname.startsWith('/jobs')) return 'runs';
  if (pathname.startsWith('/data-stores')) return 'data';
  return null;
}

export const PLACE_ORDER = ['workloads', 'findings', 'knowledge', 'runs', 'data'];

/** The places the top bar shows for a space. A project's runs and data are
 * reached from its Workloads page; your own space has nothing else, so the
 * bar shows them there. */
export const barPlaces = (space) => (space === ME ? ['runs', 'data'] : ['workloads', 'findings', 'knowledge']);
