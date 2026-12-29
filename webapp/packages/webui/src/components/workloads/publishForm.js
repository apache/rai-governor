// Turning a deployed agent's input schema into a workload's inputs, and back.
// Shared by the publish form and its tests.

const SECRET_RE = /token|secret|password|passwd|pwd|passphrase|key|pat\b|credential|auth/i;

export const isSecretName = (name) => SECRET_RE.test(name);

// A fixed row whose value is a secret: named like one, or marked. A number,
// list or object isn't (maxTokens: 5).
export const isSecretRow = (r) => !r.json && (Boolean(r.secret) || isSecretName(r.name));

// "Saved 23 Dec 2026 by akm": what is shown in place of a saved secret.
export function savedText(saved) {
  const at = saved?.at ? new Date(saved.at) : null;
  const when = at && !Number.isNaN(at.getTime())
    ? ` ${at.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })}` : '';
  const by = saved?.by ? ` by ${saved.by.replace(/^asf:/, '')}` : '';
  return `Saved${when}${by}`;
}

export function humanize(name) {
  const words = String(name || '').replace(/[_-]+/g, ' ').replace(/([a-z])([A-Z])/g, '$1 $2').trim();
  return words ? words[0].toUpperCase() + words.slice(1).toLowerCase() : '';
}

// The GitHub tokens that approved proposals are posted with: fixed inputs
// named "postingToken:owner/name", or "postingToken" for any repository
// without its own. No run is given them (the API's workload_service).
const POSTING = 'postingToken';
export const isPostingRow = (r) => r.name === POSTING || r.name.startsWith(`${POSTING}:`);
export const postingRepo = (r) => r.name.slice(POSTING.length + 1);
export const postingName = (repo) => (repo.trim() ? `${POSTING}:${repo.trim()}` : POSTING);
export const newPostingRow = () => ({ ...guessRow(postingName('')), role: 'fixed', secret: true, posting: Date.now() });

// A first guess at each input's role, for a new workload: secrets and
// where results go are the admin's; a source repository is the member's
// pick from the project's; the rest the admin decides.
export function guessRow(name) {
  const base = {
    name, label: humanize(name), kind: 'text', default: '', choicesText: '', choicesFrom: '', excludeText: '', pattern: '', help: '',
    required: false, value: '',
  };
  if (isSecretName(name) || /^output/i.test(name)) return { ...base, role: 'fixed' };
  if (/repo/i.test(name)) return { ...base, role: 'member', kind: 'repository', label: 'Repository', required: true };
  if (/^(commit|branch|ref)$/i.test(name)) {
    return { ...base, role: 'member', help: 'Blank: the latest on the default branch' };
  }
  return { ...base, role: 'unused' };
}

// Rows for the form: from a workload being edited, then any other inputs
// the deployed agent takes.
export function rowsFor(schemaKeys, workload) {
  const rows = [];
  const seen = new Set();
  for (const i of workload?.inputs || []) {
    rows.push({
      name: i.name, role: 'member', label: i.label, kind: i.kind || 'text', default: i.default ?? '',
      choicesText: (i.choices || []).join(', '), choicesFrom: i.choicesFrom ?? '',
      excludeText: (i.choicesExclude || []).join(', '), pattern: i.pattern ?? '', help: i.help ?? '',
      required: i.required !== false, value: '',
    });
    seen.add(i.name);
  }
  for (const [k, v] of Object.entries(workload?.fixedInputs || {})) {
    // A value that isn't a string (a number, a list, an object) is edited as
    // JSON and sent back as the same type: the agent gets 5, not "5".
    const json = typeof v !== 'string';
    rows.push({ ...guessRow(k), role: 'fixed', json, value: json ? JSON.stringify(v) : v });
    seen.add(k);
  }
  // Saved secrets: the API says that each is saved, never its value.
  for (const s of workload?.savedSecrets || []) {
    rows.push({ ...guessRow(s.name), role: 'fixed', secret: true, saved: s, replacing: false, value: '' });
    seen.add(s.name);
  }
  for (const k of schemaKeys) {
    if (!seen.has(k)) rows.push(workload ? { ...guessRow(k), role: 'unused' } : guessRow(k));
  }
  return rows;
}

const REPO_LINE = /^\s*([A-Za-z0-9][A-Za-z0-9-]*)\s*:\s*(.*)$/;

export function parseRepositories(text) {
  const out = {};
  for (const line of String(text || '').split('\n')) {
    const m = line.match(REPO_LINE);
    if (!m) continue;
    const repos = m[2].split(/[,\s]+/).map((r) => r.trim()).filter(Boolean);
    if (repos.length) out[m[1].toLowerCase()] = repos;
  }
  return out;
}

// Lines that say nothing parseRepositories can use: refused rather than
// dropped, or that project would quietly get the looser naming rule.
export function badRepositoryLines(text) {
  return String(text || '').split('\n').map((l) => l.trim())
    .filter((l) => l && !(REPO_LINE.test(l) && l.replace(REPO_LINE, '$2').trim()));
}

export function repositoriesText(repos) {
  return Object.entries(repos || {}).map(([p, list]) => `${p}: ${list.join(', ')}`).join('\n');
}

export function bodyFrom(form) {
  const inputs = form.rows.filter((r) => r.role === 'member').map((r) => {
    const i = { name: r.name, label: r.label || humanize(r.name), kind: r.kind, required: Boolean(r.required) };
    if (r.default) i.default = r.default;
    if (r.help) i.help = r.help;
    const list = (text) => (text || '').split(',').map((c) => c.trim()).filter(Boolean);
    if (r.kind === 'choice') i.choices = list(r.choicesText);
    if (r.kind === 'choice' && (r.choicesFrom || '').trim()) {
      i.choicesFrom = r.choicesFrom.trim();
      i.choicesExclude = list(r.excludeText);
    }
    if (r.kind === 'text' && r.pattern) i.pattern = r.pattern;
    return i;
  });
  const fixed = form.rows.filter((r) => r.role === 'fixed');
  const kept = (r) => Boolean(r.saved) && !r.replacing;
  const posting = fixed.filter(isPostingRow);
  for (const r of posting) {
    const repo = postingRepo(r);
    const where = repo || 'any other repository';
    if (repo && !/^[\w.-]+\/[\w.-]+$/.test(repo)) throw new Error(`Posting to GitHub: write the repository as owner/name, not "${repo}"`);
    if (posting.some((x) => x !== r && x.name.toLowerCase() === r.name.toLowerCase())) throw new Error(`Posting to GitHub: two tokens for ${where}`);
    if (!r.saved && !r.value.trim()) throw new Error(`Posting to GitHub: enter the token for ${where}, or remove it`);
  }
  const blank = fixed.find((r) => r.saved && r.replacing && !r.value);
  if (blank) throw new Error(`${blank.name}: enter the new value, or keep the saved one`);
  const fixedInputs = Object.fromEntries(fixed.filter((r) => !kept(r)).map((r) => {
    if (!r.json) return [r.name, r.value];
    try {
      return [r.name, JSON.parse(r.value)];
    } catch {
      throw new Error(`${r.name}: not valid JSON (it was stored as ${/^[[{]/.test(r.value.trim()) ? 'a list or object' : 'a number or true/false'})`);
    }
  }));
  const bad = badRepositoryLines(form.reposText);
  if (bad.length) throw new Error(`Repositories: can't read ${bad.map((l) => `"${l}"`).join(', ')}. Write "project: apache/repo, apache/repo".`);
  const names = (text) => (text || '').split(/[,\s]+/).map((p) => p.trim().toLowerCase()).filter(Boolean);
  const projects = form.scope === 'all' ? ['*'] : names(form.projectsText);
  // Projects whose Workloads pages get it now, as well as offering it;
  // "*" is all it is offered to.
  const addTo = names(form.addText);
  return {
    name: form.name.trim(),
    description: form.description.trim(),
    deployment: form.deployment,
    projects,
    addTo,
    inputs,
    fixedInputs,
    secretInputs: fixed.filter((r) => r.secret && !r.json && !kept(r)).map((r) => r.name),
    keepSecrets: fixed.filter(kept).map((r) => r.name),
    repositories: parseRepositories(form.reposText),
    produces: form.produces.trim() || null,
    memoryNote: (form.memoryNote || '').trim() || null,
    typicalDuration: form.typicalDuration.trim() || null,
    enabled: Boolean(form.enabled),
    proposes: Boolean(form.proposes) || posting.length > 0,
  };
}
