// A workload's schedules on a project's page: it runs every day, or every
// week on one day, at a time in UTC, as the project (schedule:<project>).
// Members see them; the project's PMC adds, changes, pauses and deletes them.
import React, { useCallback, useEffect, useState } from 'react';
import { Link as RouterLink } from 'react-router-dom';
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Link,
  MenuItem,
  TextField,
  Typography,
} from '@mui/material';
import workloadService from '../../services/workloadService';
import InputField from './InputField';
import { runPath, when } from './runFormat';
import { WEEKDAYS, cadenceText } from './cadence';

function inputsText(workload, inputs) {
  const set = workload.inputs.filter((i) => inputs?.[i.name]);
  if (!set.length) return 'The project\'s defaults';
  return set.map((i) => `${i.label}: ${inputs[i.name]}`).join(' · ');
}

function LastFiring({ last }) {
  if (!last) return <span>Not run yet</span>;
  const at = when(last.slot);
  if (last.outcome === 'started') {
    return (
      <span>
        Started {at}{' '}
        {last.runId && <Link component={RouterLink} to={runPath(last.runId)} sx={{ color: '#18181b', fontWeight: 500 }}>Open run</Link>}
      </span>
    );
  }
  return (
    <Box component="span" sx={{ color: last.outcome === 'failed' ? '#b91c1c' : '#a16207' }}>
      {last.outcome === 'failed' ? 'Failed' : 'Skipped'} {at}{last.detail ? `: ${last.detail}` : ''}
    </Box>
  );
}

const DARK = { bgcolor: '#18181b', textTransform: 'none', '&:hover': { bgcolor: '#27272a' } };

export function ScheduleDialog({ open, project, workload, schedule, onClose, onSaved }) {
  const [every, setEvery] = useState(schedule?.cadence.every || 'week');
  const [weekday, setWeekday] = useState(schedule?.cadence.weekday ?? 0);
  const [time, setTime] = useState(schedule?.cadence.time || '06:00');
  const [values, setValues] = useState(() => ({ ...(schedule?.inputs || {}) }));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const save = async () => {
    setBusy(true);
    setError(null);
    const body = {
      project,
      cadence: every === 'week' ? { every, weekday: Number(weekday), time } : { every, time },
      inputs: values,
      enabled: schedule ? schedule.enabled : true,
    };
    try {
      if (schedule) await workloadService.changeSchedule(workload.id, schedule.id, body);
      else await workloadService.addSchedule(workload.id, body);
      onSaved();
    } catch (e) {
      setError(e.message);
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth aria-labelledby="schedule-title">
      <DialogTitle id="schedule-title">{schedule ? 'Change the schedule' : `Schedule ${workload.name}`}</DialogTitle>
      <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 2, pt: '8px !important' }}>
        <Box sx={{ display: 'flex', gap: 1.5, flexWrap: 'wrap' }}>
          <TextField select size="small" label="Runs" value={every} onChange={(e) => setEvery(e.target.value)} sx={{ minWidth: 160 }}>
            <MenuItem value="day">Every day</MenuItem>
            <MenuItem value="week">Every week</MenuItem>
          </TextField>
          {every === 'week' && (
            <TextField select size="small" label="On" value={weekday} onChange={(e) => setWeekday(e.target.value)} sx={{ minWidth: 160 }}>
              {WEEKDAYS.map((d, i) => <MenuItem key={d} value={i}>{d}</MenuItem>)}
            </TextField>
          )}
          <TextField size="small" type="time" label="At (UTC)" value={time} onChange={(e) => setTime(e.target.value)}
            slotProps={{ inputLabel: { shrink: true }, htmlInput: { step: 60 } }} sx={{ minWidth: 140 }} />
        </Box>
        <Typography variant="body2" sx={{ color: '#3f3f46' }}>
          It runs as the project, <Box component="span" sx={{ fontFamily: 'monospace' }}>schedule:{project}</Box>, so {project}'s PMC sees its runs.
          A run is skipped while the last scheduled one is still going.
        </Typography>
        {workload.inputs.length > 0 && (
          <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' }, gap: 1.5 }}>
            {workload.inputs.map((i) => (
              <Box key={i.name} sx={{ gridColumn: i.kind === 'repository' ? '1 / -1' : 'auto' }}>
                <InputField input={i} value={values[i.name] ?? ''} blankLabel="The project's default"
                  onChange={(v) => setValues((cur) => ({ ...cur, [i.name]: v }))} />
              </Box>
            ))}
          </Box>
        )}
        {error && <Alert severity="error">{error}</Alert>}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} sx={{ textTransform: 'none', color: '#52525b' }}>Cancel</Button>
        <Button variant="contained" onClick={save} disabled={busy || !time} sx={DARK}
          startIcon={busy ? <CircularProgress size={14} color="inherit" /> : null}>
          {schedule ? 'Save' : 'Add the schedule'}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

export default function Schedules({ workload, project, canManage }) {
  const [list, setList] = useState(null);
  const [editing, setEditing] = useState(null);   // 'new' or a schedule
  const [error, setError] = useState(null);

  const load = useCallback(() => {
    workloadService.schedules(workload.id, project).then(
      (out) => setList(out.schedules || []),
      (e) => setError(e.message),
    );
  }, [workload.id, project]);
  useEffect(() => { load(); }, [load]);

  const act = async (fn) => {
    setError(null);
    try {
      await fn();
      load();
    } catch (e) {
      setError(e.message);
    }
  };
  const pause = (s) => act(() => workloadService.changeSchedule(workload.id, s.id,
    { project, cadence: s.cadence, inputs: s.inputs, enabled: !s.enabled }));
  const remove = (s) => act(() => workloadService.deleteSchedule(workload.id, s.id, project));

  if (list === null && !error) return null;
  if (!canManage && !list?.length) return null;

  return (
    <Box sx={{ px: 3, pt: 1.5, pb: 1, borderBottom: '1px solid #f4f4f5' }}>
      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', pb: 0.5 }}>
        <Typography variant="overline" component="h3" sx={{ color: '#52525b', fontWeight: 600 }}>Schedules</Typography>
        {canManage && (
          <Link component="button" type="button" variant="body2" onClick={() => setEditing('new')} sx={{ color: '#18181b' }}>
            Add a schedule
          </Link>
        )}
      </Box>
      {error && <Alert severity="error" sx={{ mb: 1 }}>{error}</Alert>}
      {list?.length === 0 && (
        <Typography variant="body2" sx={{ color: '#71717a', pb: 1 }}>
          Not scheduled. Add a schedule to run it every day or every week.
        </Typography>
      )}
      <Box component="ul" sx={{ listStyle: 'none', m: 0, p: 0 }}>
        {list?.map((s) => (
          <Box component="li" key={s.id} aria-label={cadenceText(s.cadence)}
            sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'baseline', columnGap: 2, rowGap: 0.5, py: 1, borderTop: '1px solid #f4f4f5', fontSize: 14 }}>
            <Typography variant="body2" sx={{ fontWeight: 500, color: s.enabled ? '#18181b' : '#71717a' }}>
              {cadenceText(s.cadence)}{s.enabled ? '' : ' · paused'}
            </Typography>
            <Typography variant="body2" sx={{ color: '#52525b' }}>{inputsText(workload, s.inputs)}</Typography>
            {s.enabled && <Typography variant="body2" sx={{ color: '#52525b' }}>Next: {when(s.nextRunAt)}</Typography>}
            <Typography variant="body2" sx={{ color: '#52525b' }}>Last: <LastFiring last={s.last} /></Typography>
            <Typography variant="caption" sx={{ color: '#71717a' }}>Set by {s.createdBy}</Typography>
            {canManage && (
              <Box sx={{ display: 'flex', gap: 1.5, ml: 'auto' }}>
                <Link component="button" type="button" variant="body2" onClick={() => setEditing(s)} sx={{ color: '#18181b' }}>Change</Link>
                <Link component="button" type="button" variant="body2" onClick={() => pause(s)} sx={{ color: '#18181b' }}>
                  {s.enabled ? 'Pause' : 'Resume'}
                </Link>
                <Link component="button" type="button" variant="body2" onClick={() => remove(s)} sx={{ color: '#b91c1c' }}>Delete</Link>
              </Box>
            )}
          </Box>
        ))}
      </Box>
      {editing && (
        <ScheduleDialog open project={project} workload={workload}
          schedule={editing === 'new' ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={() => { setEditing(null); load(); }} />
      )}
    </Box>
  );
}
