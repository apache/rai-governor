// Proposals: what workload runs suggest doing on GitHub, for a project's
// PMC to approve. See the API's routes_proposals.py.
import config from '../config';

const API_BASE_URL = config.api.baseUrl;

async function request(path, options = {}) {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...options,
    headers: { Accept: 'application/json', ...(options.body ? { 'Content-Type': 'application/json' } : {}) },
  });
  if (response.ok) return response.json();
  let detail = `Request failed: ${response.status}`;
  try {
    const data = await response.json();
    if (typeof data?.detail === 'string') detail = data.detail;
  } catch {
    // Not JSON: keep the status message.
  }
  const error = new Error(detail);
  error.status = response.status;
  throw error;
}

const send = (path, method, body) => request(path, { method, body: JSON.stringify(body) });

const proposalService = {
  // {open, decided, counts, canApprove}. run: only what that run proposed.
  // 404 for someone who may see neither the project's nor the run's.
  list(project, run) {
    return request(`/proposals?${new URLSearchParams({ project, ...(run ? { run } : {}) })}`);
  },
  // Posts them to GitHub. force: although the issue changed since the draft.
  apply(project, ids, force = false) {
    return send('/proposals/apply', 'POST', { project, ids, force });
  },
  dismiss(project, ids) {
    return send('/proposals/dismiss', 'POST', { project, ids });
  },
  later(project, ids) {
    return send('/proposals/later', 'POST', { project, ids });
  },
  restore(project, ids) {
    return send('/proposals/restore', 'POST', { project, ids });
  },
  edit(project, id, body) {
    return send(`/proposals/${encodeURIComponent(id)}`, 'PUT', { project, body });
  },
};

export default proposalService;
