// Publish a deployed agent as a workload, or change one (site admins, B11).
//
// For each input the agent takes, say who sets it: project members (with a
// label, a kind, a default and, for text, the form it must take), a site
// admin (a fixed value members never see), or nobody (the agent's own
// default). Then which projects may add it to their Workloads page.
//
// /workload-catalog/new?deployment=<name> and /workload-catalog/<id>.
import React, { useEffect, useMemo, useState } from 'react';
import { Link as RouterLink, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import {
  Alert,
  Box,
  Button,
  Checkbox,
  CircularProgress,
  FormControlLabel,
  Link,
  MenuItem,
  Paper,
  Radio,
  RadioGroup,
  Switch,
  TextField,
  Typography,
} from '@mui/material';
import LockOutlinedIcon from '@mui/icons-material/LockOutlined';
import workloadService from '../services/workloadService';
import SecretField from '../components/workloads/SecretField';
import {
  bodyFrom, humanize, isPostingRow, isSecretName, isSecretRow, newPostingRow, postingName, postingRepo, repositoriesText, rowsFor, savedText,
} from '../components/workloads/publishForm';

const ROLES = [
  { value: 'member', label: 'Members set it' },
  { value: 'fixed', label: 'A site admin fixes it' },
  { value: 'unused', label: 'Not used (the agent\'s default)' },
];
const KINDS = [
  { value: 'text', label: 'Text' },
  { value: 'repository', label: 'Repository (the project\'s own)' },
  { value: 'choice', label: 'Choice' },
];
const FIELD = { bgcolor: '#fff' };
const DARK = { bgcolor: '#18181b', textTransform: 'none', '&:hover': { bgcolor: '#27272a' } };

// A saved secret: that it is saved, and a way to put another in its place.
// The API never sends the value, so there is nothing here to show.
function SavedSecret({ row, onChange }) {
  if (!row.replacing) {
    return (
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap', minHeight: 40 }}>
        <LockOutlinedIcon fontSize="small" sx={{ color: '#52525b' }} />
        <Typography variant="body2">{savedText(row.saved)}. It can&apos;t be shown again.</Typography>
        <Button size="small" variant="outlined" sx={{ textTransform: 'none' }} aria-label={`Replace ${row.name}`}
          onClick={() => onChange({ ...row, replacing: true, value: '' })}>
          Replace
        </Button>
      </Box>
    );
  }
  return (
    <Box sx={{ display: 'flex', gap: 1, alignItems: 'center' }}>
      <SecretField label="New value" value={row.value} onChange={(value) => onChange({ ...row, value })} />
      <Button size="small" sx={{ textTransform: 'none', whiteSpace: 'nowrap', color: '#52525b' }}
        onClick={() => onChange({ ...row, replacing: false, value: '' })}>
        Keep the saved one
      </Button>
    </Box>
  );
}

function InputRow({ row, onChange }) {
  const set = (k) => (v) => onChange({ ...row, [k]: v });
  return (
    <Box sx={{ py: 2, borderTop: '1px solid #f4f4f5', display: 'grid', gridTemplateColumns: { xs: '1fr', md: '220px 1fr' }, gap: 2 }}>
      <Box>
        <Typography variant="body2" sx={{ fontFamily: 'monospace', fontWeight: 600 }}>{row.name}</Typography>
        <TextField select size="small" fullWidth value={row.role} onChange={(e) => set('role')(e.target.value)}
          sx={{ mt: 1, ...FIELD }} slotProps={{ htmlInput: { 'aria-label': `Who sets ${row.name}` } }}>
          {ROLES.map((r) => <MenuItem key={r.value} value={r.value}>{r.label}</MenuItem>)}
        </TextField>
      </Box>
      <Box>
        {row.role === 'member' && (
          <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' }, gap: 1.5 }}>
            <TextField size="small" label="Label" value={row.label} onChange={(e) => set('label')(e.target.value)} sx={FIELD} />
            <TextField select size="small" label="Kind" value={row.kind} onChange={(e) => set('kind')(e.target.value)} sx={FIELD}>
              {KINDS.map((k) => <MenuItem key={k.value} value={k.value}>{k.label}</MenuItem>)}
            </TextField>
            {row.kind === 'choice' && (
              <TextField size="small" label="Choices, comma-separated" value={row.choicesText}
                onChange={(e) => set('choicesText')(e.target.value)} sx={{ gridColumn: '1 / -1', ...FIELD }}
                helperText={row.choicesFrom ? 'Used only if the GitHub folder has never been readable' : undefined} />
            )}
            {row.kind === 'choice' && (
              <TextField size="small" label="Or list a public GitHub folder" value={row.choicesFrom} placeholder="owner/repo/folder@branch"
                onChange={(e) => set('choicesFrom')(e.target.value)} sx={FIELD} helperText="Follows the folder as it changes" />
            )}
            {row.kind === 'choice' && (
              <TextField size="small" label="Leave out names matching" value={row.excludeText} placeholder="setup-*, security-*"
                onChange={(e) => set('excludeText')(e.target.value)} sx={FIELD} helperText="Comma-separated; * matches anything" />
            )}
            <TextField size="small" label="Default" value={row.default} onChange={(e) => set('default')(e.target.value)}
              helperText={row.kind === 'repository' ? 'Blank: the first listed for the project' : ' '} sx={FIELD} />
            <TextField size="small" label="Help (shown under the field)" value={row.help} onChange={(e) => set('help')(e.target.value)} sx={FIELD} helperText=" " />
            {row.kind === 'text' && (
              <TextField size="small" label="Must match (regex, whole value)" value={row.pattern}
                onChange={(e) => set('pattern')(e.target.value)} sx={{ gridColumn: '1 / -1', ...FIELD }}
                helperText="Blank: letters, digits and . _ / + @ : = - only, no .. or //. Agents build URLs and config lines from it with your tokens."
                slotProps={{ input: { sx: { fontFamily: 'monospace' } } }} />
            )}
            <FormControlLabel control={<Checkbox size="small" checked={row.required} onChange={(e) => set('required')(e.target.checked)} />}
              label={<Typography variant="body2">Required</Typography>} />
          </Box>
        )}
        {row.role === 'fixed' && row.saved && <SavedSecret row={row} onChange={onChange} />}
        {row.role === 'fixed' && !row.saved && (isSecretRow(row)
          ? <SecretField label="Value (can't be shown again once saved)" value={row.value} onChange={set('value')} />
          : <TextField size="small" fullWidth label="Value (members see only that it's set)" value={row.value}
              onChange={(e) => set('value')(e.target.value)} sx={FIELD}
              helperText={row.json ? 'JSON: sent to the agent as a number, list or object, not text' : undefined} />)}
        {row.role === 'fixed' && !row.saved && !row.json && !isSecretName(row.name) && (
          <FormControlLabel sx={{ display: 'flex' }}
            control={<Checkbox size="small" checked={Boolean(row.secret)} onChange={(e) => set('secret')(e.target.checked)} />}
            label={<Typography variant="body2">Secret: hide it from everyone once saved</Typography>} />
        )}
        {row.role === 'fixed' && isSecretRow(row) && (
          <Typography variant="caption" sx={{ color: '#71717a' }}>Scrubbed from every run's log, result and error.</Typography>
        )}
        {row.role === 'unused' && (
          <Typography variant="body2" sx={{ color: '#71717a', pt: 1 }}>Not sent: the agent uses its own default.</Typography>
        )}
      </Box>
    </Box>
  );
}

// Whether its runs propose actions on GitHub. If so each project's PMC saves
// its own tokens to post with; a site admin can also save some here.
function PostingTokens({ rows, onChange, proposes, onProposes }) {
  const mine = rows.filter(isPostingRow);
  const put = (row, next) => onChange(rows.map((x) => (x === row ? next : x)));
  return (
    <Paper variant="outlined" sx={{ p: 3 }} component="section" aria-label="Posting to GitHub">
      <Typography variant="subtitle1" component="h2" sx={{ fontWeight: 600 }}>Posting to GitHub</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
        For an agent that proposes comments, labels and the like. Governor posts what a project&apos;s PMC approves. The agent is never given a token that can write.
      </Typography>
      <FormControlLabel control={<Checkbox size="small" checked={proposes || mine.length > 0} disabled={mine.length > 0} onChange={(e) => onProposes(e.target.checked)} />}
        label={<Typography variant="body2">Its runs propose actions on GitHub. Each project&apos;s PMC saves its own token on its Workloads page.</Typography>} />
      {(proposes || mine.length > 0) && (
        <Typography variant="body2" color="text.secondary" sx={{ my: 1 }}>
          You don&apos;t need to add any here. One you do add is used where the project has saved none.
        </Typography>
      )}
      {mine.map((row) => (
        <Box key={row.saved ? row.name : row.posting}
          sx={{ py: 1.5, borderTop: '1px solid #f4f4f5', display: 'grid', gridTemplateColumns: { xs: '1fr', md: '280px 1fr auto' }, gap: 1.5, alignItems: 'start' }}>
          {row.saved
            ? <Typography variant="body2" sx={{ fontFamily: 'monospace', fontWeight: 600, pt: 1.25, overflowWrap: 'anywhere' }}>{postingRepo(row) || 'Any other repository'}</Typography>
            : <TextField size="small" label="Repository" placeholder="apache/tooling-agents" value={postingRepo(row)} sx={FIELD}
                onChange={(e) => put(row, { ...row, name: postingName(e.target.value) })} helperText="Blank: any repository without its own token" />}
          {row.saved
            ? <SavedSecret row={row} onChange={(next) => put(row, next)} />
            : <SecretField label="GitHub token (can't be shown again once saved)" value={row.value} onChange={(value) => put(row, { ...row, value })} />}
          <Button size="small" sx={{ textTransform: 'none', color: '#b91c1c', mt: 0.5 }} aria-label={`Remove the token for ${postingRepo(row) || 'any other repository'}`}
            onClick={() => onChange(rows.filter((x) => x !== row))}>Remove</Button>
        </Box>
      ))}
      {(proposes || mine.length > 0) && (
        <Button size="small" variant="outlined" onClick={() => onChange([...rows, newPostingRow()])} sx={{ textTransform: 'none', mt: 1 }}>Add a token for a project</Button>
      )}
    </Paper>
  );
}

const EMPTY = {
  deployment: '', name: '', description: '', produces: '', typicalDuration: '', memoryNote: '', enabled: true,
  scope: 'some', projectsText: '', reposText: '', rows: [], addText: '', proposes: false,
};

export default function WorkloadEditorPage() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const [deployments, setDeployments] = useState(null);
  const [form, setForm] = useState(EMPTY);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let live = true;
    // The same page serves /new and every /:id, so start each from nothing:
    // never carry one workload's fixed values into another.
    setForm(EMPTY);
    setLoaded(false);
    setError(null);
    (async () => {
      try {
        const deps = await workloadService.deployments();
        if (!live) return;
        setDeployments(deps);
        if (id) {
          const all = await workloadService.catalog();
          const w = all.workloads.find((x) => x.id === id);
          if (!w) { setError('No such workload in the catalog.'); return; }
          const dep = deps.find((d) => d.friendlyName === w.deployment);
          setForm({
            deployment: w.deployment, name: w.name, description: w.description || '', produces: w.produces || '',
            typicalDuration: w.typicalDuration || '', memoryNote: w.memoryNote || '', enabled: w.enabled !== false,
            scope: (w.projects || []).includes('*') ? 'all' : 'some',
            projectsText: (w.projects || []).filter((p) => p !== '*').join(', '),
            reposText: repositoriesText(w.repositories),
            rows: rowsFor(Object.keys(dep?.inputSchema || {}), w),
            addText: w.everyPage ? '*' : '',
            proposes: Boolean(w.proposes),
          });
        } else {
          const chosen = params.get('deployment') || '';
          const dep = deps.find((d) => d.friendlyName === chosen);
          if (dep) {
            setForm({ ...EMPTY, deployment: dep.friendlyName, name: humanize(dep.friendlyName),
              description: dep.description || '', rows: rowsFor(Object.keys(dep.inputSchema || {})) });
          }
        }
        setLoaded(true);
      } catch (e) {
        if (live) setError(e.status === 403 ? 'Publishing workloads is for site administrators.' : e.message);
      }
    })();
    return () => { live = false; };
  }, [id, params]);

  const pickDeployment = (name) => {
    const dep = deployments.find((d) => d.friendlyName === name);
    setForm((f) => ({
      ...f, deployment: name, name: f.name || humanize(name), description: f.description || dep?.description || '',
      rows: rowsFor(Object.keys(dep?.inputSchema || {})),
    }));
  };

  const set = (k) => (v) => setForm((f) => ({ ...f, [k]: v }));
  const counts = useMemo(() => ({
    member: form.rows.filter((r) => r.role === 'member').length,
    fixed: form.rows.filter((r) => r.role === 'fixed' && !isPostingRow(r)).length,
  }), [form.rows]);

  const save = async (e) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const body = bodyFrom(form);
      if (id) await workloadService.update(id, body);
      else await workloadService.publish(body);
      navigate('/workload-catalog');
    } catch (err) {
      setError(err.message);
      setSaving(false);
    }
  };

  if (error && !loaded) return <Box sx={{ p: 4, maxWidth: 720, mx: 'auto' }}><Alert severity="error">{error}</Alert></Box>;
  if (!deployments) return <Box sx={{ display: 'flex', justifyContent: 'center', p: 6 }}><CircularProgress size={28} /></Box>;

  return (
    <Box component="form" onSubmit={save} sx={{ p: { xs: 2, md: 4 }, maxWidth: 1100, mx: 'auto', display: 'flex', flexDirection: 'column', gap: 2.5 }}>
      <Box component="nav" aria-label="Breadcrumb" sx={{ fontSize: 13, color: '#71717a', display: 'flex', gap: 1 }}>
        <Link component={RouterLink} to="/workload-catalog" sx={{ color: '#52525b' }}>Workload catalog</Link>
        <span aria-hidden>/</span><span>{id ? form.name || id : 'Publish a workload'}</span>
      </Box>
      <Box>
        <Typography variant="h5" component="h1" sx={{ fontWeight: 600 }}>{id ? `Change ${form.name || 'workload'}` : 'Publish a workload'}</Typography>
        <Typography variant="body2" color="text.secondary">
          A deployed agent, offered to projects. Their PMC adds it to their Workloads page; their members run it.
        </Typography>
      </Box>

      <Paper variant="outlined" sx={{ p: 3, display: 'grid', gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' }, gap: 2 }}>
        <TextField select size="small" label="Deployed agent" value={form.deployment} required
          onChange={(e) => pickDeployment(e.target.value)} sx={FIELD}
          helperText={form.deployment ? `Runs POST /rest/${form.deployment}` : 'Deploy an agent first to offer it here'}>
          {deployments.map((d) => <MenuItem key={d.friendlyName} value={d.friendlyName}>{d.friendlyName}</MenuItem>)}
        </TextField>
        <TextField size="small" label="Name" value={form.name} onChange={(e) => set('name')(e.target.value)} required sx={FIELD} helperText=" " />
        <TextField size="small" label="What it does" value={form.description} onChange={(e) => set('description')(e.target.value)}
          multiline minRows={2} sx={{ gridColumn: '1 / -1', ...FIELD }} />
        <TextField size="small" label="What it produces" value={form.produces} onChange={(e) => set('produces')(e.target.value)}
          placeholder="Reports in apache/tooling-runbooks" sx={FIELD} />
        <TextField size="small" label="Typical run" value={form.typicalDuration} onChange={(e) => set('typicalDuration')(e.target.value)}
          placeholder="5 to 7 hours at L3" sx={FIELD} />
        <TextField size="small" label="Memory note (shown on each run)" value={form.memoryNote}
          onChange={(e) => set('memoryNote')(e.target.value)} inputProps={{ maxLength: 200 }}
          placeholder="Findings go to the project's domain" sx={{ gridColumn: '1 / -1', ...FIELD }} />
      </Paper>

      {form.deployment && (
        <Paper variant="outlined" sx={{ p: 3 }} component="section" aria-label="Inputs">
          <Typography variant="subtitle1" component="h2" sx={{ fontWeight: 600 }}>Inputs</Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
            {counts.member} set by members, {counts.fixed} fixed by you. Members never see fixed values; runs record only their names. Passwords and tokens can't be shown again once saved, to site admins either.
          </Typography>
          {form.rows.every(isPostingRow) && <Typography variant="body2" color="text.secondary">This agent declares no inputs.</Typography>}
          {form.rows.map((r, n) => (isPostingRow(r) ? null : (
            <InputRow key={r.name} row={r} onChange={(next) => setForm((f) => ({ ...f, rows: f.rows.map((x, k) => (k === n ? next : x)) }))} />
          )))}
        </Paper>
      )}

      {form.deployment && <PostingTokens rows={form.rows} onChange={(rows) => set('rows')(rows)} proposes={form.proposes} onProposes={set('proposes')} />}

      <Paper variant="outlined" sx={{ p: 3, display: 'flex', flexDirection: 'column', gap: 2 }} component="section" aria-label="Who may use it">
        <Typography variant="subtitle1" component="h2" sx={{ fontWeight: 600 }}>Who may add it</Typography>
        <RadioGroup value={form.scope} onChange={(e) => set('scope')(e.target.value)}>
          <FormControlLabel value="all" control={<Radio size="small" />} label="Every project" />
          <FormControlLabel value="some" control={<Radio size="small" />} label="These projects" />
        </RadioGroup>
        {form.scope === 'some' && (
          <TextField size="small" label="Projects (LDAP names, comma-separated)" value={form.projectsText}
            onChange={(e) => set('projectsText')(e.target.value)} placeholder="tooling, whimsy" sx={FIELD} />
        )}
        <Box sx={{ display: 'flex', gap: 1, alignItems: 'flex-start', flexWrap: 'wrap' }}>
          <TextField size="small" label="Add to these projects' Workloads pages now (optional)" value={form.addText}
            onChange={(e) => set('addText')(e.target.value)} placeholder="tooling, or * for all" sx={{ flex: '1 1 360px', ...FIELD }}
            helperText="Saves their PMC adding it: their members can run it straight away. * is every project it's offered to, new ones too, until a PMC removes it." />
          {form.scope === 'some' && form.projectsText.trim() && (
            <Button size="small" sx={{ textTransform: 'none', mt: 0.5 }} onClick={() => set('addText')(form.projectsText)}>
              All of the above
            </Button>
          )}
        </Box>
        <TextField size="small" label="Repositories members may pick, per project (optional)" value={form.reposText}
          onChange={(e) => set('reposText')(e.target.value)} multiline minRows={3}
          placeholder={'tooling: apache/tooling-llmao, apache/tooling-agents\nwhimsy: apache/whimsy'}
          helperText="One line per project. A project with no line gets apache/<project> and apache/<project>-*, typed."
          slotProps={{ input: { sx: { fontFamily: 'monospace', fontSize: 13 } } }} sx={FIELD} />
        <FormControlLabel control={<Switch checked={form.enabled} onChange={(e) => set('enabled')(e.target.checked)} />}
          label="Enabled: projects can add and run it" />
      </Paper>

      {error && <Alert severity="error">{error}</Alert>}
      <Box sx={{ display: 'flex', gap: 1.5 }}>
        <Button type="submit" variant="contained" disabled={saving || !form.deployment} sx={DARK}>
          {saving ? <CircularProgress size={16} color="inherit" /> : id ? 'Save changes' : 'Publish to the catalog'}
        </Button>
        <Button component={RouterLink} to="/workload-catalog" sx={{ textTransform: 'none', color: '#52525b' }}>Cancel</Button>
      </Box>
    </Box>
  );
}
