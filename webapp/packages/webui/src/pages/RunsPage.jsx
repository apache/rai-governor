// webapp/packages/webui/src/pages/RunsPage.jsx
//
// All runs index — cross-agent table view of every run currently
// known to the in-memory RunRegistry. Linked from the
// home page Running Jobs module's "View all" button.
//
// Polls GET /runs like the home page module does (usePollRuns), but
// renders a fuller table with status filter chips, started/completed
// timestamps, and a runtime column. Layout, header bar, refresh
// button, empty-state, and table styling follow the conventions
// established in DataStoresPage / SavedAgentsPage / DemoAppsPage.

import React, { useContext, useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  Box, Typography, Paper, Table, TableBody, TableCell, TableContainer,
  TableHead, TableRow, Chip, CircularProgress, Stack, Tooltip,
  Button, Alert,
} from '@mui/material';
import RefreshIcon from '@mui/icons-material/Refresh';
import PendingActionsIcon from '@mui/icons-material/PendingActions';
import { AuthContext } from '../contexts/AuthContextValue';
import { ME, useFollowSpace } from '../contexts/SpaceContextValue';
import { listRuns } from '../services/runService';
import { parseServerDate, formatTimeAgo } from '../utils/serverTime';
import { queuedText } from '../components/workloads/runFormat';
import usePollRuns from '../hooks/usePollRuns';
import { TouchstoneChip } from '../components/Touchstone';


const STATUS_CHIP = {
  queued:  { label: 'queued',  color: 'warning' },
  running: { label: 'running', color: 'info' },
  success: { label: 'success', color: 'success' },
  error:   { label: 'error',   color: 'error' },
  stopped: { label: 'stopped', color: 'default' },
};

const FILTERS = [
  { id: 'all',     label: 'All' },
  { id: 'queued',  label: 'Queued' },
  { id: 'running', label: 'Running' },
  { id: 'success', label: 'Success' },
  { id: 'error',   label: 'Error' },
  { id: 'stopped', label: 'Stopped' },
];

// Delegates to serverTime.formatTimeAgo, which treats an offset-less
// timestamp as UTC. The API emits NAIVE UTC, so a raw `new Date(iso)` read
// it as local time and every age was wrong by the viewer's UTC offset.
const relativeTime = formatTimeAgo;

function durationOf(run) {
  if (!run.startedAt || run.status === 'queued') return '';
  const completed = parseServerDate(run.completedAt);
  const started = parseServerDate(run.startedAt);
  if (!started) return '';
  const end = completed ? completed.getTime() : Date.now();
  const ms = end - started.getTime();
  if (ms < 1000) return `${ms}ms`;
  const s = Math.floor(ms / 1000);
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  const rs = s % 60;
  return `${m}m ${rs}s`;
}

const RunsPage = () => {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  // A project's runs (all of them for its PMC, your own for a committer),
  // or with no project, the runs you started.
  const project = params.get('project') || null;
  useFollowSpace(project || ME);
  const auth = useContext(AuthContext);
  const uid = auth?.user?.uid;
  const [runs, setRuns] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [filter, setFilter] = useState('all');
  const [refreshNonce, setRefreshNonce] = useState(0);

  usePollRuns(async (isStale) => {
    try {
      const data = await listRuns(null, { project });
      const all = (data && data.runs) || [];
      // GET /runs also lists your projects' runs; "me" is what you started.
      const list = project || !uid ? all : all.filter((r) => !r.userId || r.userId === uid);
      if (isStale()) return null;
      setRuns(list);
      setError(null);
      return list;
    } catch (e) {
      if (isStale()) return null;
      console.warn('RunsPage: unable to fetch /runs:', e.message || e);
      setError(e.message || String(e));
      setRuns([]);
      return null;
    } finally {
      if (!isStale()) setLoading(false);
    }
  }, [refreshNonce, project, uid]);

  const filtered = useMemo(() => {
    if (filter === 'all') return runs;
    return runs.filter((r) => r.status === filter);
  }, [runs, filter]);

  // Counts per status for the filter chips.
  const counts = useMemo(() => {
    const c = { all: runs.length };
    for (const f of FILTERS) {
      if (f.id === 'all') continue;
      c[f.id] = runs.filter((r) => r.status === f.id).length;
    }
    return c;
  }, [runs]);

  const load = () => setRefreshNonce(n => n + 1);

  return (
    <Box sx={{ p: 3, maxWidth: 1400, margin: '0 auto' }}>
      <Box sx={{ display: 'flex', alignItems: 'center', mb: 3 }}>
        <Typography variant="h5" component="h1" sx={{ fontWeight: 600, flexGrow: 1 }}>
          Runs · {project || 'mine'}
        </Typography>
        <Button size="small" startIcon={<RefreshIcon />} onClick={load} disabled={loading}>
          Refresh
        </Button>
      </Box>

      {/* Status filter chips — page-specific, no existing convention to match. */}
      <Stack direction="row" spacing={1} sx={{ mb: 3, flexWrap: 'wrap', gap: 1 }}>
        {FILTERS.map((f) => (
          <Chip
            key={f.id}
            label={`${f.label} (${counts[f.id] ?? 0})`}
            size="small"
            color={filter === f.id ? 'primary' : 'default'}
            variant={filter === f.id ? 'filled' : 'outlined'}
            onClick={() => setFilter(f.id)}
            clickable
          />
        ))}
      </Stack>

      {error && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError(null)}>
          {error}
        </Alert>
      )}

      <Paper sx={{ overflow: 'hidden' }}>
        <TableContainer>
          {loading && runs.length === 0 ? (
            <Box sx={{ display: 'flex', justifyContent: 'center', p: 4 }}>
              <CircularProgress size={28} />
            </Box>
          ) : filtered.length === 0 ? (
            <Box sx={{ p: 4, textAlign: 'center' }}>
              <PendingActionsIcon sx={{ fontSize: 40, color: 'text.secondary', mb: 1 }} />
              <Typography color="text.secondary" variant="body2">
                {filter === 'all'
                  ? (project ? `No runs of ${project}'s that you can see yet.` : 'No runs of yours yet.')
                  : `No ${filter} runs. Try a different filter.`}
              </Typography>
            </Box>
          ) : (
            <Table>
              <TableHead>
                <TableRow sx={{ bgcolor: '#fafafa' }}>
                  <TableCell>Status</TableCell>
                  <TableCell>Agent</TableCell>
                  {project && <TableCell>By</TableCell>}
                  <TableCell>Started</TableCell>
                  <TableCell>Duration</TableCell>
                  <TableCell>Run ID</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {filtered.map((run) => {
                  const cfg = STATUS_CHIP[run.status] || { label: run.status, color: 'default' };
                  // A workload's run opens its run page; a run from the agent
                  // pages, the agent's runs screen with its trace. Runs with
                  // neither get a row with no click behavior.
                  const linkTo = run.workloadId || run.project ? `/run/${encodeURIComponent(run.runId)}`
                    : run.agentId ? `/agent/${run.agentId}/runs/${run.runId}` : null;
                  return (
                    <TableRow
                      key={run.runId}
                      hover
                      sx={linkTo ? { cursor: 'pointer' } : undefined}
                      onClick={linkTo ? () => navigate(linkTo) : undefined}
                    >
                      <TableCell>
                        <Chip size="small" label={run.status === 'queued' ? queuedText(run) : cfg.label} color={cfg.color} />
                      </TableCell>
                      <TableCell>
                        <Typography variant="body2" sx={{ fontWeight: 500 }}>
                          {run.agentName}
                        </Typography>
                        <TouchstoneChip touchstone={run.touchstone} />
                      </TableCell>
                      {project && (
                        <TableCell>
                          <Typography variant="body2" color="text.secondary">
                            {run.scheduleId ? 'Schedule' : run.userId}
                          </Typography>
                        </TableCell>
                      )}
                      <TableCell>
                        <Tooltip title={run.startedAt || ''} arrow>
                          <Typography variant="body2" color="text.secondary">
                            {relativeTime(run.startedAt)}
                          </Typography>
                        </Tooltip>
                      </TableCell>
                      <TableCell>
                        <Typography variant="body2" color="text.secondary">
                          {durationOf(run)}
                        </Typography>
                      </TableCell>
                      <TableCell>
                        <Typography
                          variant="body2"
                          sx={{ fontFamily: 'monospace', fontSize: '0.75rem', color: 'text.secondary' }}
                        >
                          {run.runId}
                        </Typography>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
        </TableContainer>
      </Paper>
    </Box>
  );
};

export default RunsPage;