// Holds the space the top bar shows (contexts/SpaceContextValue.js): read
// once per sign-in, above the routes, so moving between pages keeps it.
import React, { useCallback, useContext, useEffect, useMemo, useState } from 'react';
import PropTypes from 'prop-types';
import { AuthContext } from './AuthContextValue';
import { SpaceContext, ME, SHARED, isProject } from './SpaceContextValue';
import workloadService from '../services/workloadService';
import memoryService from '../services/memoryService';

const KEY = 'governor.space';

function remembered() {
  try {
    return window.localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

export function SpaceProvider({ children }) {
  const auth = useContext(AuthContext);
  const user = auth?.user;
  const uid = user?.uid;
  const viewingAs = !!user?.viewingAsUser;
  const [projects, setProjects] = useState(null);
  const [domains, setDomains] = useState(null);
  const [memoryOn, setMemoryOn] = useState(false);
  const [chosen, setChosen] = useState(remembered);

  useEffect(() => {
    if (!uid) return undefined;
    let live = true;
    workloadService.projects().then(
      (o) => { if (live) setProjects(o?.projects || []); },
      () => { if (live) setProjects([]); },
    );
    memoryService.domains().then(
      (o) => { if (live) { setDomains(o?.domains || []); setMemoryOn(true); } },
      () => { if (live) { setDomains([]); setMemoryOn(false); } },
    );
    return () => { live = false; };
  }, [uid, viewingAs]);

  const follow = useCallback((space) => {
    setChosen((was) => (was === space ? was : space));
    try {
      window.localStorage.setItem(KEY, space);
    } catch { /* storage unavailable */ }
  }, []);

  const siteAdmin = !!user?.isSiteAdmin;
  const value = useMemo(() => {
    const list = projects || [];
    // Nothing chosen yet: the first project you're on, else your own.
    let space = chosen || list[0]?.project || ME;
    // A remembered project you've since left (site admins open any).
    if (isProject(space) && projects && !siteAdmin && !list.some((p) => p.project === space)) {
      space = list[0]?.project || ME;
    }
    if (space === SHARED && domains && !domains.some((d) => d.kind !== 'project')) space = ME;
    return {
      space,
      projects: list,
      domains: domains || [],
      memoryOn,
      siteAdmin,
      loaded: projects !== null && domains !== null,
      follow,
    };
  }, [chosen, projects, domains, memoryOn, siteAdmin, follow]);

  return <SpaceContext.Provider value={value}>{children}</SpaceContext.Provider>;
}

SpaceProvider.propTypes = {
  children: PropTypes.node.isRequired,
};

export default SpaceProvider;
