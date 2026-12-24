// One run (B11): what it reported and what it found, decided in place;
// then, under Details, how it got there.
//
// Lives at /run/<id>: the API owns /runs. Any member of the run's project
// can open it; the agent page (site admins only) is never the link.
import React, { useContext, useEffect, useMemo, useState } from 'react';
import { Link as RouterLink, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Drawer,
  Link,
  Paper,
  Tab,
  Tabs,
  Typography,
} from '@mui/material';
import useRun from '../hooks/useRun';
import { ME, useFollowSpace } from '../contexts/SpaceContextValue';
import workloadService from '../services/workloadService';
import memoryService from '../services/memoryService';
import TouchstoneCard from '../components/Touchstone';
import RunProgressLog from '../components/RunProgressLog';
import RunDataPanel from '../components/RunDataPanel';
import RunDiscussion from '../components/runs/RunDiscussion';
import Markdown from '../components/Markdown';
import Proposals from '../components/proposals/Proposals';
import TriageTab from '../components/memory/TriageTab';
import { kindLabel } from '../components/memory/triageFormat';
import { AuthContext } from '../contexts/AuthContextValue';
import { RunStatus } from '../components/workloads/runBits';
import { LIVE_STATUSES, duration, memoriesPath, reportOf, runTarget, when } from '../components/workloads/runFormat';

const QUEUED_POLL_MS = 5000;

function Field({ label, children, wide }) {
  return (
    <Box sx={{ gridColumn: wide ? 'span 2' : 'auto', minWidth: 0 }}>
      <Typography variant="overline" sx={{ color: '#71717a', fontSize: '0.65rem', lineHeight: 1.6, fontWeight: 600 }}>{label}</Typography>
      <Typography component="div" variant="body2" sx={{ overflowWrap: 'anywhere' }}>{children}</Typography>
    </Box>
  );
}

function eventLine(ev) {
  const msg = ev.message || ev.error || ev.result_preview || '';
  if (ev.type === 'stdout' || ev.type === 'log') return msg;
  if (ev.type === 'trace_truncated') return `… ${msg} …`;
  if (ev.type === 'agent_start') return `▶ ${ev.agent_name}`;
  if (ev.type === 'agent_end') return `■ ${ev.agent_name}${ev.error ? `: ${ev.error}` : ''}`;
  if (ev.type === 'llm_call') return `>>> ${ev.provider || ''}/${ev.model || ''}`;
  return `${ev.type}${msg ? `: ${msg}` : ''}`;
}

// For someone who started the run but can't read the project's findings
// (a committer): the list of what their run found, to read. The project's
// PMC decides.
function OwnFindings({ runId, project }) {
  const [out, setOut] = useState(null);
  useEffect(() => {
    let live = true;
    memoryService.runFindings(runId).then((o) => { if (live) setOut(o); }, () => { if (live) setOut(null); });
    return () => { live = false; };
  }, [runId]);
  if (!out?.findings?.length) return null;
  const more = (out.counts.needs + out.counts.later + out.counts.decided) - out.findings.length;
  return (
    <Box component="section" aria-label="Findings" sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
      <Typography variant="subtitle1" component="h2" sx={{ fontWeight: 600 }}>Findings</Typography>
      <Typography variant="body2" color="text.secondary">
        What this run found. {project}'s PMC decides on each; you see the outcome here.
      </Typography>
      <Paper variant="outlined" component="ul" sx={{ m: 0, p: 0, listStyle: 'none' }}>
        {out.findings.map((f, i) => (
          <Box component="li" key={`${f.finding}-${i}`}
            sx={{ px: 2, py: 1.25, borderTop: i ? '1px solid #f4f4f5' : 'none', display: 'flex', gap: 1.5, alignItems: 'flex-start', flexWrap: 'wrap' }}>
            <Box sx={{ flex: '1 1 420px', minWidth: 0 }}>
              <Typography variant="caption" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>
                {f.severity && <b>{f.severity} </b>}{f.finding}{f.file && <> · <code>{f.file}</code></>}
              </Typography>
              <Typography variant="body2" sx={{ fontWeight: 600 }}>{f.title || f.finding}</Typography>
            </Box>
            <Typography variant="body2" sx={{ color: f.decision ? '#065f46' : '#52525b', whiteSpace: 'nowrap' }}>
              {f.decision ? `Decided: ${kindLabel(f.decision)}` : f.later ? 'Set aside for later' : 'Not decided yet'}
            </Typography>
          </Box>
        ))}
      </Paper>
      {more > 0 && <Typography variant="caption" color="text.secondary">And {more} more.</Typography>}
    </Box>
  );
}

function ProgressLog({ lines, events, status, reconnect }) {
  return (
    <Paper variant="outlined" sx={{ p: 3 }} component="section" aria-label="Progress log">
      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 1, flexWrap: 'wrap', mb: 1 }}>
        <Typography variant="subtitle1" component="h2" sx={{ fontWeight: 600 }}>Progress log</Typography>
        <Box sx={{ display: 'flex', gap: 1, alignItems: 'center' }}>
          <Typography variant="caption" color="text.secondary">
            {status === 'running' ? 'live' : status === 'reconnecting' ? 'reconnecting…' : status}
            {events.length > 600 && ` · the latest 600 of ${events.length} events`}
          </Typography>
          {status === 'disconnected' && <Button size="small" onClick={reconnect}>Reconnect</Button>}
        </Box>
      </Box>
      <Box component="pre" sx={{ m: 0, bgcolor: '#fafafa', border: '1px solid #f4f4f5', borderRadius: 1, p: 1.5, fontSize: 12, lineHeight: 1.65, maxHeight: 520, overflow: 'auto', whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
        {lines.length ? lines.join('\n') : 'Waiting for the first events…'}
      </Box>
    </Paper>
  );
}

// What the run wrote to memory, by domain; nothing for a person who can't
// read the project's memory. Read again when the run's status changes.
function useWrote(runId, status) {
  const [out, setOut] = useState(null);
  useEffect(() => {
    let live = true;
    memoryService.isEnabled().then((on) => {
      if (!on) { if (live) setOut({ domains: [] }); return; }
      memoryService.forRun(runId).then((o) => { if (live) setOut(o); }, () => { if (live) setOut({ domains: [] }); });
    });
    return () => { live = false; };
  }, [runId, status]);
  return out;
}

// The findings the run wrote, to decide here, and a line for whatever else
// it kept.
function RunFindings({ runId, out }) {
  if (!out) return null;
  return out.domains.map((d) => {
    const findings = d.by_type?.fact || 0;
    const kept = (d.live ?? d.entries) - findings;
    return (
      <Box key={d.domain} component="section" aria-label={out.domains.length > 1 ? `Findings in ${d.domain}` : 'Findings'}
        sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
        {(findings > 0 || d.seen > 0) && (
          <>
            <Typography variant="subtitle1" component="h2" sx={{ fontWeight: 600 }}>
              Findings{out.domains.length > 1 ? ` · ${d.domain}` : ''}
            </Typography>
            <TriageTab key={`${d.domain}:${runId}`} domain={d.domain} run={runId} canReview={Boolean(d.canReview)} />
          </>
        )}
        {kept > 0 && (
          <Typography variant="body2" color="text.secondary">
            The run also kept {kept} {kept === 1 ? 'note' : 'notes'} for later runs to use.{' '}
            <Link component={RouterLink} to={memoriesPath(d.domain, runId)} sx={{ color: '#18181b' }}>See {kept === 1 ? 'it' : 'them'} in Knowledge</Link>
          </Typography>
        )}
      </Box>
    );
  });
}

// One page for every run. Report: what it says and what it found, to read
// and decide. Details: its inputs, log, every step, and what it read and
// wrote in the data store. Ask, once it has finished, opens a conversation
// about its result beside the page.
const TABS = ['report', 'details'];
// Links from before the page had two tabs.
const OLD_TABS = { summary: 'report', trace: 'details', data: 'details' };

export default function RunPage() {
  const { runId } = useParams();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const auth = useContext(AuthContext);
  const wanted = OLD_TABS[params.get('tab')] || params.get('tab');
  const tab = TABS.includes(wanted) ? wanted : 'report';
  // The conversation stays mounted once opened, so closing the panel keeps it.
  const [asking, setAsking] = useState(params.get('tab') === 'discuss');
  const [asked, setAsked] = useState(params.get('tab') === 'discuss');
  const [run, setRun] = useState(null);
  const [workload, setWorkload] = useState(null);
  const [error, setError] = useState(null);
  const [stopMsg, setStopMsg] = useState(null);
  const { events, status, final, reconnect } = useRun(runId);
  const wrote = useWrote(runId, run?.status);
  // The run's project is the space it belongs to; a run for no project, yours.
  useFollowSpace(run ? run.project || ME : null);

  // A different run: clear the page and load it.
  useEffect(() => {
    let live = true;
    setRun(null);
    setError(null);
    workloadService.getRun(runId).then((r) => { if (live) setRun(r); }, (e) => { if (live) setError(e.status === 404 ? 'not-found' : e.message); });
    return () => { live = false; };
  }, [runId]);

  // The run finished (or the stream replayed a finished run's end): load it
  // again for its final status, keeping the page as it is meanwhile. Clearing
  // it here made every run page show, go blank, and show again.
  useEffect(() => {
    if (!final) return undefined;
    let live = true;
    workloadService.getRun(runId).then((r) => { if (live) setRun(r); }, () => {});
    return () => { live = false; };
  }, [runId, final]);

  // A queued run starts by itself: re-read it for its place and its start.
  const queued = run?.status === 'queued';
  useEffect(() => {
    if (!queued) return undefined;
    let live = true;
    const id = setInterval(() => {
      workloadService.getRun(runId).then((r) => { if (live) setRun(r); }, () => {});
    }, QUEUED_POLL_MS);
    return () => { live = false; clearInterval(id); };
  }, [runId, queued]);

  useEffect(() => {
    if (!run?.project || !run?.workloadId) return;
    workloadService.list(run.project).then(
      (out) => setWorkload(out.workloads.find((w) => w.id === run.workloadId) || null),
      () => {},
    );
  }, [run?.project, run?.workloadId]);

  const lines = useMemo(() => events.slice(-600).map(eventLine).filter(Boolean), [events]);
  const startedAt = run?.startedAt ?? null;
  const runStatus = run?.status;
  const traced = useMemo(() => {
    const ended = ['success', 'error', 'stopped'];
    let outcome = 'running';
    if (ended.includes(status)) outcome = status;
    else if (ended.includes(runStatus)) outcome = runStatus;
    return [{ started_at: startedAt, duration_ms: null, outcome, events }];
  }, [events, status, startedAt, runStatus]);

  if (error === 'not-found') {
    return <Box sx={{ p: 4, maxWidth: 720, mx: 'auto' }}><Alert severity="info">No such run, or not one you can see.</Alert></Box>;
  }
  if (error) return <Box sx={{ p: 4 }}><Alert severity="error">{error}</Alert></Box>;
  if (!run) return <Box sx={{ display: 'flex', justifyContent: 'center', p: 6 }}><CircularProgress size={28} /></Box>;

  const name = workload?.name || run.agentName;
  const finished = !LIVE_STATUSES.includes(run.status);
  const setTab = (next) => {
    const p = new URLSearchParams(params);
    if (next === 'report') p.delete('tab'); else p.set('tab', next);
    setParams(p, { replace: true });
  };
  const ask = () => { setAsked(true); setAsking(true); };
  const result = final?.result ?? run.result;
  const report = finished ? reportOf(result) : null;
  const touchstone = run.result?.touchstone || final?.result?.touchstone;
  const reviewable = (wrote?.domains || []).filter((d) => d.canReview && (d.by_type?.fact || 0) > 0);
  const opsLog = final?.opsLog || run.opsLog || null;
  const failed = run.status === 'error' || run.status === 'stopped';
  const inputs = Object.entries(run.inputDict || {});

  const stop = async () => {
    setStopMsg(null);
    try {
      await workloadService.stopRun(runId);
      setStopMsg('Stop requested. The run stops at its next checkpoint.');
    } catch (e) {
      setStopMsg(e.message);
    }
  };

  const runAgain = () => navigate(`/projects/${encodeURIComponent(run.project)}/workloads`, {
    state: { prefill: { workloadId: run.workloadId, inputs: run.inputDict } },
  });

  return (
    <Box sx={{ p: { xs: 2, md: 4 }, maxWidth: 1360, mx: 'auto', display: 'flex', flexDirection: 'column', gap: 2.5 }}>
      <Box component="nav" aria-label="Breadcrumb" sx={{ fontSize: 13, color: '#71717a', display: 'flex', gap: 1, flexWrap: 'wrap' }}>
        {run.project ? (
          <>
            <Link component={RouterLink} to={`/projects/${encodeURIComponent(run.project)}/workloads`} sx={{ color: '#52525b' }}>Workloads</Link>
            <span aria-hidden>/</span>
            <Link component={RouterLink} to={`/projects/${encodeURIComponent(run.project)}/workloads`} sx={{ color: '#52525b' }}>{run.project}</Link>
            <span aria-hidden>/</span>
          </>
        ) : null}
        <span>{name}</span><span aria-hidden>/</span>
        <span style={{ fontFamily: 'monospace', color: '#18181b' }}>{runId.slice(0, 8)}</span>
      </Box>

      {failed && (
        <Alert severity={run.status === 'error' ? 'error' : 'warning'}
          action={run.workloadId && run.project ? <Button color="inherit" size="small" onClick={runAgain}>Run again</Button> : null}>
          {run.status === 'error' ? `Failed: ${run.error || 'see the log'}` : 'Stopped before it finished.'}
        </Alert>
      )}

      <Paper variant="outlined" sx={{ p: 3 }}>
        <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 2, flexWrap: 'wrap', mb: 2 }}>
          <Typography variant="h5" component="h1" sx={{ fontWeight: 600 }}>
            {name}{runTarget(run.inputDict) ? ` of ${runTarget(run.inputDict)}` : ''}
          </Typography>
          <Box sx={{ display: 'flex', gap: 1, alignItems: 'center' }}>
            <RunStatus run={run} />
            {LIVE_STATUSES.includes(run.status) && (
              <Button size="small" variant="outlined" color="error" onClick={stop} sx={{ textTransform: 'none' }}>Stop</Button>
            )}
            {!failed && !LIVE_STATUSES.includes(run.status) && run.workloadId && run.project && (
              <Button size="small" variant="outlined" onClick={runAgain} sx={{ textTransform: 'none', color: '#18181b', borderColor: '#d4d4d8' }}>Run again</Button>
            )}
            {finished && (
              <Button size="small" variant="outlined" onClick={ask} sx={{ textTransform: 'none', color: '#18181b', borderColor: '#d4d4d8' }}>Ask about this run</Button>
            )}
            {run.agentId && auth?.user?.canAuthor !== false && (
              <Button size="small" variant="outlined" component={RouterLink}
                to={`/agent/${encodeURIComponent(run.agentId)}/runs/${encodeURIComponent(runId)}`}
                sx={{ textTransform: 'none', color: '#18181b', borderColor: '#d4d4d8' }}>Open in sandbox</Button>
            )}
          </Box>
        </Box>
        {stopMsg && <Alert severity="info" sx={{ mb: 2 }}>{stopMsg}</Alert>}
        <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr 1fr', md: 'repeat(4, minmax(0, 1fr))' }, gap: 1.5, pt: 1.5, borderTop: '1px solid #f4f4f5' }}>
          <Field label="Project">{run.project || '—'}</Field>
          <Field label="Started by">{run.userId}</Field>
          <Field label="Started">{when(run.startedAt)}</Field>
          {run.status !== 'queued' && (
            <Field label={run.status === 'running' ? 'Running for' : 'Took'}>{duration(run.startedAt, run.completedAt)}</Field>
          )}
        </Box>
      </Paper>

      <Tabs value={tab} onChange={(_, v) => setTab(v)} sx={{ borderBottom: '1px solid #e4e4e7' }}>
        <Tab value="report" label="Report" />
        <Tab value="details" label="Details" />
      </Tabs>

      {tab === 'report' && (
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2.5 }}>
          {/* While it runs, and when it failed: the log is what there is to read. */}
          {(!finished || failed) && (
            <ProgressLog lines={lines} events={events} status={status} reconnect={reconnect} />
          )}
          {report && (
            <Paper variant="outlined" sx={{ p: 3 }} component="section" aria-label="Report">
              <Markdown text={report} sx={{ fontSize: '0.95rem' }} />
            </Paper>
          )}
          {finished && !failed && !report && (
            <Typography variant="body2" color="text.secondary">
              This run returned no report to read.{result ? ' What it returned is under Details.' : ''}
            </Typography>
          )}
          {touchstone && touchstone.verdict !== 'ok' && <TouchstoneCard touchstone={touchstone} />}
          {run.project && finished && <Proposals project={run.project} run={runId} />}
          <RunFindings runId={runId} out={wrote} />
          {run.project && wrote && !wrote.domains.some((d) => d.domain === run.project) && (
            <OwnFindings runId={runId} project={run.project} />
          )}
        </Box>
      )}

      {tab === 'details' && (
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2.5 }}>
          <Typography variant="caption" sx={{ fontFamily: 'monospace', color: '#71717a' }}>run {runId}</Typography>
          {inputs.length > 0 && (
            <Paper variant="outlined" sx={{ p: 3 }} component="section" aria-label="Inputs">
              <Typography variant="subtitle1" component="h2" sx={{ fontWeight: 600, mb: 1 }}>Inputs</Typography>
              <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr 1fr', md: 'repeat(4, minmax(0, 1fr))' }, gap: 1.5 }}>
                {inputs.map(([k, v]) => (
                  <Field key={k} label={k}>
                    <span style={{ fontFamily: typeof v === 'string' && !v.startsWith('(') ? 'monospace' : 'inherit', color: typeof v === 'string' && v.startsWith('(') ? '#71717a' : 'inherit' }}>
                      {typeof v === 'string' ? v : JSON.stringify(v)}
                    </span>
                  </Field>
                ))}
              </Box>
            </Paper>
          )}
          <ProgressLog lines={lines} events={events} status={status} reconnect={reconnect} />
          {result && (
            <Paper variant="outlined" sx={{ p: 3 }} component="section" aria-label="Result">
              <Typography variant="subtitle1" component="h2" sx={{ fontWeight: 600, mb: 1 }}>What the run returned</Typography>
              <Box component="pre" sx={{ m: 0, fontSize: 12, maxHeight: 360, overflow: 'auto', whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
                {typeof result === 'string' ? result : JSON.stringify(result, null, 2)}
              </Box>
            </Paper>
          )}
          <TouchstoneCard touchstone={touchstone} />
          <Box component="section" aria-label="Trace">
            <Typography variant="subtitle1" component="h2" sx={{ fontWeight: 600 }}>Every step</Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
              Each agent the run called, its model calls and tool calls, and what it printed.
            </Typography>
            <RunProgressLog runs={traced} />
          </Box>
          <Box component="section" aria-label="Data operations">
            <Typography variant="subtitle1" component="h2" sx={{ fontWeight: 600, mb: 1 }}>
              Data store{opsLog?.length ? ` (${opsLog.length})` : ''}
            </Typography>
            {opsLog?.length ? <RunDataPanel opsLog={opsLog} /> : (
              <Typography variant="body2" color="text.secondary">This run didn't read or write the data store.</Typography>
            )}
          </Box>
          {reviewable.map((d) => (
            <Typography key={d.domain} variant="body2" color="text.secondary">
              A run that went wrong:{' '}
              <Link component={RouterLink} to={memoriesPath(d.domain, runId, 'findings')} sx={{ color: '#18181b' }}>
                discard its {d.by_type.fact} findings…
              </Link>{' '}
              Nothing changes until you confirm, and what it learned about the code base is kept.
            </Typography>
          ))}
        </Box>
      )}

      {finished && (
        <Drawer anchor="right" open={asking} onClose={() => setAsking(false)} ModalProps={{ keepMounted: asked }}
          PaperProps={{ sx: { width: { xs: '100%', md: 560 } } }}>
          <Box component="section" aria-label="Ask about this run" sx={{ p: 2.5 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1.5 }}>
              <Typography variant="subtitle1" component="h2" sx={{ fontWeight: 600 }}>Ask about this run</Typography>
              <Button size="small" onClick={() => setAsking(false)} sx={{ textTransform: 'none' }}>Close</Button>
            </Box>
            {asked && <RunDiscussion runId={runId} title={`${name}${runTarget(run.inputDict) ? ` of ${runTarget(run.inputDict)}` : ''}`} />}
          </Box>
        </Drawer>
      )}
    </Box>
  );
}
