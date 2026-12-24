// What a project's PMC does to its Workloads page: add a workload from the
// catalog, set the project's defaults for it, or take it off the page.
import React, { useMemo, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  MenuItem,
  TextField,
  Typography,
} from '@mui/material';
import workloadService from '../../services/workloadService';
import InputField from './InputField';
import SecretField from './SecretField';
import { savedText } from './publishForm';

function DefaultsFields({ inputs, values, setValues }) {
  if (!inputs.length) return null;
  return (
    <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' }, gap: 1.5 }}>
      {inputs.map((i) => {
        // What a blank leaves: the workload's own default (i.default may
        // already be this project's), or for a repository the first offered.
        const fallback = i.workloadDefault || (i.kind === 'repository' ? i.choices?.[0] : '');
        return (
          <Box key={i.name} sx={{ gridColumn: i.kind === 'repository' ? '1 / -1' : 'auto' }}>
            <InputField
              input={i} value={values[i.name] ?? ''}
              onChange={(v) => setValues((cur) => ({ ...cur, [i.name]: v }))}
              blankLabel={fallback ? `The workload's: ${fallback}` : 'No default'}
              helperText={i.kind === 'repository' ? 'What members see first. They can pick another of the project\'s.' : ' '}
            />
          </Box>
        );
      })}
    </Box>
  );
}

const DARK = { bgcolor: '#18181b', textTransform: 'none', '&:hover': { bgcolor: '#27272a' } };

export function AddWorkloadDialog({ open, project, available, onClose, onAdded }) {
  const [id, setId] = useState(available[0]?.id || '');
  const [values, setValues] = useState({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const chosen = useMemo(() => available.find((a) => a.id === id), [available, id]);

  const add = async () => {
    setBusy(true);
    setError(null);
    try {
      await workloadService.add(id, project, values);
      onAdded();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth aria-labelledby="add-workload-title">
      <DialogTitle id="add-workload-title">Add a workload to {project}</DialogTitle>
      <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 2, pt: '8px !important' }}>
        <TextField select size="small" label="Workload" value={id} onChange={(e) => { setId(e.target.value); setValues({}); }}>
          {available.map((a) => <MenuItem key={a.id} value={a.id}>{a.name}</MenuItem>)}
        </TextField>
        {chosen && (
          <>
            <Box>
              <Typography variant="body2" sx={{ color: '#3f3f46' }}>{chosen.description}</Typography>
              <Typography variant="caption" sx={{ color: '#71717a', display: 'block', mt: 0.5 }}>
                {[chosen.produces, chosen.typicalDuration && `Typical run: ${chosen.typicalDuration}`,
                  chosen.fixedInputNames?.length && `Set by a site admin: ${chosen.fixedInputNames.join(', ')}`].filter(Boolean).join(' · ')}
              </Typography>
            </Box>
            <Box>
              <Typography variant="subtitle2" sx={{ mb: 1 }}>{project}'s defaults (optional)</Typography>
              <DefaultsFields inputs={chosen.inputs} values={values} setValues={setValues} />
            </Box>
            <Typography variant="caption" sx={{ color: '#71717a' }}>
              Every member of {project} will see it on the Workloads page and can run it.
            </Typography>
          </>
        )}
        {error && <Alert severity="error">{error}</Alert>}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} sx={{ textTransform: 'none', color: '#52525b' }}>Cancel</Button>
        <Button variant="contained" onClick={add} disabled={!chosen || busy} sx={DARK}>
          {busy ? <CircularProgress size={16} color="inherit" /> : `Add to ${project}`}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

export function DefaultsDialog({ open, project, workload, onClose, onSaved }) {
  const [values, setValues] = useState(() => ({ ...(workload.projectDefaults || {}) }));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      await workloadService.setDefaults(workload.id, project, values);
      onSaved();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth aria-labelledby="defaults-title">
      <DialogTitle id="defaults-title">{workload.name}: {project}'s defaults</DialogTitle>
      <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 2, pt: '8px !important' }}>
        <DefaultsFields inputs={workload.inputs} values={values} setValues={setValues} />
        <Typography variant="caption" sx={{ color: '#71717a' }}>Members can still change any of these when they run it.</Typography>
        {error && <Alert severity="error">{error}</Alert>}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} sx={{ textTransform: 'none', color: '#52525b' }}>Cancel</Button>
        <Button variant="contained" onClick={save} disabled={busy} sx={DARK}>
          {busy ? <CircularProgress size={16} color="inherit" /> : 'Save defaults'}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

// The project's own GitHub tokens, one a repository: what Governor posts the
// PMC's approved proposals with. A saved one can be replaced or removed.
export function PostingDialog({ open, project, workload, onClose }) {
  const repos = workload.inputs.find((i) => i.kind === 'repository')?.choices || [];
  const [saved, setSaved] = useState(workload.postingTokens || []);
  const [repository, setRepository] = useState(repos[0] || `apache/${project}`);
  const [token, setToken] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const send = async (request) => {
    setBusy(true);
    setError(null);
    try {
      setSaved((await request()).postingTokens);
      return true;
    } catch (e) {
      setError(e.message);
      return false;
    } finally {
      setBusy(false);
    }
  };
  const save = async (e) => {
    e.preventDefault();
    if (await send(() => workloadService.savePostingToken(workload.id, project, repository.trim(), token))) setToken('');
  };
  const replaces = saved.some((t) => t.repository.toLowerCase() === repository.trim().toLowerCase());

  return (
    <Dialog open={open} onClose={() => onClose()} maxWidth="sm" fullWidth aria-labelledby="posting-title">
      <DialogTitle id="posting-title">{workload.name}: posting to GitHub</DialogTitle>
      <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 2, pt: '8px !important' }}>
        <Typography variant="body2">
          What {project}&apos;s PMC approves is posted with these tokens, as the GitHub account each belongs to. Runs are never given them.
        </Typography>
        {saved.map((t) => (
          <Box key={t.repository} sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap', borderBottom: '1px solid #f4f4f5', pb: 1 }}>
            <Typography variant="body2" sx={{ fontFamily: 'monospace', fontWeight: 600, overflowWrap: 'anywhere' }}>{t.repository}</Typography>
            <Typography variant="body2" sx={{ color: '#52525b' }}>{savedText(t)}</Typography>
            <Button size="small" disabled={busy} aria-label={`Remove the token for ${t.repository}`} sx={{ textTransform: 'none', color: '#b91c1c', ml: 'auto' }}
              onClick={() => send(() => workloadService.removePostingToken(workload.id, project, t.repository))}>Remove</Button>
          </Box>
        ))}
        <Box component="form" onSubmit={save} sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
          <TextField size="small" label="Repository" value={repository} onChange={(e) => setRepository(e.target.value)} select={repos.length > 0}>
            {repos.length > 0 ? repos.map((r) => <MenuItem key={r} value={r}>{r}</MenuItem>) : undefined}
          </TextField>
          <SecretField label="GitHub token" value={token} onChange={setToken} />
          <Typography variant="caption" sx={{ color: '#52525b' }}>
            Use a fine-grained token for this one repository, with read and write access to issues and pull requests and nothing else. It can&apos;t be shown again once saved.
          </Typography>
          <Button type="submit" variant="contained" disabled={busy || !repository.trim() || !token.trim()} sx={{ ...DARK, alignSelf: 'flex-start' }}>
            {busy ? <CircularProgress size={16} color="inherit" /> : replaces ? 'Replace the saved token' : 'Save token'}
          </Button>
        </Box>
        {error && <Alert severity="error">{error}</Alert>}
      </DialogContent>
      <DialogActions>
        <Button onClick={() => onClose()} sx={{ textTransform: 'none', color: '#52525b' }}>Done</Button>
      </DialogActions>
    </Dialog>
  );
}

export function RemoveDialog({ open, project, workload, onClose, onRemoved }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const remove = async () => {
    setBusy(true);
    setError(null);
    try {
      await workloadService.remove(workload.id, project);
      onRemoved();
    } catch (e) {
      setError(e.message);
      setBusy(false);
    }
  };
  return (
    <Dialog open={open} onClose={onClose} aria-labelledby="remove-title">
      <DialogTitle id="remove-title">Take {workload.name} off {project}'s page?</DialogTitle>
      <DialogContent>
        <Typography variant="body2">
          Members won't see it or run it, and its schedules{workload.postingTokens?.length ? ' and GitHub tokens' : ''} are deleted. Its runs, their results and the memory they wrote stay. You can add it back from the catalog.
        </Typography>
        {error && <Alert severity="error" sx={{ mt: 2 }}>{error}</Alert>}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} sx={{ textTransform: 'none', color: '#52525b' }}>Cancel</Button>
        <Button variant="contained" color="error" onClick={remove} disabled={busy} sx={{ textTransform: 'none' }}>Take it off</Button>
      </DialogActions>
    </Dialog>
  );
}
