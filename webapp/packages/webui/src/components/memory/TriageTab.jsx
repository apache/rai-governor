// Triage: a person decides on each finding a scan run wrote (scans that
// remember): Valid, Not an issue, Duplicate, or Later to set it aside.
// Not an issue can also write guidance every later scan of the repo is
// given. Proposed guidance from the pipeline waits here for Accept or
// Reject, and a new version of the repo's guidance digest for a person
// to accept.
//
// A suggestion only fills the choice in: nothing is decided until it is
// recorded. Later sets findings aside without deciding them. Keys, with the
// list focused: j and k move, x ticks.
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link as RouterLink } from 'react-router-dom';
import {
  Alert,
  Box,
  Button,
  Checkbox,
  Chip,
  CircularProgress,
  FormControlLabel,
  MenuItem,
  Paper,
  Radio,
  RadioGroup,
  Stack,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material';
import memoryService from '../../services/memoryService';
import { EntryBody } from './memoryBits';
import { httpUrl } from './memoryFormat';
import {
  KINDS, WRITES_GUIDANCE, isFinding, kindLabel, matchText, patchText, repoOf,
} from './triageFormat';

// Two lists everyone uses, and four narrower ones that show only when
// they hold something.
const FILTERS = [
  { key: 'needs', label: 'To decide', main: true },
  { key: 'decided', label: 'Decided', main: true },
  { key: 'suggested', label: 'With a suggestion' },
  { key: 'proposals', label: 'Proposed guidance' },
  { key: 'later', label: 'Later' },
  { key: 'unlocated', label: 'Files not found' },
];

const SEV_COLOR = { Critical: '#7f1d1d', High: '#b91c1c', Medium: '#b45309', Low: '#3f3f46' };

const badgeSx = { height: 20, fontSize: '0.7rem', bgcolor: '#f4f4f5', border: '1px solid #e4e4e7' };
const suggestSx = { height: 20, fontSize: '0.7rem', bgcolor: '#eff6ff', color: '#1e40af', border: '1px solid #bfdbfe' };
const decidedSx = { height: 20, fontSize: '0.7rem', bgcolor: '#ecfdf5', color: '#065f46', border: '1px solid #a7f3d0' };
const darkBtn = { bgcolor: '#18181b', textTransform: 'none', '&:hover': { bgcolor: '#27272a' } };

// Decisions from a JSON file (someone's agent triaged the report): preview
// which line matches which of the run's findings, then record them as you.
// The report's FINDING ids are only unique within one run, so it needs one.
//   { "report": "<output directory>", "decided_by": "<uid>",
//     "dispositions": [{ "finding": "FINDING-003", "kind": "valid", "why": "..." }, ...] }
const IMPORT_STATUS = {
  ready: 'will be recorded', recorded: 'recorded', 'already decided': 'already decided the same way',
  'not found': 'no such finding in this run', ambiguous: 'matches more than one entry', refused: 'refused',
};

// What a decisions file looks like: shown under the import, copyable into
// an agent's prompt.
const IMPORT_EXAMPLE = JSON.stringify({
  report: 'ASVS/llmao-experiments/tooling-agenda/tooling-agenda-2026-11-12-421acec',
  decided_by: 'tn',
  dispositions: [
    { finding: 'FINDING-003', title: 'Logout does not invalidate session cookies', kind: 'valid',
      why: 'Signed cookie with no server-side record.', filed_as: 'https://github.com/apache/tooling-agenda/issues/1211' },
    { finding: 'FINDING-005', title: 'No session invalidation on account disablement', kind: 'duplicate',
      duplicate_of: 'FINDING-003', why: 'Same root cause.' },
    { finding: 'FINDING-021', title: 'No Origin header validation in WebSocket handshake', kind: 'fp_wrong',
      why: 'check_websocket checks Origin before the handshake.' },
    { finding: 'FINDING-022', title: 'Insecure MD5 for report integrity', kind: 'fp_context',
      why: 'An optional concurrency token, not an integrity control.',
      guidance: { text: 'The MD5 digest in reporter.py is a stale-write token, not a security control.', scope: 'all' } },
    { finding: 'FINDING-088', title: 'CSP lacks report-uri', kind: 'by_design', why: 'Documented choice in security_headers.py.' },
  ],
}, null, 2);

const DOCS_URL = 'https://github.com/apache/rai-governor/blob/main/docs/memory.md#api';

function ImportExample() {
  const [show, setShow] = useState(false);
  const [copied, setCopied] = useState(false);
  return (
    <Box sx={{ mb: 1 }}>
      <Button size="small" sx={{ textTransform: 'none', p: 0, minWidth: 0 }} aria-expanded={show} onClick={() => setShow(!show)}>
        {show ? 'Hide the example' : 'Show an example'}
      </Button>
      {show && (
        <Box sx={{ mt: 0.5 }}>
          <Typography variant="caption" color="text.secondary" component="p">
            <code>kind</code> is one of <code>valid</code>, <code>duplicate</code> (with <code>duplicate_of</code>),
            {' '}<code>fp_wrong</code>, <code>fp_context</code> or <code>by_design</code>; only the last two take <code>guidance</code>
            {' '}(<code>scope</code>: <code>all</code>, <code>asvs</code> or <code>glasswing</code>). <code>finding</code> is the report&apos;s id;
            {' '}<code>title</code> is its title there. Leave out what isn&apos;t decided. <a href={DOCS_URL} target="_blank" rel="noreferrer">Full reference</a>
          </Typography>
          <Box component="pre" aria-label="Example decisions file"
            sx={{ m: 0, mt: 0.5, p: 1, bgcolor: '#f4f4f5', borderRadius: 1, fontSize: 11, maxHeight: 260, overflow: 'auto' }}>
            {IMPORT_EXAMPLE}
          </Box>
          <Button size="small" sx={{ textTransform: 'none', mt: 0.5 }} onClick={async () => {
            try {
              await navigator.clipboard.writeText(IMPORT_EXAMPLE);
              setCopied(true);
            } catch {
              setCopied(false);
            }
          }}>
            {copied ? 'Copied' : 'Copy'}
          </Button>
        </Box>
      )}
    </Box>
  );
}

function ImportDecisions({ domain, run, onDone }) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState('');
  const [out, setOut] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const send = async (apply) => {
    setBusy(true);
    setError(null);
    try {
      let file;
      try { file = JSON.parse(text); } catch { throw new Error('That is not JSON.'); }
      const res = await memoryService.importDecisions(domain, run, file, apply);
      setOut(res);
      if (apply) onDone?.();
    } catch (e) {
      setError(e.message);
    }
    setBusy(false);
  };

  if (!open) {
    return (
      <Button size="small" sx={{ textTransform: 'none', mb: 1 }} onClick={() => setOpen(true)}>
        Import decisions from a file…
      </Button>
    );
  }
  const ready = out && !out.applied ? (out.counts?.ready || 0) : 0;
  return (
    <Paper variant="outlined" sx={{ p: 2, mb: 2 }} component="section" aria-label="Import decisions">
      <Typography variant="subtitle2">Import decisions for this run</Typography>
      <Typography variant="caption" color="text.secondary" component="p" sx={{ mb: 1 }}>
        A JSON file with <code>report</code>, <code>decided_by</code> and <code>dispositions</code>, each naming a finding by its
        report id (<code>FINDING-003</code>) with a <code>kind</code> and optional <code>why</code>, <code>duplicate_of</code>,
        {' '}<code>filed_as</code> and <code>guidance</code>. Give each a <code>title</code> too if the run recorded no report ids.
        Preview first; recording makes them your decisions, noting who triaged.
      </Typography>
      <ImportExample />
      <Button size="small" component="label" sx={{ textTransform: 'none' }}>
        Choose file
        <input hidden type="file" accept=".json,application/json" aria-label="Decisions file"
          onChange={async (e) => { const f = e.target.files?.[0]; if (f) { setText(await f.text()); setOut(null); } }} />
      </Button>
      <TextField
        label="Or paste the JSON" multiline minRows={4} maxRows={14} fullWidth size="small" sx={{ my: 1 }}
        value={text} onChange={(e) => { setText(e.target.value); setOut(null); }}
        inputProps={{ style: { fontFamily: 'monospace', fontSize: 12 } }}
      />
      <Stack direction="row" spacing={1}>
        <Button size="small" variant="outlined" disabled={busy || !text.trim()} onClick={() => send(false)}
          sx={{ textTransform: 'none' }}>Preview</Button>
        <Button size="small" variant="contained" disabled={busy || !ready} onClick={() => send(true)} sx={darkBtn}>
          {ready ? `Record ${ready} ${ready === 1 ? 'decision' : 'decisions'}` : 'Record'}
        </Button>
        <Button size="small" onClick={() => { setOpen(false); setOut(null); setText(''); }} sx={{ textTransform: 'none' }}>Close</Button>
      </Stack>
      {error && <Alert severity="error" sx={{ mt: 1 }}>{error}</Alert>}
      {out && (
        <Box sx={{ mt: 1.5 }}>
          <Typography variant="body2" sx={{ fontWeight: 600 }}>
            {out.applied ? 'Recorded. ' : 'Preview. '}
            {Object.entries(out.counts || {}).map(([k, n]) => `${n} ${IMPORT_STATUS[k] || k}`).join(' · ')}
          </Typography>
          <Box component="ul" sx={{ m: 0, mt: 0.5, pl: 2.5, fontSize: 13, maxHeight: 320, overflow: 'auto' }}>
            {out.lines.map((l) => (
              <li key={l.line}>
                <code>{l.finding}</code>{l.title && <> · {l.title}</>}{l.matched_by === 'title' && ' (matched by title)'}
                {' · '}{l.kind ? kindLabel(l.kind) : ''}
                {' · '}<b>{IMPORT_STATUS[l.status] || l.status}</b>{l.detail && <>: {l.detail}</>}
              </li>
            ))}
          </Box>
        </Box>
      )}
    </Paper>
  );
}

// Findings per page: the server pages each list (GET /memory/{domain}/triage).
const PAGE = 50;
// Most findings one batch decision takes (the API's limit).
const MAX_BATCH = 1000;

function Pager({ offset, total, onChange }) {
  if (total <= PAGE) return null;
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mt: 1 }}>
      <Typography variant="caption" color="text.secondary">
        {offset + 1}–{Math.min(offset + PAGE, total)} of {total}
      </Typography>
      <Button size="small" disabled={offset === 0} sx={{ textTransform: 'none' }}
        onClick={() => onChange(Math.max(0, offset - PAGE))}>Previous</Button>
      <Button size="small" disabled={offset + PAGE >= total} sx={{ textTransform: 'none' }}
        onClick={() => onChange(offset + PAGE)}>Next</Button>
    </Box>
  );
}

function Badges({ hit, run }) {
  const ev = hit.evidence || {};
  const patch = patchText(ev.patch);
  return (
    <Box sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap', mt: 0.75 }}>
      {(ev.matches || []).map((m, i) => <Chip key={i} label={matchText(m)} size="small" sx={badgeSx} />)}
      {patch && <Chip label={`Patch: ${patch}`} size="small" sx={badgeSx} />}
      {run && hit.run !== run && (hit.seen_in_runs || []).includes(run) && (
        <Chip label="Found again: first recorded by an earlier scan" size="small" sx={badgeSx} />
      )}
      {ev.seen_again?.length > 0 && (
        <Chip label={`Found again by ${ev.seen_again.length} later ${ev.seen_again.length === 1 ? 'scan' : 'scans'}`} size="small" sx={badgeSx} />
      )}
      {hit.disposition && <Chip label={`Decided: ${kindLabel(hit.disposition)}`} size="small" sx={decidedSx} />}
      {!hit.disposition && ev.suggested?.kind && (
        <Chip label={`Suggested: ${kindLabel(ev.suggested.kind)}${ev.suggested.duplicate_of ? ` of ${ev.suggested.duplicate_of}` : ''}`}
          size="small" sx={suggestSx} />
      )}
    </Box>
  );
}

function FindingRow({ hit, run, selected, onClick, checked, onCheck }) {
  const f = hit.evidence?.finding || {};
  return (
    <Paper
      variant="outlined" onClick={onClick}
      sx={{
        p: 1.5, cursor: 'pointer', display: 'flex', gap: 1, alignItems: 'flex-start',
        borderColor: selected ? '#18181b' : undefined, borderWidth: selected ? 1.5 : 1,
        '&:hover': { borderColor: '#71717a' },
      }}
    >
      {onCheck && (
        <Checkbox
          size="small" checked={!!checked} disabled={Boolean(hit.status)}
          onClick={(e) => e.stopPropagation()} onChange={(e) => onCheck(e.target.checked)}
          slotProps={{ input: { 'aria-label': `Select: ${hit.title || hit.id}` } }}
          sx={{ p: 0.25, mt: -0.25 }}
        />
      )}
      <Box sx={{ minWidth: 0 }}>
        <Typography variant="caption" sx={{ color: 'text.secondary' }}>
          {f.severity && <span style={{ color: SEV_COLOR[f.severity] || '#3f3f46', fontWeight: 600 }}>{f.severity} </span>}
          {f.global_id}{f.file && <> · <code>{f.file}</code></>}
        </Typography>
        <Typography variant="body2" sx={{ fontWeight: 600, mt: 0.25 }}>{hit.title || hit.id}</Typography>
        <Badges hit={hit} run={run} />
      </Box>
    </Paper>
  );
}

// The extras of guidance: its own text when it should say more than the
// reason, which scanners get it, and Always use.
function GuidanceFields({ g, setG, count }) {
  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
      <TextField
        multiline minRows={2} size="small" label={`Guidance text (optional)${count > 1 ? `, one entry citing all ${count}` : ''}`}
        value={g.text} onChange={(e) => setG({ ...g, text: e.target.value })}
        helperText="Left empty, the guidance is your reason. A draft is offered where the scan has one; edit freely."
      />
      <RadioGroup row value={g.scope} onChange={(e) => setG({ ...g, scope: e.target.value })} aria-label="Guidance scope">
        <FormControlLabel value="all" control={<Radio size="small" />} label={<Typography variant="body2">This repo, all scanners</Typography>} />
        <FormControlLabel value="asvs" control={<Radio size="small" />} label={<Typography variant="body2">ASVS only</Typography>} />
        <FormControlLabel value="glasswing" control={<Radio size="small" />} label={<Typography variant="body2">Glasswing only</Typography>} />
      </RadioGroup>
      <FormControlLabel
        control={<Checkbox size="small" checked={g.always} onChange={(e) => setG({ ...g, always: e.target.checked })} />}
        label={<Typography variant="body2">Always use: load it even when the prompt budget is tight</Typography>}
      />
    </Box>
  );
}

const NOT_AN_ISSUE = ['fp_wrong', 'fp_context', 'by_design'];
const choiceSx = (on) => ({
  textTransform: 'none', minHeight: 40,
  ...(on ? { bgcolor: '#18181b', color: '#fff', borderColor: '#18181b', '&:hover': { bgcolor: '#27272a', borderColor: '#27272a' } }
    : { color: '#18181b', borderColor: '#a1a1aa', bgcolor: '#fff' }),
});

// One decision, for one finding or for several. Valid is one click. Not
// an issue asks which kind and why; Duplicate asks of what. What is stored
// is one of the five dispositions, as before: "the scan got it wrong" is
// fp_wrong, or fp_context when the reason also goes to scans as guidance;
// "it works as we intend" is by_design. A suggestion from the scan opens
// its choice filled in, and nothing is decided until it is recorded.
function DispositionForm({ hits, suggestion, onDone, batch, later }) {
  const one = hits[0];
  const s = suggestion || {};
  const [mode, setMode] = useState(NOT_AN_ISSUE.includes(s.kind) ? 'not' : s.kind === 'duplicate' ? 'duplicate' : null);
  const [intended, setIntended] = useState(s.kind === 'by_design');
  // The reason for Not an issue, and the note for Valid or Duplicate: a
  // suggestion's reason belongs to the choice it was made for.
  const [why, setWhy] = useState(NOT_AN_ISSUE.includes(s.kind) ? s.why || '' : '');
  const [note, setNote] = useState(NOT_AN_ISSUE.includes(s.kind) ? '' : s.why || '');
  const [tell, setTell] = useState(s.kind === 'fp_context' || (s.kind === 'by_design' && Boolean(s.guidance)));
  // Kept from scans so Touchstone can tell learning from obeying the list.
  const [holdout, setHoldout] = useState(false);
  const [dup, setDup] = useState(s.duplicate_of || '');
  const [filed, setFiled] = useState('');
  const [g, setG] = useState({ text: s.guidance || '', scope: s.scope || 'all', always: false });
  const [more, setMore] = useState(!NOT_AN_ISSUE.includes(s.kind) && Boolean(s.why));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const notKind = intended ? 'by_design' : tell ? 'fp_context' : 'fp_wrong';
  const guidanceText = g.text.trim() || why.trim();
  const withGuidance = mode === 'not' && tell && !holdout && Boolean(guidanceText);
  const n = hits.length;

  const record = async (kind) => {
    setBusy(true);
    setError(null);
    const d = { kind, why: NOT_AN_ISSUE.includes(kind) ? why : note, duplicateOf: kind === 'duplicate' ? dup : undefined, filedAs: kind === 'valid' ? filed : undefined,
      guidance: kind !== 'valid' && kind !== 'duplicate' && withGuidance ? { text: guidanceText, scope: g.scope, always: g.always } : undefined,
      holdout };
    try {
      const out = batch ? await memoryService.disposeBatch(hits.map((h) => h.id), d) : await memoryService.dispose(one.id, d);
      onDone(out);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  const submit = (e) => {
    e.preventDefault();
    if (mode === 'not') record(notKind);
    else if (mode === 'duplicate' && dup.trim()) record('duplicate');
  };
  const pick = (next) => setMode(mode === next ? null : next);

  return (
    <Box component="form" onSubmit={submit} aria-label={batch ? `Decide on ${n} findings` : 'Decide on this finding'}
      sx={{ display: 'flex', flexDirection: 'column', gap: 1.25 }}>
      {s.kind && (
        <Alert severity="info" icon={false} sx={{ py: 0.5 }}>
          <b>The scan suggests: {kindLabel(s.kind)}{s.duplicate_of ? ` of ${s.duplicate_of}` : ''}.</b>{s.why ? ` ${s.why}` : ''}
          {' '}It is only a starting point: nothing is decided until you record it.
        </Alert>
      )}
      {batch && <Typography variant="subtitle2">One decision for all {n}</Typography>}
      <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', alignItems: 'center' }} role="group" aria-label="Decision">
        <Tooltip title={KINDS[0].effect} describeChild>
          <span>
            <Button variant="outlined" disabled={busy} onClick={() => record('valid')} sx={choiceSx(false)}>
              {batch ? `Valid (${n})` : 'Valid'}
            </Button>
          </span>
        </Tooltip>
        <Tooltip title="Wrong, or real but intended. It is recorded, and later scans are told not to report it again." describeChild>
          <Button variant="outlined" aria-pressed={mode === 'not'} onClick={() => pick('not')} sx={choiceSx(mode === 'not')}>Not an issue</Button>
        </Tooltip>
        <Tooltip title={KINDS[1].effect} describeChild>
          <Button variant="outlined" aria-pressed={mode === 'duplicate'} onClick={() => pick('duplicate')} sx={choiceSx(mode === 'duplicate')}>Duplicate</Button>
        </Tooltip>
        {later}
        <Button size="small" aria-expanded={more} onClick={() => setMore(!more)} sx={{ textTransform: 'none', ml: 'auto', color: '#3f3f46' }}>
          {more ? 'Fewer options' : 'More options'}
        </Button>
      </Box>

      {mode === 'not' && (
        <>
          <RadioGroup row value={intended ? 'intended' : 'wrong'} onChange={(e) => setIntended(e.target.value === 'intended')} aria-label="How it is not an issue">
            <Tooltip title={KINDS[2].effect} describeChild>
              <FormControlLabel value="wrong" control={<Radio size="small" />} label={<Typography variant="body2">The scan got it wrong</Typography>} />
            </Tooltip>
            <Tooltip title={KINDS[4].effect} describeChild>
              <FormControlLabel value="intended" control={<Radio size="small" />} label={<Typography variant="body2">It works as we intend, or we accept the risk</Typography>} />
            </Tooltip>
          </RadioGroup>
          <TextField size="small" multiline minRows={2} label="Why (optional, recorded with the decision)" value={why} onChange={(e) => setWhy(e.target.value)} />
          {!holdout && (
            <FormControlLabel
              control={<Checkbox size="small" checked={tell} onChange={(e) => setTell(e.target.checked)} />}
              label={(
                <Typography variant="body2">
                  Also give this to every later scan of the repo as guidance. Scans are told of the decision either way.
                </Typography>
              )}
            />
          )}
        </>
      )}
      {mode === 'duplicate' && (
        <TextField size="small" label="Duplicate of (finding, issue or PR)" value={dup}
          onChange={(e) => setDup(e.target.value)} sx={{ maxWidth: 420 }} />
      )}
      {more && (
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1, borderTop: '1px solid #f4f4f5', pt: 1.25 }}>
          {mode !== 'not' && (
            <TextField size="small" label="Why (optional, recorded with the decision)" value={note} onChange={(e) => setNote(e.target.value)} />
          )}
          {mode === null && (
            <TextField size="small" label="Filed as (optional, for Valid): private issue or advisory" value={filed}
              onChange={(e) => setFiled(e.target.value)} sx={{ maxWidth: 420 }} />
          )}
          {mode === 'not' && tell && !holdout && <GuidanceFields g={g} setG={setG} count={n} />}
          <Tooltip placement="left" describeChild
            title="For evaluating scans: later scans aren't told of this decision, so Touchstone can see whether they find it again on their own. It counts as told after three later scans find it.">
            <FormControlLabel
              control={<Checkbox size="small" checked={holdout} onChange={(e) => setHoldout(e.target.checked)} />}
              label={(
                <Typography variant="body2">
                  Hold out from scans (evaluation): recorded here as usual, but later scans aren't told, and it writes no guidance
                </Typography>
              )}
            />
          </Tooltip>
        </Box>
      )}
      {mode !== null && (
        <Box>
          <Button type="submit" variant="contained" disabled={busy || (mode === 'duplicate' && !dup.trim())} sx={darkBtn}>
            {busy ? <CircularProgress size={16} color="inherit" />
              : `Record${batch ? ` for ${n}` : ''}${withGuidance ? ' + guidance' : ''}`}
          </Button>
        </Box>
      )}
      {error && <Alert severity="error">{error}</Alert>}
    </Box>
  );
}

function Result({ result, onUndone }) {
  const [undo, setUndo] = useState(null);
  const [busy, setBusy] = useState(false);
  if (undo) {
    return (
      <Alert severity={undo.error ? 'error' : 'info'} sx={{ mb: 2 }}>
        {undo.error || `Undid ${undo.undone.length}${undo.withdrawn?.length ? ` and withdrew ${undo.withdrawn.length} guidance ${undo.withdrawn.length === 1 ? 'entry' : 'entries'}` : ''}.`}
        {undo.skipped?.length > 0 && ` ${undo.skipped.length} left as they are: changed since.`}
      </Alert>
    );
  }
  const n = result.applied?.length ?? 0;
  return (
    <Alert
      severity={n ? 'success' : 'warning'} role="status" sx={{ mb: 2 }}
      action={n > 0 && result.batch?.startsWith('d-') && (
        <Button color="inherit" size="small" disabled={busy} onClick={async () => {
          setBusy(true);
          try { setUndo(await memoryService.undoBatch(result.batch)); onUndone?.(); } catch (e) { setUndo({ error: e.message }); }
          setBusy(false);
        }}>Undo</Button>
      )}
    >
      <Typography variant="body2" sx={{ fontWeight: 600 }}>
        {result.message || `Recorded ${kindLabel(result.kind)} for ${n} ${n === 1 ? 'finding' : 'findings'}`}
        {result.guidance?.length > 0 && `, and wrote ${result.guidance.length} guidance ${result.guidance.length === 1 ? 'entry' : 'entries'}`}
      </Typography>
      {result.skipped?.length > 0 && (
        <Box component="ul" sx={{ m: 0, mt: 0.5, pl: 2.5, fontSize: 13 }}>
          {result.skipped.map((s) => <li key={s.id}><code>{s.id}</code>: {s.reason}</li>)}
        </Box>
      )}
    </Alert>
  );
}

// Sets undecided findings aside in the Later list, or brings them back to
// Needs. Not a decision: scans and Touchstone still see them undecided.
export function LaterButton({ hits, onDone }) {
  const [busy, setBusy] = useState(false);
  const back = hits.length > 0 && hits.every((h) => h.later);
  const n = hits.length;
  const what = `${n} ${n === 1 ? 'finding' : 'findings'}`;
  return (
    <Tooltip title={back
      ? 'Back to To decide.'
      : 'Set aside to come back to. Not a decision: nothing is recorded as decided, and later scans and Touchstone still see it as undecided.'}>
      <span>
        <Button variant="outlined" disabled={busy || n === 0} sx={{ textTransform: 'none', minHeight: 40, color: '#18181b', borderColor: '#a1a1aa', bgcolor: '#fff' }}
          onClick={async () => {
            setBusy(true);
            try {
              const out = await memoryService.later(hits.map((h) => h.id), !back);
              const m = out.applied.length;
              onDone({ ...out, batch: `later-${Date.now()}`,
                message: back ? `Moved ${m} back to To decide` : `Put ${m} in Later` });
            } catch (e) {
              onDone({ applied: [], skipped: [], batch: `later-${Date.now()}`, message: e.message });
            }
            setBusy(false);
          }}>
          {back ? `Back to To decide${n > 1 ? ` (${n})` : ''}` : `Later${n > 1 ? ` (${what})` : ''}`}
        </Button>
      </span>
    </Tooltip>
  );
}

// Takes one decision back, however old; the finding goes back to triage.
// Guidance written with the decision stays: other findings may share it.
export function ReopenButton({ id, onDone }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  return (
    <>
      <Button size="small" disabled={busy} sx={{ textTransform: 'none', ml: 1, py: 0 }}
        title="Take the decision back; the finding goes back to triage. Guidance written with it stays."
        onClick={async () => {
          setBusy(true);
          setError(null);
          try {
            await memoryService.reopen(id);
            setBusy(false);
            onDone?.();
          } catch (e) {
            setError(e.message);
            setBusy(false);
          }
        }}>
        Reopen
      </Button>
      {error && <Typography component="span" variant="caption" color="error"> {error}</Typography>}
    </>
  );
}

function FindingDetail({ hit, canReview, onDone }) {
  const [entry, setEntry] = useState(null);
  useEffect(() => {
    let live = true;
    setEntry(null);
    memoryService.get(hit.id).then((e) => { if (live) setEntry(e); }, () => { if (live) setEntry({ body: '' }); });
    return () => { live = false; };
  }, [hit.id]);
  const ev = hit.evidence || {};
  const f = ev.finding || {};
  const d = hit.decision;
  return (
    <Paper variant="outlined" sx={{ p: 2.5, display: 'flex', flexDirection: 'column', gap: 1.5 }}>
      <Typography variant="subtitle1" component="h3" sx={{ fontWeight: 600 }}>{hit.title || hit.id}</Typography>
      {(f.severity || f.file) && (
        <Typography variant="body2" color="text.secondary">
          {f.severity}{f.file && <> · <code>{f.file}</code>{f.commit ? ` @ ${f.commit}` : ''}</>}
        </Typography>
      )}
      {(ev.matches?.length > 0 || ev.patch) && (
        <Box>
          <Typography variant="overline" sx={{ fontSize: '0.65rem', color: 'text.secondary' }}>What the pipeline found</Typography>
          {(ev.matches || []).map((m, i) => (
            <Typography key={i} variant="body2" sx={{ mb: 0.5 }}>
              {httpUrl(m.url) ? <a href={httpUrl(m.url)} target="_blank" rel="noreferrer" style={{ color: 'inherit' }}>{matchText(m)}</a> : matchText(m)}
              {m.title && <> · <i>{m.title}</i></>}
              {(m.confidence || m.why) && <span style={{ color: '#71717a' }}> · {m.confidence ? `${m.confidence} confidence` : ''}{m.why ? `${m.confidence ? ', ' : ''}${m.why}` : ''}</span>}
            </Typography>
          ))}
          {ev.patch && (
            <Typography variant="body2"><b>Patch: {patchText(ev.patch)}</b>{ev.patch.reason && ` · ${ev.patch.reason}`}</Typography>
          )}
        </Box>
      )}
      {entry === null ? <CircularProgress size={18} /> : (
        <Box sx={{ maxHeight: 360, overflow: 'auto', borderTop: '1px solid #f4f4f5', pt: 1 }}><EntryBody body={entry.body} /></Box>
      )}
      {d ? (
        <Alert severity="success" icon={false}>
          <b>Decided: {kindLabel(d.kind)}</b> by <code>{d.by}</code>{d.why && <> · {d.why}</>}
          {d.duplicate_of && <> · duplicate of {d.duplicate_of}</>}
          {d.filed_as && <> · filed as {d.filed_as}</>}
          {d.guidance_id && <> · guidance <RouterLink to={`/memories/entries/${encodeURIComponent(d.guidance_id)}`}>{d.guidance_id}</RouterLink></>}
          {d.holdout && <> · <b>held out from scans</b></>}
          {canReview && <ReopenButton id={hit.id} onDone={() => onDone(null)} />}
        </Alert>
      ) : canReview && !hit.status ? (
        <>
          {hit.later && (
            <Typography variant="caption" color="text.secondary">
              In Later since {String(hit.later.at || '').slice(0, 10)}{hit.later.by && `, ${hit.later.by.replace(/^human:/, '')}`}
            </Typography>
          )}
          <DispositionForm key={hit.id} hits={[hit]} suggestion={ev.suggested} onDone={onDone}
            later={<LaterButton hits={[hit]} onDone={onDone} />} />
        </>
      ) : null}
      <Typography variant="caption" sx={{ color: '#71717a' }}>
        {f.global_id || 'finding'} · <RouterLink to={`/memories/entries/${encodeURIComponent(hit.id)}`} style={{ color: 'inherit' }}>{hit.id}</RouterLink>
        {hit.status ? ` · ${hit.status}` : ''}
      </Typography>
    </Paper>
  );
}

function ProposalCard({ hit, checked, onCheck, onDone, canReview }) {
  const [entry, setEntry] = useState(null);
  const [mode, setMode] = useState(null);       // null | edit | reject
  const [text, setText] = useState('');
  const [scope, setScope] = useState('all');
  const [always, setAlways] = useState(false);
  const [why, setWhy] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  useEffect(() => {
    let live = true;
    memoryService.get(hit.id).then((e) => { if (live) { setEntry(e); setText(e.body.trim()); } }, () => {});
    return () => { live = false; };
  }, [hit.id]);

  const act = async (fn) => {
    setBusy(true);
    setError(null);
    try { onDone(await fn()); } catch (e) { setError(e.message); }
    setBusy(false);
  };
  const accept = () => act(async () => {
    const edits = mode === 'edit' ? { [hit.id]: { text, scope, always } } : {};
    const out = await memoryService.acceptProposals([hit.id], { edits });
    return { ...out, message: 'Accepted: written as your guidance', applied: out.accepted };
  });
  const reject = () => act(async () => {
    const out = await memoryService.rejectProposals([hit.id], why);
    return { ...out, message: 'Rejected, with your reason', applied: out.rejected };
  });

  return (
    <Paper variant="outlined" sx={{ p: 1.5, display: 'flex', gap: 1, borderStyle: 'dashed' }}>
      {canReview && (
        <Checkbox size="small" checked={!!checked} onChange={(e) => onCheck(e.target.checked)}
          slotProps={{ input: { 'aria-label': `Select proposal: ${hit.title || hit.id}` } }} sx={{ p: 0.25, alignSelf: 'flex-start' }} />
      )}
      <Box sx={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 1 }}>
        <Typography variant="caption" color="text.secondary">
          Proposed guidance · {hit.author?.replace(/ \(model:.*\)$/, '')}{repoOf(hit) && ` · ${repoOf(hit)}`}
        </Typography>
        <Typography variant="body2" sx={{ fontWeight: 600 }}>{hit.title || hit.summary}</Typography>
        {mode === 'edit' ? (
          <>
            <TextField multiline minRows={3} size="small" label="Guidance" value={text} onChange={(e) => setText(e.target.value)} />
            <RadioGroup row value={scope} onChange={(e) => setScope(e.target.value)} aria-label="Guidance scope">
              <FormControlLabel value="all" control={<Radio size="small" />} label={<Typography variant="body2">All scanners</Typography>} />
              <FormControlLabel value="asvs" control={<Radio size="small" />} label={<Typography variant="body2">ASVS only</Typography>} />
              <FormControlLabel value="glasswing" control={<Radio size="small" />} label={<Typography variant="body2">Glasswing only</Typography>} />
            </RadioGroup>
            <FormControlLabel control={<Checkbox size="small" checked={always} onChange={(e) => setAlways(e.target.checked)} />} label={<Typography variant="body2">Always use</Typography>} />
          </>
        ) : (
          entry ? <EntryBody body={entry.body} /> : <CircularProgress size={16} />
        )}
        {mode === 'reject' && (
          <TextField size="small" label="Why it's wrong (later proposals are checked against it)" value={why} onChange={(e) => setWhy(e.target.value)} />
        )}
        {canReview && (
          <Stack direction="row" spacing={1}>
            {mode !== 'reject' && (
              <Button size="small" variant="contained" disabled={busy || (mode === 'edit' && !text.trim())} onClick={accept} sx={darkBtn}>
                {mode === 'edit' ? 'Accept as edited' : 'Accept'}
              </Button>
            )}
            {mode === null && <Button size="small" onClick={() => setMode('edit')} sx={{ textTransform: 'none' }}>Edit</Button>}
            {mode === 'reject' ? (
              <Button size="small" variant="outlined" color="error" disabled={busy || !why.trim()} onClick={reject} sx={{ textTransform: 'none' }}>Reject</Button>
            ) : (
              <Button size="small" onClick={() => setMode('reject')} sx={{ textTransform: 'none', color: '#b91c1c' }}>Reject…</Button>
            )}
            {mode && <Button size="small" onClick={() => setMode(null)} sx={{ textTransform: 'none', color: '#52525b' }}>Cancel</Button>}
          </Stack>
        )}
        {error && <Alert severity="error">{error}</Alert>}
      </Box>
    </Paper>
  );
}

function ProposalBatchBar({ ids, onDone, onClear }) {
  const [why, setWhy] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const run = async (reject) => {
    setBusy(true);
    setError(null);
    try {
      const out = reject ? await memoryService.rejectProposals(ids, why) : await memoryService.acceptProposals(ids, { why });
      onDone({ ...out, applied: reject ? out.rejected : out.accepted,
        message: `${reject ? 'Rejected' : 'Accepted'} ${(reject ? out.rejected : out.accepted).length} proposals` });
    } catch (e) { setError(e.message); }
    setBusy(false);
  };
  return (
    <Box sx={{ position: 'sticky', bottom: 0, zIndex: 2, mt: 2, bgcolor: '#fff', borderTop: '1px solid #d4d4d8', px: 2, py: 1.5, display: 'flex', flexWrap: 'wrap', gap: 1.5, alignItems: 'center' }}>
      <Typography variant="body2" sx={{ fontWeight: 600 }}>{ids.length} proposals selected</Typography>
      <TextField size="small" label="Why (required to reject)" value={why} onChange={(e) => setWhy(e.target.value)} sx={{ flex: '1 1 300px' }} />
      <Button variant="contained" disabled={busy} onClick={() => run(false)} sx={darkBtn}>Accept {ids.length}</Button>
      <Button variant="outlined" color="error" disabled={busy || !why.trim()} onClick={() => run(true)} sx={{ textTransform: 'none' }}>Reject {ids.length}</Button>
      <Button onClick={onClear} sx={{ textTransform: 'none', color: '#52525b' }}>Clear</Button>
      {error && <Alert severity="error" sx={{ flexBasis: '100%' }}>{error}</Alert>}
    </Box>
  );
}

// What one draft rule was drafted from: the entries it cites, each with its
// decision and reason. A rule that misreads them is fixed here, at the
// decision (Reopen, then decide again), so the next draft gets it right.
function RuleSources({ ids, sources, canReview, onChanged }) {
  return (
    <Box component="ul" sx={{ m: 0, mt: 0.5, mb: 1, pl: 2.5, color: '#3f3f46' }}>
      {ids.map((id) => {
        const s = sources[id];
        if (!s) return <li key={id}><code>{id}</code> · not found here</li>;
        const link = <RouterLink to={`/memories/entries/${encodeURIComponent(id)}`}>{s.title || s.summary || id}</RouterLink>;
        if (!s.disposition) {
          return <li key={id}>{link} · {isFinding(s) ? 'not decided' : `guidance, ${s.trust_tier}`}{s.status ? `, ${s.status}` : ''}</li>;
        }
        return (
          <li key={id}>
            {link} · <b>{kindLabel(s.disposition)}</b>
            {s.why ? <> · {s.why}</> : <i style={{ color: '#b45309' }}> · no reason recorded</i>}
            {s.decided_by && <span style={{ color: '#71717a' }}> · {s.decided_by}</span>}
            {canReview && <ReopenButton id={id} onDone={onChanged} />}
          </li>
        );
      })}
    </Box>
  );
}

// The repo's guidance digest: what scans are given now, the draft after
// it and what it changes, with Accept. The next scan of the repo drafts a
// new version when decisions are newer than the accepted one.
function AddedRule({ rule, ids, sources, canReview, onChanged }) {
  const [open, setOpen] = useState(false);
  return (
    <li style={{ color: '#065f46' }}>
      Added: {rule.replace(/^- /, '')}
      {ids.length > 0 && (
        <Button size="small" sx={{ textTransform: 'none', py: 0, minWidth: 0, ml: 0.5 }} aria-expanded={open}
          onClick={() => setOpen(!open)}>
          {open ? 'Hide sources' : `${ids.length} ${ids.length === 1 ? 'source' : 'sources'}`}
        </Button>
      )}
      {open && <RuleSources ids={ids} sources={sources} canReview={canReview} onChanged={onChanged} />}
    </li>
  );
}

// waitingOnly: say nothing unless a new version waits to be accepted (the
// findings list; Knowledge shows the digest in full).
export function DigestPanel({ domain, repo, canReview, waitingOnly }) {
  const [view, setView] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => {
    memoryService.digest(domain, repo).then(setView, (e) => setError(e.message));
  }, [domain, repo]);
  useEffect(() => { load(); }, [load]);
  if (error) return <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>;
  if (!view) return null;
  const { current, draft, diff, pending, cites = {}, sources = {} } = view;
  if (waitingOnly && !draft) return null;
  return (
    <Paper variant="outlined" sx={{ p: 2, mb: 2 }} component="section" aria-label={`Guidance digest for ${repo}`}>
      <Typography variant="subtitle2">Guidance digest · {repo}</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
        {current ? <>Scans use the version accepted {current.created?.slice(0, 10)} (<RouterLink to={`/memories/entries/${encodeURIComponent(current.id)}`}>{current.id}</RouterLink>).</>
          : 'No digest accepted yet: scans get the guidance entries one by one.'}
        {pending > 0 && (current
          ? ` ${pending} ${pending === 1 ? 'decision is' : 'decisions are'} newer than it; the next scan of ${repo} drafts a new version for you to accept here.`
          : ` ${pending} ${pending === 1 ? 'decision' : 'decisions'} so far; the next scan of ${repo} drafts one for you to accept here.`)}
      </Typography>
      {draft && (
        <Box sx={{ mt: 1.5 }}>
          <Typography variant="body2" sx={{ fontWeight: 600 }}>
            A new version is waiting: {diff.added.length} added, {diff.removed.length} removed, {diff.kept.length} unchanged
          </Typography>
          <Box component="ul" sx={{ m: 0, mt: 0.5, pl: 2.5, fontSize: 13 }}>
            {diff.added.map((r) => <AddedRule key={`a${r}`} rule={r} ids={cites[r] || []} sources={sources}
              canReview={canReview} onChanged={load} />)}
            {diff.removed.map((r) => <li key={`r${r}`} style={{ color: '#b91c1c' }}>Removed: {r.replace(/^- /, '')}</li>)}
          </Box>
          {canReview && (
            <Button size="small" variant="contained" disabled={busy} sx={{ ...darkBtn, mt: 1 }} onClick={async () => {
              setBusy(true);
              try { await memoryService.acceptDigest(draft.id); load(); } catch (e) { setError(e.message); }
              setBusy(false);
            }}>
              Accept this version
            </Button>
          )}
          <Typography variant="caption" component="div" color="text.secondary" sx={{ mt: 0.5 }}>
            Until you accept it, scans keep the last accepted version. To fix a rule, open its sources,
            reopen a decision that's wrong and decide it again; the next scan drafts from the corrected decisions.
          </Typography>
        </Box>
      )}
    </Paper>
  );
}

export default function TriageTab({ domain, run, canReview, onReviewed }) {
  const listRef = useRef(null);
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [filter, setFilter] = useState('needs');
  // Without a run, Triage covers the whole domain; a repo narrows it, and
  // brings up that repo's digest.
  const [repo, setRepo] = useState('');
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState(null);
  const [checked, setChecked] = useState(() => new Set());
  // The rest of the list past this page, fetched by "Select all N".
  const [more, setMore] = useState([]);
  const [result, setResult] = useState(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const out = await memoryService.triage(domain, { view: filter, run, repo: repo || undefined, offset, limit: PAGE });
      // The last finding on a later page was decided: step back a page.
      if (out.hits.length === 0 && offset > 0 && out.total > 0) {
        setOffset(Math.max(0, Math.floor((out.total - 1) / PAGE) * PAGE));
        return;
      }
      setData(out);
    } catch (e) {
      setError(e.message);
      setData({ hits: [], total: 0, counts: {}, repos: [] });
    }
  }, [domain, run, repo, filter, offset]);
  useEffect(() => { load(); }, [load]);

  const shown = useMemo(() => data?.hits || [], [data]);
  useEffect(() => {
    setSelected((cur) => (shown.some((h) => h.id === cur) ? cur : shown[0]?.id || null));
    setMore([]);
    setChecked((cur) => new Set([...cur].filter((id) => shown.some((h) => h.id === id))));
  }, [shown]);
  const pick = (next) => { setFilter(next); setOffset(0); };
  const selectable = shown.filter((h) => !h.status);
  const allOnPage = selectable.length > 0 && selectable.every((h) => checked.has(h.id));
  const someOnPage = selectable.some((h) => checked.has(h.id));
  const pageAll = (on) => setChecked((cur) => {
    const next = new Set(cur);
    selectable.forEach((h) => (on ? next.add(h.id) : next.delete(h.id)));
    return next;
  });
  // Every finding in this list, page by page, up to what one batch takes.
  const selectList = async () => {
    try {
      const all = [];
      for (let at = 0; at < Math.min(data.total, MAX_BATCH); at += 200) {
        const out = await memoryService.triage(domain, { view: filter, run, repo: repo || undefined, offset: at, limit: 200 });
        all.push(...out.hits);
        if (out.hits.length < 200) break;
      }
      const open = all.slice(0, MAX_BATCH).filter((h) => !h.status);
      setMore(open.filter((h) => !shown.some((s) => s.id === h.id)));
      setChecked(new Set(open.map((h) => h.id)));
    } catch (e) {
      setError(e.message);
    }
  };

  const done = async (out) => {
    setResult(out);
    setChecked(new Set());
    await load();
    onReviewed?.();
  };
  const toggle = (id, on) => setChecked((cur) => {
    const next = new Set(cur);
    if (on) next.add(id); else next.delete(id);
    return next;
  });
  const onKeyDown = (e) => {
    if (['INPUT', 'TEXTAREA'].includes(e.target.tagName) || e.metaKey || e.ctrlKey) return;
    const i = shown.findIndex((h) => h.id === selected);
    if (e.key === 'j' || e.key === 'k') {
      e.preventDefault();
      const next = shown[Math.min(shown.length - 1, Math.max(0, i + (e.key === 'j' ? 1 : -1)))];
      if (next) setSelected(next.id);
    } else if (e.key === 'x' && canReview && shown[i] && !shown[i].status) {
      e.preventDefault();
      toggle(shown[i].id, !checked.has(shown[i].id));
    }
  };

  if (data === null) return <Box sx={{ display: 'flex', justifyContent: 'center', p: 4 }}><CircularProgress size={28} /></Box>;
  const current = shown.find((h) => h.id === selected);
  const checkedHits = [...shown, ...more].filter((h) => checked.has(h.id));
  const counts = data.counts || {};
  const repos = data.repos || [];
  const empty = !(counts.needs || counts.proposals || counts.decided);
  // A digest version waiting for a person shows above the list: the picked
  // repo's, or each repo's when there are only a few.
  const digests = repo ? [repo] : repos.slice(0, 6);
  const pager = <Pager offset={offset} total={data.total} onChange={(o) => { setOffset(o); setChecked(new Set()); }} />;

  return (
    <Box>
      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
      {(repos.length > 1 || (!run && repos.length > 0)) && (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mb: 1.5, flexWrap: 'wrap' }}>
          <TextField
            select size="small" label="Repo" value={repo} sx={{ minWidth: 280, bgcolor: '#fff' }}
            onChange={(e) => { setRepo(e.target.value); setOffset(0); }}
          >
            <MenuItem value="">All repos</MenuItem>
            {repos.map((r) => <MenuItem key={r} value={r}>{r}</MenuItem>)}
          </TextField>
        </Box>
      )}
      {digests.map((r) => <DigestPanel key={r} domain={domain} repo={r} canReview={canReview} waitingOnly />)}
      <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', mb: 1.5 }} role="tablist" aria-label="Which findings">
        {FILTERS.filter((f) => f.main || counts[f.key] > 0 || filter === f.key).map((f) => (
          <Chip
            key={f.key} role="tab" aria-selected={filter === f.key} clickable
            label={`${f.label} · ${counts[f.key] || 0}`} onClick={() => pick(f.key)}
            size={f.main ? 'medium' : 'small'}
            sx={{
              ...(filter === f.key ? { bgcolor: '#18181b', color: '#fff', '&:hover': { bgcolor: '#27272a' } }
                : f.main ? { bgcolor: '#fff', border: '1px solid #a1a1aa' } : { bgcolor: 'transparent', color: '#3f3f46', border: '1px dashed #d4d4d8' }),
              ...(f.main ? {} : { alignSelf: 'center' }),
            }}
          />
        ))}
      </Box>
      {result && <Result key={result.batch} result={result} onUndone={async () => { await load(); onReviewed?.(); }} />}
      {empty && (
        <Typography variant="body2" color="text.secondary" sx={{ p: 2 }}>
          {run ? 'This run wrote no findings or proposals here.' : 'No scan findings or proposals here yet.'}
        </Typography>
      )}
      {!empty && filter === 'proposals' && (
        <Stack spacing={1}>
          {shown.length === 0 && <Typography variant="body2" color="text.secondary" sx={{ p: 2 }}>No proposals waiting.</Typography>}
          {shown.map((h) => (
            <ProposalCard key={h.id} hit={h} canReview={canReview} checked={checked.has(h.id)}
              onCheck={(on) => toggle(h.id, on)} onDone={done} />
          ))}
          <Typography variant="caption" color="text.secondary">
            Accepting writes the guidance as your entry, scoped to the repo. The proposal is kept, linked, so you can see where guidance came from.
          </Typography>
          {pager}
          {canReview && checked.size > 0 && (
            <ProposalBatchBar ids={[...checked]} onDone={done} onClear={() => setChecked(new Set())} />
          )}
        </Stack>
      )}
      {!empty && filter !== 'proposals' && (
        <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: '5fr 7fr' }, gap: 2, alignItems: 'start' }}>
          <Stack spacing={1} ref={listRef} tabIndex={0} onKeyDown={onKeyDown} aria-label="Findings" sx={{ outline: 'none' }}>
            {canReview && filter !== 'decided' && (
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
                <FormControlLabel
                  sx={{ ml: 0, mr: 0 }}
                  control={(
                    <Checkbox size="small" checked={allOnPage} indeterminate={someOnPage && !allOnPage}
                      disabled={selectable.length === 0} onChange={() => pageAll(!allOnPage)} sx={{ p: 0.25, mr: 0.5 }} />
                  )}
                  label={<Typography variant="caption">{allOnPage ? 'Clear this page' : 'Select this page'}</Typography>}
                />
                {allOnPage && data.total > shown.length && checked.size < Math.min(data.total, MAX_BATCH) && (
                  <Button size="small" sx={{ textTransform: 'none', py: 0 }} onClick={selectList}>
                    Select all {Math.min(data.total, MAX_BATCH)}{data.total > MAX_BATCH ? ` of ${data.total}` : ''} in this list
                  </Button>
                )}
                {checked.size > shown.length && (
                  <Typography variant="caption" color="text.secondary">{checked.size} selected across pages</Typography>
                )}
                <Typography variant="caption" sx={{ color: '#71717a', ml: 'auto' }}>j / k move · x select</Typography>
              </Box>
            )}
            {shown.length === 0 && (
              <Typography variant="body2" color="text.secondary" sx={{ p: 2 }}>Nothing here.</Typography>
            )}
            {shown.map((h) => (
              <FindingRow
                run={run}
                key={h.id} hit={h} selected={h.id === selected}
                onClick={() => { setSelected(h.id); listRef.current?.focus(); }}
                checked={checked.has(h.id)}
                onCheck={canReview && filter !== 'decided' ? (on) => toggle(h.id, on) : undefined}
              />
            ))}
            {pager}
          </Stack>
          <Box>
            {checkedHits.length > 1 ? (
              <Paper variant="outlined" sx={{ p: 2.5 }}>
                <Typography variant="body2" sx={{ fontWeight: 600, mb: 1 }}>{checkedHits.length} findings selected</Typography>
                <DispositionForm key={checkedHits.map((h) => h.id).join(',')} hits={checkedHits} batch onDone={done}
                  later={<LaterButton hits={checkedHits} onDone={done} />} />
              </Paper>
            ) : current ? (
              <FindingDetail hit={current} canReview={canReview} onDone={done} />
            ) : null}
          </Box>
        </Box>
      )}
      {canReview && run && (
        <Box sx={{ mt: 2 }}>
          <ImportDecisions domain={domain} run={run} onDone={async () => { await load(); onReviewed?.(); }} />
        </Box>
      )}
    </Box>
  );
}
