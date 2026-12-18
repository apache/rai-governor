// Discuss this run: ask a model about a finished run's result.
//
// For anyone who can see the run, on their own allowance. The server reads
// the result from the run itself and adds it to every question; this page
// sends only the conversation, which lives here and nowhere else: leaving
// the page ends it. Read-only: the model has no tools.
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Link as RouterLink, useParams } from 'react-router-dom';
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Link,
  MenuItem,
  Paper,
  TextField,
  Typography,
} from '@mui/material';
import workloadService from '../services/workloadService';
import chatService from '../services/chatService';
import { discussRun } from '../services/runService';
import { LIVE_STATUSES, runTarget } from '../components/workloads/runFormat';
import { discussModels } from '../components/workloads/discussModels';

const PICK = 'governor.runDiscussModel';

function remembered(choices) {
  try {
    const got = window.localStorage.getItem(PICK);
    if (got && choices.includes(got)) return got;
  } catch { /* storage unavailable */ }
  return choices.find((c) => c.startsWith('llmao/')) || choices[0] || '';
}

function Turn({ role, text, pending }) {
  const mine = role === 'user';
  return (
    <Box component="li" aria-label={mine ? 'You' : 'Model'}
      sx={{ alignSelf: mine ? 'flex-end' : 'stretch', maxWidth: mine ? '80%' : '100%' }}>
      <Typography variant="caption" sx={{ color: '#71717a' }}>{mine ? 'You' : 'Model'}</Typography>
      <Box sx={{
        whiteSpace: 'pre-wrap', wordBreak: 'break-word', fontSize: 14, lineHeight: 1.6, p: 1.5, borderRadius: 1,
        bgcolor: mine ? '#f4f4f5' : '#fff', border: mine ? 'none' : '1px solid #e4e4e7',
      }}>
        {text || (pending ? '…' : '')}
      </Box>
    </Box>
  );
}

export default function RunDiscussPage() {
  const { runId } = useParams();
  const [run, setRun] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const [choices, setChoices] = useState([]);
  const [pick, setPick] = useState('');
  const [turns, setTurns] = useState([]);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [context, setContext] = useState(null);
  const stopper = useRef(null);

  useEffect(() => {
    let live = true;
    workloadService.getRun(runId).then(
      (r) => { if (live) setRun(r); },
      (e) => { if (live) setLoadError(e.status === 404 ? 'not-found' : e.message); },
    );
    chatService.getProviders().then((p) => {
      if (!live) return;
      const got = discussModels(p);
      setChoices(got);
      setPick(remembered(got));
    }, () => { if (live) setChoices([]); });
    return () => { live = false; stopper.current?.abort(); };
  }, [runId]);

  const choose = (value) => {
    setPick(value);
    try { window.localStorage.setItem(PICK, value); } catch { /* storage unavailable */ }
  };

  const ask = async (e) => {
    e?.preventDefault();
    const question = input.trim();
    if (!question || busy || !pick) return;
    const [provider, ...rest] = pick.split('/');
    const model = rest.join('/');
    const asked = [...turns, { role: 'user', content: question }];
    setTurns([...asked, { role: 'assistant', content: '', pending: true }]);
    setInput('');
    setError(null);
    setBusy(true);
    const ctl = new AbortController();
    stopper.current = ctl;
    let answer = '';
    const show = (pending) => setTurns([...asked, { role: 'assistant', content: answer, pending }]);
    try {
      await discussRun(runId, { provider, model, messages: asked.map(({ role, content }) => ({ role, content })) }, {
        signal: ctl.signal,
        onEvent: (ev) => {
          if (ev.type === 'context') setContext(ev);
          else if (ev.type === 'delta') { answer += ev.text; show(true); }
          else if (ev.type === 'error') setError(ev.message);
        },
      });
      if (answer) show(false);
      else { setTurns(asked.slice(0, -1)); setInput(question); }
    } catch (err) {
      if (err.name !== 'AbortError') setError(err.message);
      if (answer) show(false);
      else { setTurns(asked.slice(0, -1)); setInput(question); }
    } finally {
      setBusy(false);
      stopper.current = null;
    }
  };

  const title = useMemo(() => {
    if (!run) return '';
    const target = runTarget(run.inputDict);
    return `${run.agentName}${target ? ` of ${target}` : ''}`;
  }, [run]);

  if (loadError === 'not-found') {
    return <Box sx={{ p: 4, maxWidth: 720, mx: 'auto' }}><Alert severity="info">No such run, or not one you can see.</Alert></Box>;
  }
  if (loadError) return <Box sx={{ p: 4 }}><Alert severity="error">{loadError}</Alert></Box>;
  if (!run) return <Box sx={{ display: 'flex', justifyContent: 'center', p: 6 }}><CircularProgress size={28} /></Box>;

  const runPath = `/run/${encodeURIComponent(runId)}`;
  if (LIVE_STATUSES.includes(run.status)) {
    return (
      <Box sx={{ p: 4, maxWidth: 720, mx: 'auto' }}>
        <Alert severity="info">This run hasn't finished. <Link component={RouterLink} to={runPath}>Back to the run</Link></Alert>
      </Box>
    );
  }

  return (
    <Box sx={{ p: { xs: 2, md: 4 }, maxWidth: 900, mx: 'auto', display: 'flex', flexDirection: 'column', gap: 2 }}>
      <Box component="nav" aria-label="Breadcrumb" sx={{ fontSize: 13, color: '#71717a', display: 'flex', gap: 1 }}>
        <Link component={RouterLink} to={runPath} sx={{ color: '#52525b' }}>{title}</Link>
        <span aria-hidden>/</span><span>Discuss</span>
      </Box>
      <Box>
        <Typography variant="h5" component="h1" sx={{ fontWeight: 600 }}>Discuss this run</Typography>
        <Typography variant="body2" sx={{ color: '#52525b', mt: 0.5 }}>
          Ask about the result of {title}. The model reads what the run returned, and has no tools: it
          explains and discusses, and changes nothing. This conversation isn't saved; it ends when you leave
          the page. Its cost comes from your allowance.
        </Typography>
      </Box>

      {context?.cut && (
        <Alert severity="warning">
          The result is longer than this model can read beside the conversation, so it was cut: the model sees the
          first {context.keptTokens.toLocaleString()} of {context.resultTokens.toLocaleString()} tokens. A model with a
          larger window sees more.
        </Alert>
      )}

      <Paper variant="outlined" sx={{ p: 2, display: 'flex', flexDirection: 'column', gap: 2 }}>
        {turns.length > 0 && (
          <Box component="ol" aria-label="Conversation" sx={{ listStyle: 'none', m: 0, p: 0, display: 'flex', flexDirection: 'column', gap: 1.5 }}>
            {turns.map((t, i) => <Turn key={i} role={t.role} text={t.content} pending={t.pending} />)}
          </Box>
        )}
        {error && <Alert severity="error">{error}</Alert>}
        {!choices.length && <Alert severity="info">No model is available to you for this.</Alert>}
        <Box component="form" onSubmit={ask} sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
          <TextField label={turns.length ? 'Ask a follow-up' : 'Ask about the result'} value={input} multiline minRows={2}
            onChange={(e) => setInput(e.target.value)} disabled={busy}
            onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) ask(e); }} />
          <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'center', flexWrap: 'wrap' }}>
            <TextField select size="small" label="Model" value={pick} onChange={(e) => choose(e.target.value)}
              disabled={busy || !choices.length} sx={{ minWidth: 260 }}>
              {choices.map((c) => <MenuItem key={c} value={c}>{c}</MenuItem>)}
            </TextField>
            <Box sx={{ flex: 1 }} />
            {busy && <Button onClick={() => stopper.current?.abort()} sx={{ textTransform: 'none' }}>Stop</Button>}
            {turns.length > 0 && !busy && (
              <Button onClick={() => { setTurns([]); setContext(null); setError(null); }} sx={{ textTransform: 'none', color: '#52525b' }}>
                Start again
              </Button>
            )}
            <Button type="submit" variant="contained" disabled={busy || !input.trim() || !pick}
              sx={{ textTransform: 'none', bgcolor: '#18181b', '&:hover': { bgcolor: '#27272a' } }}>
              {busy ? 'Answering…' : 'Ask'}
            </Button>
          </Box>
        </Box>
      </Paper>
    </Box>
  );
}
