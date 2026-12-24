// Memory (ISSUE-026), as two places in the top bar. Findings
// (?tab=triage): what a project's scans found, to decide. Knowledge: browse,
// review and ask one domain's entries.
//
// Lives at /memories, not /memory: the API owns /memory and nginx and the
// vite proxy send everything under it to the API.
import React, { useCallback, useEffect, useState } from 'react';
import { Link as RouterLink, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { Alert, Box, Chip, CircularProgress, Link, MenuItem, Paper, Tab, Tabs, TextField, Typography } from '@mui/material';
import CloseIcon from '@mui/icons-material/Close';
import {
  SHARED, isProject, sharedDomains, spaceOfDomain, useFollowSpace, useSpace,
} from '../contexts/SpaceContextValue';
import memoryService from '../services/memoryService';
import BrowseTab from '../components/memory/BrowseTab';
import AskTab from '../components/memory/AskTab';
import ReviewTab from '../components/memory/ReviewTab';
import Proposals from '../components/proposals/Proposals';
import TriageTab from '../components/memory/TriageTab';
import { TouchstoneChip } from '../components/Touchstone';

const TABS = ['browse', 'review', 'ask', 'triage'];
// Browse across every domain the caller can read. Read only: ask, review
// and triage work on one domain.
const ALL_DOMAINS = '*';

// Which run the list is limited to, and a way back to it (B11).
function RunBand({ runId, domain, onClear }) {
  const [info, setInfo] = useState(null);
  useEffect(() => {
    let live = true;
    memoryService.forRun(runId).then((o) => { if (live) setInfo(o); }, () => { if (live) setInfo({ run: { runId, visible: false }, domains: [] }); });
    return () => { live = false; };
  }, [runId]);
  const run = info?.run;
  const here = info?.domains.find((d) => d.domain === domain);
  const status = { running: 'running', success: 'finished', error: 'failed', stopped: 'stopped' }[run?.status] || run?.status;
  return (
    <Paper variant="outlined" sx={{ px: 2, py: 1.25, mb: 2, display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1.5 }}>
      <Chip
        label={`Run ${runId.slice(0, 8)}`} onDelete={onClear} deleteIcon={<CloseIcon aria-label="Clear the run filter" />}
        sx={{ fontWeight: 600, bgcolor: '#f4f4f5', border: '1px solid #d4d4d8' }}
      />
      <Typography variant="body2" sx={{ flex: '1 1 360px', color: '#3f3f46' }}>
        {run?.visible ? `${run.agentName}${run.project ? ` for ${run.project}` : ''} · ${status}` : 'A run you can\'t open'}
        {here && ` · wrote ${here.entries} ${here.entries === 1 ? 'entry' : 'entries'}`}
        {here?.seen > 0 && ` · found ${here.seen} earlier ${here.seen === 1 ? 'one' : 'ones'} again`}
      </Typography>
      <TouchstoneChip touchstone={run?.touchstone} />
      {run?.touchstone && run.touchstone.verdict !== 'ok' && run.touchstone.reasons?.length > 0 && (
        <Typography variant="caption" sx={{ flexBasis: '100%', color: '#92400e' }}>
          Touchstone flagged this run: {run.touchstone.reasons.join('; ')}
        </Typography>
      )}
      {run?.visible && (
        <Link component={RouterLink} to={`/run/${encodeURIComponent(runId)}`} variant="body2" sx={{ color: '#18181b', fontWeight: 500 }}>
          Open the run
        </Link>
      )}
    </Paper>
  );
}

export default function MemoryPage() {
  const navigate = useNavigate();
  const { domain: routeDomain } = useParams();
  const [params, setParams] = useSearchParams();
  const run = params.get('run') || null;
  // Triage: scan findings and proposals, a run's or the whole domain's.
  const asked = TABS.includes(params.get('tab')) ? params.get('tab') : 'browse';
  const select = params.get('select') || null;
  const [info, setInfo] = useState(null);
  const [error, setError] = useState(null);

  const loadDomains = useCallback(() => {
    memoryService.domains().then(setInfo, (e) => setError(e.status === 404 ? 'off' : e.message));
  }, []);

  useEffect(() => { loadDomains(); }, [loadDomains]);

  const { space } = useSpace();
  const domains = info?.domains || [];
  // No domain in the URL: the one of the space the top bar shows.
  const spaceDomain = isProject(space) ? domains.find((d) => d.domain === space)
    : space === SHARED ? sharedDomains(domains)[0] : null;
  const domain = routeDomain || spaceDomain?.domain || domains[0]?.domain;
  const all = domain === ALL_DOMAINS && domains.length > 1;
  // Every domain at once is for browsing only.
  const tab = all ? 'browse' : asked;
  const current = all ? { domain, kind: 'all', canReview: false } : domains.find((d) => d.domain === domain);
  // A project's domain is its space; the rest are the shared space, where a
  // person may read several and picks one here.
  const inSpace = all ? SHARED : spaceOfDomain(domain, domains);
  useFollowSpace(inSpace);
  const shared = sharedDomains(domains);
  const picker = inSpace === SHARED && (shared.length > 1 || domains.length > 1);

  const setTab = (next) => {
    const p = new URLSearchParams(params);
    p.set('tab', next);
    p.delete('entry');
    setParams(p);
  };

  if (error === 'off') {
    return (
      <Box sx={{ p: 4, maxWidth: 720, mx: 'auto' }}>
        <Alert severity="info">Memory is not enabled on this deployment.</Alert>
      </Box>
    );
  }

  return (
    <Box sx={{ p: { xs: 2, md: 4 }, maxWidth: 1200, mx: 'auto' }}>
      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-end', gap: 2, flexWrap: 'wrap', mb: 2 }}>
        <Box>
          <Typography variant="h5" component="h1" sx={{ fontWeight: 600 }}>
            {tab === 'triage' ? 'Findings' : 'Knowledge'}{current && !all && inSpace !== SHARED ? ` · ${domain}` : ''}
          </Typography>
          <Typography variant="body2" color="text.secondary">
            {tab === 'triage' ? 'What scans found and what agents propose, for a person to decide.'
              : 'What agents and people have recorded, with where it came from and how far it has been checked.'}
          </Typography>
        </Box>
        {picker && (
          <TextField
            // A domain the URL names but the list doesn't has no option: show none.
            select size="small" label="Domain" value={current ? domain : ''}
            onChange={(e) => navigate(`/memories/${encodeURIComponent(e.target.value)}?tab=${e.target.value === ALL_DOMAINS ? 'browse' : tab}`)}
            sx={{ minWidth: 260, bgcolor: '#fff' }}
          >
            {domains.length > 1 && (
              <MenuItem value={ALL_DOMAINS}>All my domains · {domains.reduce((n, d) => n + (d.entries || 0), 0)} entries</MenuItem>
            )}
            {shared.map((d) => (
              <MenuItem key={d.domain} value={d.domain}>
                {d.domain}{d.kind === 'project' ? ' (project)' : ''} · {d.entries} entries
              </MenuItem>
            ))}
          </TextField>
        )}
      </Box>

      {error && <Alert severity="error">{error}</Alert>}
      {!info && !error && <Box sx={{ display: 'flex', justifyContent: 'center', p: 4 }}><CircularProgress size={28} /></Box>}
      {info && domains.length === 0 && (
        <Alert severity="info">
          There is no memory you can read yet. Each project has its own, which its PMC can read once a run has written to it.
        </Alert>
      )}
      {info && domains.length > 0 && !current && (
        <Alert severity="warning">No memory domain {domain} that you can read. You can read: {domains.map((d) => d.domain).join(', ')}.</Alert>
      )}

      {current && (
        <>
          {tab !== 'triage' && (
            <Tabs value={tab} onChange={(_, v) => setTab(v)} sx={{ mb: 2, borderBottom: '1px solid #e4e4e7' }}>
              <Tab value="browse" label="Browse" />
              {!all && (
                <Tab
                  value="review"
                  label={(
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                      Review
                      <Chip label={current.review} size="small" sx={{ height: 20, fontSize: '0.7rem' }} />
                    </Box>
                  )}
                />
              )}
              {!all && <Tab value="ask" label="Ask" />}
            </Tabs>
          )}
          {run && (tab === 'browse' || tab === 'triage') && (
            <RunBand runId={run} domain={domain} onClear={() => {
              const p = new URLSearchParams(params);
              p.delete('run');
              p.delete('select');
              setParams(p);
            }} />
          )}
          {tab === 'browse' && (
            <BrowseTab
              key={`${domain}:${run || ''}`} domain={domain} run={run} select={select}
              canReview={current.canReview ?? info.you?.canReview} onReviewed={loadDomains}
            />
          )}
          {tab === 'triage' && !all && current.kind === 'project' && (
            <Proposals key={`p:${domain}:${run || ''}`} project={domain} run={run} onDecided={loadDomains} />
          )}
          {tab === 'triage' && !all && (
            <TriageTab
              key={`${domain}:${run || ''}`} domain={domain} run={run}
              canReview={current.canReview ?? info.you?.canReview} onReviewed={loadDomains}
            />
          )}
          {tab === 'ask' && !all && <AskTab key={domain} domain={domain} />}
          {tab === 'review' && !all && (
            <ReviewTab
              key={domain} domain={domain} kind={current.kind}
              you={{ ...info.you, canReview: current.canReview ?? info.you?.canReview }}
              initialEntry={params.get('entry')} onReviewed={loadDomains}
            />
          )}
        </>
      )}
    </Box>
  );
}
