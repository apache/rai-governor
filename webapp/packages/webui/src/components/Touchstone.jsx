// Touchstone's evaluation of a scan, as the run returned it
// (result.touchstone), and the chip run lists show for a flagged run.
//
//   { verdict: 'ok' | 'out_of_bounds' | 'not_comparable',
//     kinds: ['broken' | 'drift' | 'range' | 'canary'],
//     reasons: ['3 sections skipped', ...],
//     metrics: { recall | repeat_rate | precision | stability:
//                { value, low, high, held_out?: {value, low, high} } },
//     canaries_regressed: ['label', ...], config_hash, labels: { commit, count } }
import React from 'react';
import { Box, Chip, Paper, Tooltip, Typography } from '@mui/material';

const VERDICT = {
  ok: { label: 'Within range', sx: { bgcolor: '#dcfce7', color: '#166534' } },
  out_of_bounds: { label: 'Out of bounds', sx: { bgcolor: '#fef3c7', color: '#92400e' } },
  not_comparable: { label: 'Not comparable', sx: { bgcolor: '#f4f4f5', color: '#52525b' } },
};
// broken and drift are decided automatically; range and canary need a
// person to confirm.
const KIND = {
  broken: 'Broken run',
  drift: 'Labels for another commit',
  range: 'Outside its usual range',
  canary: 'Missed a known-valid finding',
};
const METRICS = [
  ['recall', 'Recall of known-valid findings'],
  ['repeat_rate', 'Repeat rate of dismissed findings'],
  ['precision', 'Precision'],
  ['stability', 'Stability against earlier runs'],
];

const num = (v) => (typeof v === 'number' ? v.toFixed(2) : '—');
const span = (m) => (m && typeof m.low === 'number' && typeof m.high === 'number' ? ` (${num(m.low)}–${num(m.high)})` : '');

/** The chip run lists show: only for a run Touchstone flagged. */
export function TouchstoneChip({ touchstone }) {
  if (!touchstone || touchstone.verdict === 'ok' || !VERDICT[touchstone.verdict]) return null;
  const v = VERDICT[touchstone.verdict];
  const why = (touchstone.reasons || []).join('; ') || (touchstone.kinds || []).map((k) => KIND[k] || k).join(', ');
  return (
    <Tooltip title={why ? `Touchstone: ${why}` : 'Touchstone'}>
      <Chip size="small" label={`Touchstone: ${v.label.toLowerCase()}`}
        sx={{ height: 20, fontSize: '0.7rem', ...v.sx }} />
    </Tooltip>
  );
}

/** The run page's card. */
export default function TouchstoneCard({ touchstone }) {
  if (!touchstone || !VERDICT[touchstone.verdict]) return null;
  const v = VERDICT[touchstone.verdict];
  const metrics = METRICS.filter(([k]) => touchstone.metrics?.[k]);
  return (
    <Paper variant="outlined" sx={{ p: 2.5 }} component="section" aria-label="Touchstone">
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 1, flexWrap: 'wrap' }}>
        <Typography variant="subtitle1" component="h2" sx={{ fontWeight: 600 }}>Touchstone</Typography>
        <Chip size="small" label={v.label} sx={{ height: 22, ...v.sx }} />
        {(touchstone.kinds || []).map((k) => (
          <Chip key={k} size="small" label={KIND[k] || k} sx={{ height: 20, fontSize: '0.7rem', bgcolor: '#f4f4f5' }} />
        ))}
      </Box>
      {(touchstone.reasons || []).length > 0 && (
        <Box component="ul" sx={{ m: 0, mb: 1, pl: 2.5 }}>
          {touchstone.reasons.map((r) => <Typography key={r} component="li" variant="body2">{r}</Typography>)}
        </Box>
      )}
      {metrics.length > 0 && (
        <Box component="dl" sx={{ m: 0, display: 'grid', gridTemplateColumns: '1fr auto', columnGap: 2, rowGap: 0.5 }}>
          {metrics.map(([k, label]) => {
            const m = touchstone.metrics[k];
            return (
              <React.Fragment key={k}>
                <Typography component="dt" variant="body2" color="text.secondary">{label}</Typography>
                <Typography component="dd" variant="body2" sx={{ m: 0, textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>
                  {num(m.value)}{span(m)}
                  {m.held_out && <><br /><span style={{ color: '#71717a' }}>held out {num(m.held_out.value)}{span(m.held_out)}</span></>}
                </Typography>
              </React.Fragment>
            );
          })}
        </Box>
      )}
      {(touchstone.canaries_regressed || []).length > 0 && (
        <Typography variant="body2" sx={{ mt: 1 }}>
          Known-valid findings it missed: {touchstone.canaries_regressed.join(', ')}
        </Typography>
      )}
      {(touchstone.config_hash || touchstone.labels) && (
        <Typography variant="caption" color="text.secondary" component="p" sx={{ mt: 1 }}>
          {[touchstone.config_hash && `config ${String(touchstone.config_hash).slice(0, 12)}`,
            touchstone.labels && `${touchstone.labels.count ?? '?'} labels at ${String(touchstone.labels.commit || '').slice(0, 7)}`]
            .filter(Boolean).join(' · ')}
        </Typography>
      )}
    </Paper>
  );
}
