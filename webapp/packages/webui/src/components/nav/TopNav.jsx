// The top bar's middle: the space switcher, the space's places (Workloads,
// Findings, Knowledge), and the Build (authors) and Admin (site admins)
// menus. A place the current space has nothing in for this person isn't
// shown.
import React, { useContext, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, Divider, ListSubheader,
  Menu, MenuItem, TextField,
} from '@mui/material';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import { AuthContext } from '../../contexts/AuthContextValue';
import { isAdminPanelEnabled } from '../../config/adminPanel';
import {
  ME, SHARED, PLACE_ORDER, barPlaces, isProject, placeOf, placesFor, sharedDomains, spaceLabel, useSpace,
} from '../../contexts/SpaceContextValue';

const LABELS = { workloads: 'Workloads', findings: 'Findings', knowledge: 'Knowledge', runs: 'Runs', data: 'Data' };

const BUILD = [
  { label: 'Dashboard', to: '/' },
  { label: 'Agents', to: '/agents' },
  { label: 'New agent', to: '/create-agent', state: { fresh: true } },
  { label: 'Deployed APIs', to: '/deployed-apis' },
  { label: 'My runs', to: '/jobs' },
  { label: 'My data', to: '/data-stores' },
];
// The admin panel's page exists only in a build that switches it on.
const adminItems = () => [
  { label: 'Workload catalog', to: '/workload-catalog' },
  ...(isAdminPanelEnabled() ? [{ label: 'Admin panel', to: '/admin' }] : []),
];

const barButton = (active) => ({
  color: '#fff',
  textTransform: 'none',
  minWidth: 0,
  px: 1.25,
  bgcolor: active ? '#27272a' : 'transparent',
  '&:hover': { bgcolor: '#27272a' },
});

function NavMenu({ label, items }) {
  const navigate = useNavigate();
  const [anchor, setAnchor] = useState(null);
  return (
    <>
      <Button onClick={(e) => setAnchor(e.currentTarget)} endIcon={<ExpandMoreIcon sx={{ fontSize: 18 }} />}
        aria-haspopup="menu" sx={barButton(false)}>
        {label}
      </Button>
      <Menu anchorEl={anchor} open={!!anchor} onClose={() => setAnchor(null)}>
        {items.map((it) => (
          <MenuItem key={it.to} onClick={() => { setAnchor(null); navigate(it.to, it.state ? { state: it.state } : undefined); }}>
            {it.label}
          </MenuItem>
        ))}
      </Menu>
    </>
  );
}

function SpaceSwitcher() {
  const navigate = useNavigate();
  const location = useLocation();
  const ctx = useSpace();
  const { space, projects, domains, siteAdmin, follow } = ctx;
  const [anchor, setAnchor] = useState(null);
  const [other, setOther] = useState(null);

  const go = (next) => {
    setAnchor(null);
    follow(next);
    // Stay on the same place in the new space where it has one.
    const here = placeOf(location.pathname, location.search);
    const there = placesFor({ ...ctx, space: next });
    const to = (here && there[here]) || PLACE_ORDER.map((p) => there[p]).find(Boolean);
    if (to) navigate(to);
  };

  const hasShared = sharedDomains(domains).length > 0;
  return (
    <>
      <Button
        onClick={(e) => setAnchor(e.currentTarget)}
        endIcon={<ExpandMoreIcon sx={{ fontSize: 18 }} />}
        aria-label={`Space: ${spaceLabel(space)}`}
        aria-haspopup="menu"
        sx={{
          ...barButton(false), ml: 2, border: '1px solid #3f3f46', maxWidth: 220,
          '& .MuiButton-endIcon': { ml: 0.5 },
        }}
      >
        <Box component="span" sx={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
          {spaceLabel(space)}
        </Box>
      </Button>
      <Menu anchorEl={anchor} open={!!anchor} onClose={() => setAnchor(null)}>
        <MenuItem selected={space === ME} onClick={() => go(ME)}>Me</MenuItem>
        {projects.length > 0 && <ListSubheader>Projects</ListSubheader>}
        {projects.map((p) => (
          <MenuItem key={p.project} selected={space === p.project} onClick={() => go(p.project)}>
            {p.project}
            <Box component="span" sx={{ ml: 1, color: 'text.secondary', fontSize: '0.8rem' }}>
              {p.role === 'admin' ? 'PMC' : 'committer'}
            </Box>
          </MenuItem>
        ))}
        {siteAdmin && isProject(space) && !projects.some((p) => p.project === space) && (
          <MenuItem selected onClick={() => setAnchor(null)}>{space}</MenuItem>
        )}
        {siteAdmin && <MenuItem onClick={() => { setAnchor(null); setOther(''); }}>Another project…</MenuItem>}
        {hasShared && <Divider />}
        {hasShared && <MenuItem selected={space === SHARED} onClick={() => go(SHARED)}>Shared</MenuItem>}
      </Menu>
      <Dialog open={other !== null} onClose={() => setOther(null)}>
        <Box component="form" onSubmit={(e) => {
          e.preventDefault();
          const name = (other || '').trim().toLowerCase();
          if (name) { setOther(null); go(name); }
        }}>
          <DialogTitle>Open a project</DialogTitle>
          <DialogContent>
            <TextField autoFocus fullWidth label="Project" value={other || ''} onChange={(e) => setOther(e.target.value)}
              helperText="Site admins can open any project's space." sx={{ mt: 1 }} />
          </DialogContent>
          <DialogActions>
            <Button onClick={() => setOther(null)}>Cancel</Button>
            <Button type="submit" variant="contained" disabled={!(other || '').trim()}>Open</Button>
          </DialogActions>
        </Box>
      </Dialog>
    </>
  );
}

export default function TopNav() {
  const navigate = useNavigate();
  const location = useLocation();
  const auth = useContext(AuthContext);
  const ctx = useSpace();
  const places = placesFor(ctx);
  const here = placeOf(location.pathname, location.search);
  const user = auth?.user;
  // Findings and proposed actions waiting for a decision in this project.
  const mine = isProject(ctx.space) ? (ctx.domains || []).find((d) => d.domain === ctx.space) : null;
  const waiting = (mine?.triage || 0) + (mine?.proposals || 0);
  return (
    <Box component="nav" aria-label="Main" sx={{ display: 'flex', alignItems: 'center', gap: 0.5, minWidth: 0 }}>
      <SpaceSwitcher />
      <Box sx={{ display: 'flex', gap: 0.5, ml: 1.5 }}>
        {barPlaces(ctx.space).filter((p) => places[p]).map((p) => (
          <Button key={p} onClick={() => navigate(places[p])} aria-current={here === p ? 'page' : undefined}
            sx={barButton(here === p)}>
            {LABELS[p]}
            {p === 'findings' && waiting > 0 && (
              <Box component="span" aria-label={`${waiting} to decide`}
                sx={{ ml: 0.75, px: 0.75, borderRadius: 5, bgcolor: '#3f3f46', fontSize: '0.72rem', lineHeight: 1.6 }}>
                {waiting}
              </Box>
            )}
          </Button>
        ))}
      </Box>
      <Box sx={{ display: 'flex', gap: 0.5, ml: 1.5 }}>
        {user?.canAuthor !== false && <NavMenu label="Build" items={BUILD} />}
        {user?.isSiteAdmin && <NavMenu label="Admin" items={adminItems()} />}
      </Box>
    </Box>
  );
}
