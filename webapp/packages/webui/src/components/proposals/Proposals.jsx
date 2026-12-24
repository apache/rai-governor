// What a project's runs suggest doing on GitHub: comments, labels, closes,
// reviews and the like, each a draft. Someone on the PMC approves one, or a
// ticked few, and it is posted then; or skips it, or sets it aside. The same
// list is on a run's page and on Findings. Someone who started the run but
// isn't on the PMC reads it. Shows nothing when there is nothing.
import React, { useCallback, useEffect, useState } from 'react';
import { Link as RouterLink } from 'react-router-dom';
import { Alert, Box, Button, Checkbox, Chip, CircularProgress, Link, Paper, TextField, Typography } from '@mui/material';
import proposalService from '../../services/proposalService';
import Markdown from '../Markdown';
import { runPath } from '../workloads/runFormat';

const OP = {
  comment: 'Comment', add_labels: 'Add label', remove_labels: 'Remove label', close: 'Close', review: 'Review',
  convert_to_draft: 'Convert to draft', request_review: 'Request review', assign: 'Assign',
  new_issue: 'New issue', text: 'Text to copy',
};
const EDITABLE = ['comment', 'review', 'close', 'new_issue', 'text'];
const MOST = 50; // the API posts at most this many at once
const dark = { textTransform: 'none', bgcolor: '#18181b', '&:hover': { bgcolor: '#27272a' } };
const plain = { textTransform: 'none', color: '#18181b', borderColor: '#a1a1aa', bgcolor: '#fff' };
const quiet = { textTransform: 'none', color: '#3f3f46' };

// A proposal is a model's: only a GitHub address becomes a link.
const github = (u) => (typeof u === 'string' && u.startsWith('https://github.com/') ? u : null);
const list = (v) => (Array.isArray(v) ? v : []);
const who = (uid) => String(uid || '').replace(/^[a-z]+:/, '');
const day = (at) => String(at || '').slice(0, 10);
const isOpen = (p) => p.status === 'pending' || p.status === 'failed';
const nameOf = (p) => (p.op === 'new_issue' ? p.issue_title : `${p.number != null ? `#${p.number} ` : ''}${p.title || ''}`.trim()) || OP[p.op];

function Proposal({ p, canApprove, showRun, checked, onCheck, busy, act, onEdited, project }) {
  const [draft, setDraft] = useState(null);
  const [error, setError] = useState(null);
  const [copied, setCopied] = useState(false);
  const url = github(p.url);
  const done = github(p.result_url);
  const open = isOpen(p);
  const may = open && canApprove;

  const saveDraft = async () => {
    try {
      await proposalService.edit(project, p.id, draft);
      setDraft(null);
      setError(null);
      onEdited();
    } catch (e) {
      setError(e.message);
    }
  };
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(p.body);
      setCopied(true);
      setTimeout(() => setCopied(false), 2500);
    } catch {
      setError('Select the text to copy it');
    }
  };

  return (
    <Paper variant="outlined" component="article" aria-label={`${OP[p.op] || p.op}: ${nameOf(p)}`} sx={{ p: 2, display: 'flex', gap: 1 }}>
      {may && p.postable && (
        <Checkbox size="small" checked={checked} onChange={(e) => onCheck(e.target.checked)} sx={{ alignSelf: 'flex-start', mt: -0.75, ml: -1 }}
          slotProps={{ input: { 'aria-label': `Select ${nameOf(p)}` } }} />
      )}
      <Box sx={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 1 }}>
        <Box sx={{ display: 'flex', gap: 1, alignItems: 'baseline', flexWrap: 'wrap' }}>
          <Chip size="small" label={p.op === 'review' && p.review_event === 'request_changes' ? 'Review: request changes' : OP[p.op] || p.op}
            sx={{ bgcolor: '#dbeafe', color: '#1e3a8a', fontWeight: 600 }} />
          {url
            ? <Link href={url} target="_blank" rel="noreferrer noopener" variant="body2" sx={{ color: '#18181b', fontWeight: 600, overflowWrap: 'anywhere' }}>{nameOf(p)}</Link>
            : <Typography variant="body2" sx={{ fontWeight: 600, overflowWrap: 'anywhere' }}>{nameOf(p)}</Typography>}
          <Typography variant="caption" sx={{ color: '#52525b' }}>
            {[p.repo, p.source, p.group, p.confidence && `${p.confidence} confidence`].filter(Boolean).join(' · ')}
          </Typography>
          {open && p.later && <Chip size="small" variant="outlined" label="Set aside" />}
        </Box>
        {p.why && <Typography variant="body2" color="text.secondary" sx={{ overflowWrap: 'anywhere' }}>{p.why}</Typography>}
        {list(p.labels).length > 0 && <Typography variant="body2">Labels: <b>{p.labels.join(', ')}</b></Typography>}
        {list(p.reviewers).length > 0 && <Typography variant="body2">People: {p.reviewers.map((l) => `@${l}`).join(', ')}</Typography>}
        {open && list(p.checks).map((c) => <Alert key={c} severity="warning" sx={{ py: 0 }}>{c}</Alert>)}
        {draft !== null
          ? <TextField multiline minRows={4} fullWidth size="small" label="What will be posted" value={draft} onChange={(e) => setDraft(e.target.value)} />
          : p.body && (
            <Box sx={{ bgcolor: '#fafafa', border: '1px solid #e4e4e7', borderRadius: 1, p: 1.5, maxHeight: 360, overflow: 'auto' }}>
              <Markdown text={p.body} />
            </Box>
          )}
        {open && p.edited_by && draft === null && <Typography variant="caption" sx={{ color: '#52525b' }}>Edited by {who(p.edited_by)}</Typography>}
        {open && p.changed && (
          <Alert severity="info" sx={{ py: 0 }} action={may && !p.changed.includes('closed') && (
            <Button size="small" disabled={busy} onClick={() => act('apply', [p.id], true)} sx={{ textTransform: 'none' }}>Post anyway</Button>)}>
            Not posted. {p.changed} Open it and check that the draft still fits.
          </Alert>
        )}
        {p.status === 'failed' && <Alert severity="error" sx={{ py: 0 }}>Not posted. {p.error}</Alert>}
        {p.status === 'applying' && <Typography variant="body2" color="text.secondary">Being posted…</Typography>}
        {error && <Alert severity="error" sx={{ py: 0 }}>{error}</Alert>}

        {draft !== null && (
          <Box sx={{ display: 'flex', gap: 1 }}>
            <Button size="small" variant="contained" onClick={saveDraft} sx={dark}>Save text</Button>
            <Button size="small" onClick={() => setDraft(null)} sx={quiet}>Cancel</Button>
          </Box>
        )}
        {draft === null && may && (
          <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', alignItems: 'center' }}>
            {p.postable
              ? <Button size="small" variant="contained" disabled={busy} onClick={() => act('apply', [p.id])} sx={dark}>{p.status === 'failed' ? 'Try again' : 'Approve and post'}</Button>
              : <Button size="small" variant="outlined" onClick={copy} sx={plain}><span aria-live="polite">{copied ? 'Copied' : 'Copy text'}</span></Button>}
            <Button size="small" variant="outlined" disabled={busy} onClick={() => act('dismiss', [p.id])} sx={plain}>Skip</Button>
            <Button size="small" variant="outlined" disabled={busy} onClick={() => act(p.later ? 'restore' : 'later', [p.id])} sx={plain}>
              {p.later ? 'Bring back' : 'Later'}
            </Button>
            {EDITABLE.includes(p.op) && <Button size="small" onClick={() => setDraft(p.body || '')} sx={quiet}>Edit</Button>}
            {showRun && p.run_id && <Button size="small" component={RouterLink} to={runPath(p.run_id)} sx={quiet}>Its run</Button>}
          </Box>
        )}
        {p.status === 'applied' && (
          <Typography variant="body2" sx={{ color: '#065f46' }}>
            {p.result_note || 'Posted'}, approved by {who(p.decided_by)}, {day(p.decided_at)}.{' '}
            {done && <Link href={done} target="_blank" rel="noreferrer noopener" sx={{ color: '#1d4ed8' }}>See it on GitHub</Link>}
          </Typography>
        )}
        {p.status === 'dismissed' && (
          <Typography variant="body2" sx={{ color: '#52525b' }}>
            Skipped by {who(p.decided_by)}, {day(p.decided_at)}.{' '}
            {canApprove && <Button size="small" disabled={busy} onClick={() => act('restore', [p.id])} sx={{ textTransform: 'none' }}>Bring back</Button>}
          </Typography>
        )}
      </Box>
    </Paper>
  );
}

function said(what, results) {
  const n = (f) => results.filter(f).length;
  const parts = [];
  const add = (count, text) => { if (count) parts.push(text(count)); };
  add(n((r) => r.status === 'applied'), (c) => `Posted ${c}.`);
  if (what === 'apply') add(n((r) => r.status === 'pending'), (c) => `${c} changed on GitHub since the draft, so ${c === 1 ? 'it wasn\'t' : 'they weren\'t'} posted.`);
  add(n((r) => r.status === 'failed'), (c) => `${c} failed.`);
  const why = [...new Set(results.filter((r) => r.status === 'skipped').map((r) => r.error))];
  if (why.length) parts.push(`${why.join('. ')}.`);
  return { text: parts.join(' '), severity: n((r) => r.status === 'failed' || r.status === 'skipped' || r.changed) ? 'warning' : 'success' };
}

export default function Proposals({ project, run, onDecided }) {
  const [data, setData] = useState(null);
  const [decided, setDecided] = useState(false);
  const [ticked, setTicked] = useState(() => new Set());
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState(null);

  // A refusal is an answer too: they aren't this person's to see.
  const load = useCallback(() => proposalService.list(project, run).then(setData, () => setData(null)), [project, run]);
  useEffect(() => { load(); }, [load]);

  if (!data || data.counts.open + data.counts.decided === 0) return null;

  const act = async (what, ids, force) => {
    setBusy(true);
    setNotice(null);
    try {
      const { results } = what === 'apply' ? await proposalService.apply(project, ids, Boolean(force)) : await proposalService[what](project, ids);
      const s = said(what, results);
      if (s.text) setNotice(s);
      setTicked(new Set());
      await load();
      onDecided?.();
    } catch (e) {
      setNotice({ severity: 'error', text: e.message });
    } finally {
      setBusy(false);
    }
  };
  const can = data.canApprove;
  const shown = decided ? data.decided : data.open;
  const postable = can && !decided ? data.open.filter((p) => isOpen(p) && p.postable && !p.later).map((p) => p.id) : [];
  const chosen = data.open.filter((p) => ticked.has(p.id)).map((p) => p.id).slice(0, MOST);
  const tick = (ids, on) => setTicked((was) => {
    const next = new Set(was);
    ids.forEach((i) => (on ? next.add(i) : next.delete(i)));
    return next;
  });

  return (
    <Box component="section" aria-label="Proposed actions" sx={{ display: 'flex', flexDirection: 'column', gap: 1.25, mb: 3 }}>
      <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
        <Typography variant="subtitle1" component="h2" sx={{ fontWeight: 600, mr: 1 }}>Proposed actions</Typography>
        <Box role="tablist" aria-label="Proposed actions" sx={{ display: 'flex', gap: 1 }}>
          {[['To decide', false, data.counts.open], ['Decided', true, data.counts.decided]].map(([label, on, n]) => (
            <Chip key={label} role="tab" aria-selected={decided === on} clickable label={`${label} · ${n}`} onClick={() => setDecided(on)}
              sx={decided === on ? { bgcolor: '#18181b', color: '#fff', '&:hover': { bgcolor: '#27272a' } } : { bgcolor: '#fff', border: '1px solid #a1a1aa' }} />
          ))}
        </Box>
        {postable.length > 1 && (
          <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', ml: 'auto' }}>
            {chosen.length > 0 && (
              <>
                <Button size="small" variant="contained" disabled={busy} onClick={() => act('apply', chosen)} sx={dark}>
                  {busy ? <CircularProgress size={16} color="inherit" /> : `Approve and post ${chosen.length}`}
                </Button>
                <Button size="small" variant="outlined" disabled={busy} onClick={() => act('dismiss', chosen)} sx={plain}>Skip {chosen.length}</Button>
              </>
            )}
            <Button size="small" onClick={() => tick(postable, chosen.length === 0)} sx={quiet}>{chosen.length ? 'Clear' : `Select all ${Math.min(postable.length, MOST)}`}</Button>
          </Box>
        )}
      </Box>
      <Typography variant="body2" color="text.secondary">
        {can
          ? 'Drafts for GitHub. Nothing is posted until you approve it. What is posted says that an AI agent drafted it and who approved.'
          : `Drafts for GitHub. ${project}'s PMC decides which are posted.`}
      </Typography>
      {notice && <Alert severity={notice.severity} onClose={() => setNotice(null)}>{notice.text}</Alert>}
      {shown.length === 0 && <Typography variant="body2" color="text.secondary" sx={{ py: 1 }}>{decided ? 'Nothing decided yet.' : 'Nothing waiting.'}</Typography>}
      {shown.map((p) => (
        <Proposal key={p.id} p={p} project={project} canApprove={can} showRun={!run} checked={ticked.has(p.id)}
          onCheck={(on) => tick([p.id], on)} busy={busy} act={act} onEdited={load} />
      ))}
    </Box>
  );
}
