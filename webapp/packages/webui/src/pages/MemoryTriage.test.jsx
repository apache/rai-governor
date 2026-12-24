// Triage on a run's findings (scans that remember).
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { Route, Routes } from 'react-router-dom';
import { renderWithRouter } from '../test/testUtils';
import MemoryPage from './MemoryPage';
import memoryService from '../services/memoryService';
import { category, unlocated } from '../components/memory/triageFormat';

vi.mock('../services/proposalService', () => ({ default: { list: vi.fn(() => Promise.reject(new Error('no'))) } }));
vi.mock('../services/memoryService', () => ({
  default: {
    guidanceRepos: vi.fn(() => Promise.resolve({ repos: [] })),
    domains: vi.fn(),
    search: vi.fn(),
    get: vi.fn(),
    history: vi.fn(),
    forRun: vi.fn(),
    undoBatch: vi.fn(),
    dispose: vi.fn(),
    disposeBatch: vi.fn(),
    acceptProposals: vi.fn(),
    rejectProposals: vi.fn(),
    digest: vi.fn(),
    acceptDigest: vi.fn(),
    reopen: vi.fn(),
    triage: vi.fn(),
    importDecisions: vi.fn(),
    later: vi.fn(),
  },
}));

const RUN = '3f2a9c1e-0000-4000-8000-000000000001';
const REPO = 'apache/tooling-trusted-releases';
const finding = (id, title, evidence, extra = {}) => ({
  id, title, type: 'fact', trust_tier: 'raw', author: 'agent:asvs_consolidate (model: q)', created: '2026-11-12',
  run: RUN, origin: `asvs:finding:${REPO}`, evidence, ...extra,
});
const F35 = finding('mem-t-035', 'PubSub URL not validated', {
  finding: { global_id: 'FINDING-035', severity: 'Low', file: 'atr/pubsub.py', commit: '99599ab' },
  matches: [{ relation: 'fixed', ref: '#1683', title: 'Require secure transport', confidence: 'high' }],
  patch: { status: 'false_positive', reason: '_configured() already rejects it' },
  suggested: { kind: 'fp_context', why: 'fixed in #1683', guidance: 'PubSub transport is enforced in atr/pubsub.py.' },
});
const F10 = finding('mem-t-010', 'No PAT expiry reminder', {
  finding: { global_id: 'FINDING-010', severity: 'Low' },
  matches: [{ relation: 'declined', ref: '#1657' }],
  patch: { status: 'skipped_not_planned' },
});
const F01 = finding('mem-t-001', 'OIDC nonce missing', {
  finding: { global_id: 'FINDING-001', severity: 'Medium', file: 'src/asfquart/generics.py' },
  patch: { status: 'unlocated' },
});
const DONE = finding('mem-t-006', 'mfa_enabled no-op', { finding: { global_id: 'FINDING-006' } }, {
  status: 'demoted', disposition: 'duplicate',
  decision: { kind: 'duplicate', why: 'same flag', by: 'human:asf:akm', duplicate_of: 'FINDING-005' },
});
const PROP = {
  id: 'mem-t-p1', title: 'PAT reminders were declined', summary: 'PAT reminders were declined', type: 'decision',
  trust_tier: 'raw', author: 'agent:asvs_match (model: q)', run: RUN, origin: `proposal:guidance:${REPO}`,
};

// What GET /memory/{domain}/triage returns for these entries: one page of
// a list, every list's count, and the repos.
let ALL = [];
const fakeTriage = (domain, { view = 'needs', repo, offset = 0, limit = 50 } = {}) => {
  const lists = { needs: [], suggested: [], later: [], proposals: [], decided: [], unlocated: [] };
  ALL.filter((h) => !repo || h.origin.endsWith(repo)).forEach((h) => {
    const c = category(h);
    if (c === 'needs' || c === 'suggested') {
      lists.needs.push(h);
      if (c === 'suggested') lists.suggested.push(h);
      if (unlocated(h)) lists.unlocated.push(h);
    } else if (c === 'later' || c === 'proposals' || c === 'decided') lists[c].push(h);
  });
  const chosen = lists[view];
  return Promise.resolve({
    hits: chosen.slice(offset, offset + limit), total: chosen.length,
    counts: Object.fromEntries(Object.entries(lists).map(([k, v]) => [k, v.length])),
    repos: [...new Set(ALL.map((h) => h.origin.split(':').pop()))].sort(),
  });
};

const page = (route) => renderWithRouter(
  <Routes><Route path="/memories/:domain" element={<MemoryPage />} /></Routes>,
  { route },
);

describe('Triage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    memoryService.guidanceRepos.mockResolvedValue({ repos: [] });
    memoryService.domains.mockResolvedValue({
      domains: [{ domain: 'tooling', kind: 'project', canWrite: true, canReview: true, entries: 5, raw: 5, due: 0, review: 5 }],
      you: { author: 'human:asf:akm', canWrite: true, canReview: true },
    });
    ALL = [F35, F10, F01, DONE, PROP];
    memoryService.triage.mockImplementation(fakeTriage);
    memoryService.get.mockImplementation((id) => Promise.resolve({ frontmatter: { id }, body: `body of ${id}` }));
    memoryService.forRun.mockResolvedValue({ run: { runId: RUN, visible: true, agentName: 'asvs_orchestrate', status: 'success' }, domains: [] });
    memoryService.digest.mockResolvedValue({ repo: REPO, current: null, draft: null, diff: null, pending: 3 });
    memoryService.history.mockResolvedValue({ versions: [], reviews: [] });
  });

  it('is the Findings page without a run, over the whole domain, with a repo to pick', async () => {
    ALL = [F35, F10, F01, { ...F01, id: 'mem-t-900', origin: 'asvs:finding:apache/other' }];
    page('/memories/tooling?tab=triage');
    expect(await screen.findByRole('heading', { level: 1, name: 'Findings · tooling' })).toBeInTheDocument();
    expect(await screen.findByRole('tab', { name: 'To decide · 4' })).toBeInTheDocument();
    expect(memoryService.triage).toHaveBeenCalledWith('tooling', expect.objectContaining({ view: 'needs', run: null }));
    // A digest version waiting to be accepted would show without picking a repo.
    await waitFor(() => expect(memoryService.digest).toHaveBeenCalledWith('tooling', REPO));
    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Repo' }));
    fireEvent.click(await screen.findByRole('option', { name: REPO }));
    await waitFor(() => expect(memoryService.triage).toHaveBeenLastCalledWith('tooling', expect.objectContaining({ repo: REPO, offset: 0 })));
  });

  it('pages a long list', async () => {
    ALL = Array.from({ length: 120 }, (_, i) => finding(`mem-t-${1000 + i}`, `Finding ${i}`, { finding: { global_id: `FINDING-${i}` } }));
    page('/memories/tooling?tab=triage');
    expect(await screen.findByText('1–50 of 120')).toBeInTheDocument();
    const list = () => screen.getByRole('generic', { name: 'Findings' });
    expect(within(list()).getByText('Finding 0')).toBeInTheDocument();
    expect(within(list()).queryByText('Finding 50')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(await screen.findByText('51–100 of 120')).toBeInTheDocument();
    expect(within(list()).getByText('Finding 50')).toBeInTheDocument();
    expect(within(list()).queryByText('Finding 0')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Previous' }));
    expect(await screen.findByText('1–50 of 120')).toBeInTheDocument();
  });

  it('selects a page, then the whole list, and sets them aside in Later', async () => {
    ALL = Array.from({ length: 120 }, (_, i) => finding(`mem-t-${1000 + i}`, `Finding ${i}`, { finding: { global_id: `FINDING-${i}` } }));
    page('/memories/tooling?tab=triage');
    expect(await screen.findByText('1–50 of 120')).toBeInTheDocument();
    // The first finding's body loads on its own; wait for it.
    expect(await screen.findByText('body of mem-t-1000')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select this page' }));
    expect(await screen.findByText('50 findings selected')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Select all 120 in this list' }));
    expect(await screen.findByText('120 findings selected')).toBeInTheDocument();
    expect(memoryService.triage).toHaveBeenCalledWith('tooling', expect.objectContaining({ view: 'needs', offset: 0, limit: 200 }));
    expect(screen.getByText('120 selected across pages')).toBeInTheDocument();
    // The batch form decides all of them too.
    expect(screen.getByRole('form', { name: 'Decide on 120 findings' })).toBeInTheDocument();

    memoryService.later.mockResolvedValue({ later: true, applied: ALL.map((h) => h.id), skipped: [] });
    fireEvent.click(screen.getByRole('button', { name: 'Later (120 findings)' }));
    await waitFor(() => expect(memoryService.later).toHaveBeenCalledWith(ALL.map((h) => h.id), true));
    expect(await screen.findByText('Put 120 in Later')).toBeInTheDocument();
    // With nothing selected the first finding shows again, loading its body.
    expect(await screen.findByText('body of mem-t-1000')).toBeInTheDocument();
    // Clearing the page clears what is on it.
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select this page' }));
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Clear this page' }));
    expect(screen.queryByText(/findings selected/)).not.toBeInTheDocument();
    expect(await screen.findByText('body of mem-t-1000')).toBeInTheDocument();
  });

  it('sets one finding aside, and brings one back from Later', async () => {
    ALL = [F35, finding('mem-t-020', 'Weak session id', { finding: { global_id: 'FINDING-020' } },
      { later: { by: 'human:asf:akm', at: '2026-12-02T18:00:00Z' } }), PROP];
    page(`/memories/tooling?run=${RUN}&tab=triage`);
    expect(await screen.findByRole('tab', { name: 'To decide · 1' })).toBeInTheDocument();
    memoryService.later.mockResolvedValue({ later: true, applied: ['mem-t-035'], skipped: [] });
    fireEvent.click(await screen.findByRole('button', { name: 'Later' }));
    await waitFor(() => expect(memoryService.later).toHaveBeenCalledWith(['mem-t-035'], true));

    fireEvent.click(screen.getByRole('tab', { name: 'Later · 1' }));
    await waitFor(() => expect(memoryService.triage).toHaveBeenLastCalledWith('tooling', expect.objectContaining({ view: 'later' })));
    expect(await screen.findByText('In Later since 2026-12-02, asf:akm')).toBeInTheDocument();
    // Still decidable from Later.
    expect(screen.getByRole('form', { name: 'Decide on this finding' })).toBeInTheDocument();
    memoryService.later.mockResolvedValue({ later: false, applied: ['mem-t-020'], skipped: [] });
    fireEvent.click(screen.getByRole('button', { name: 'Back to To decide' }));
    await waitFor(() => expect(memoryService.later).toHaveBeenCalledWith(['mem-t-020'], false));
    expect(await screen.findByText('Moved 1 back to To decide')).toBeInTheDocument();
    expect(await screen.findByText('body of mem-t-020')).toBeInTheDocument();
  });

  it('counts the findings by what they need and shows the pipeline\'s evidence', async () => {
    page(`/memories/tooling?run=${RUN}&tab=triage`);
    expect(await screen.findByRole('tab', { name: 'To decide · 3' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'With a suggestion · 1' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Proposed guidance · 1' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Decided · 1' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Files not found · 1' })).toBeInTheDocument();
    await waitFor(() => expect(memoryService.triage).toHaveBeenCalledWith('tooling', expect.objectContaining({ run: RUN, view: 'needs' })));
    const list = screen.getByRole('generic', { name: 'Findings' });
    expect(within(list).getByText('#1683 closed, fixed')).toBeInTheDocument();
    expect(within(list).getByText('Patch: disputed')).toBeInTheDocument();
    expect(within(list).getByText('Suggested: false positive, the scanner lacked context')).toBeInTheDocument();
    expect(within(list).getByText('#1657 closed, not planned')).toBeInTheDocument();
    // The digest says nothing here until a version waits to be accepted.
    await waitFor(() => expect(memoryService.digest).toHaveBeenCalledWith('tooling', REPO));
    expect(screen.queryByText(/Guidance digest/)).not.toBeInTheDocument();
  });

  it('a suggestion fills the form in, and nothing is decided until it is recorded', async () => {
    page(`/memories/tooling?run=${RUN}&tab=triage`);
    const form = await screen.findByRole('form', { name: 'Decide on this finding' });
    expect(within(form).getByText(/The scan suggests: false positive, the scanner lacked context\./)).toBeInTheDocument();
    expect(within(form).getByRole('button', { name: 'Not an issue' })).toHaveAttribute('aria-pressed', 'true');
    expect(within(form).getByRole('radio', { name: 'The scan got it wrong' })).toBeChecked();
    expect(within(form).getByLabelText(/^Why/)).toHaveValue('fixed in #1683');
    expect(within(form).getByRole('checkbox', { name: /Also give this to every later scan/ })).toBeChecked();
    fireEvent.click(within(form).getByRole('button', { name: 'More options' }));
    expect(within(form).getByLabelText(/^Guidance text/)).toHaveValue('PubSub transport is enforced in atr/pubsub.py.');
    expect(memoryService.dispose).not.toHaveBeenCalled();

    memoryService.dispose.mockResolvedValue({ batch: 'd-1', kind: 'fp_context', applied: ['mem-t-035'], skipped: [], guidance: ['mem-t-g1'] });
    fireEvent.click(within(form).getByRole('checkbox', { name: /Always use/ }));
    fireEvent.click(within(form).getByRole('button', { name: 'Record + guidance' }));
    await waitFor(() => expect(memoryService.dispose).toHaveBeenCalledWith('mem-t-035', {
      kind: 'fp_context', why: 'fixed in #1683', duplicateOf: undefined, filedAs: undefined,
      guidance: { text: 'PubSub transport is enforced in atr/pubsub.py.', scope: 'all', always: true },
      holdout: false,
    }));
    expect(await screen.findByText(/Recorded false positive, the scanner lacked context for 1 finding, and wrote 1 guidance entry/)).toBeInTheDocument();

    memoryService.undoBatch.mockResolvedValue({ batch: 'd-1', undone: ['mem-t-035'], skipped: [], withdrawn: ['mem-t-g1'] });
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    expect(await screen.findByText('Undid 1 and withdrew 1 guidance entry.')).toBeInTheDocument();
  });

  it('one disposition for several findings, with one guidance entry', async () => {
    page(`/memories/tooling?run=${RUN}&tab=triage`);
    await screen.findByRole('form', { name: 'Decide on this finding' });
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select: PubSub URL not validated' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select: OIDC nonce missing' }));
    const form = await screen.findByRole('form', { name: 'Decide on 2 findings' });
    fireEvent.click(within(form).getByRole('button', { name: 'Not an issue' }));
    fireEvent.click(within(form).getByRole('radio', { name: /It works as we intend/ }));
    // Guidance is optional: the button says whether it writes any.
    expect(within(form).getByRole('button', { name: 'Record for 2' })).toBeEnabled();
    fireEvent.click(within(form).getByRole('checkbox', { name: /Also give this to every later scan/ }));
    fireEvent.click(within(form).getByRole('button', { name: 'More options' }));
    fireEvent.change(within(form).getByLabelText(/one entry citing all 2/), { target: { value: 'Declined.' } });
    fireEvent.change(within(form).getByLabelText(/^Why/), { target: { value: 'the project declined these' } });
    memoryService.disposeBatch.mockResolvedValue({ batch: 'd-2', kind: 'by_design', applied: ['mem-t-035', 'mem-t-001'], skipped: [], guidance: ['g'] });
    fireEvent.click(within(form).getByRole('button', { name: 'Record for 2 + guidance' }));
    await waitFor(() => expect(memoryService.disposeBatch).toHaveBeenCalledWith(['mem-t-035', 'mem-t-001'],
      expect.objectContaining({ kind: 'by_design', why: 'the project declined these', guidance: { text: 'Declined.', scope: 'all', always: false } })));
  });

  it('says what each disposition does, and what holding out does', async () => {
    page(`/memories/tooling?run=${RUN}&tab=triage`);
    const form = await screen.findByRole('form', { name: 'Decide on this finding' });
    fireEvent.mouseOver(within(form).getByRole('button', { name: 'Valid' }));
    expect(await screen.findByRole('tooltip')).toHaveTextContent('later scans still report it until it is fixed');
    fireEvent.click(within(form).getByRole('button', { name: 'More options' }));
    fireEvent.mouseOver(within(form).getByText(/Hold out from scans/));
    await waitFor(() => expect(screen.getAllByRole('tooltip').some((t) => /Touchstone can see/.test(t.textContent))).toBe(true));
  });

  it('imports decisions from a file: preview, then record', async () => {
    const file = { decided_by: 'tn', dispositions: [{ finding: 'FINDING-035', kind: 'fp_wrong', why: 'not reachable' }] };
    memoryService.importDecisions
      .mockResolvedValueOnce({ applied: false, counts: { ready: 1 }, lines: [
        { line: 1, finding: 'FINDING-035', entry: 'mem-t-035', title: 'PubSub URL not validated', kind: 'fp_wrong', status: 'ready', matched_by: 'title' }] })
      .mockResolvedValueOnce({ applied: true, counts: { recorded: 1 }, lines: [
        { line: 1, finding: 'FINDING-035', entry: 'mem-t-035', title: 'PubSub URL not validated', kind: 'fp_wrong', status: 'recorded' }] });
    page(`/memories/tooling?run=${RUN}&tab=triage`);
    fireEvent.click(await screen.findByRole('button', { name: 'Import decisions from a file…' }));
    const panel = screen.getByRole('region', { name: 'Import decisions' });
    expect(within(panel).getByRole('button', { name: 'Record' })).toBeDisabled();
    fireEvent.change(within(panel).getByLabelText('Or paste the JSON'), { target: { value: JSON.stringify(file) } });
    fireEvent.click(within(panel).getByRole('button', { name: 'Preview' }));
    expect(await within(panel).findByText('will be recorded')).toBeInTheDocument();
    expect(within(panel).getByText(/matched by title/)).toBeInTheDocument();
    expect(memoryService.importDecisions).toHaveBeenLastCalledWith('tooling', RUN, file, false);
    const loads = memoryService.triage.mock.calls.length;
    fireEvent.click(within(panel).getByRole('button', { name: 'Record 1 decision' }));
    expect(await within(panel).findByText(/^Recorded\./)).toBeInTheDocument();
    expect(memoryService.importDecisions).toHaveBeenLastCalledWith('tooling', RUN, file, true);
    await waitFor(() => expect(memoryService.triage.mock.calls.length).toBeGreaterThan(loads));
  });

  it('shows an example decisions file, and copies it', async () => {
    const writeText = vi.fn(() => Promise.resolve());
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    page(`/memories/tooling?run=${RUN}&tab=triage`);
    fireEvent.click(await screen.findByRole('button', { name: 'Import decisions from a file…' }));
    const panel = screen.getByRole('region', { name: 'Import decisions' });
    fireEvent.click(within(panel).getByRole('button', { name: 'Show an example' }));
    const example = JSON.parse(within(panel).getByLabelText('Example decisions file').textContent);
    expect(example.dispositions.map((d) => d.kind).sort()).toEqual(['by_design', 'duplicate', 'fp_context', 'fp_wrong', 'valid']);
    expect(example.dispositions.every((d) => d.finding && d.title)).toBe(true);
    expect(within(panel).getByRole('link', { name: 'Full reference' })).toHaveAttribute('href', expect.stringContaining('docs/memory.md'));
    fireEvent.click(within(panel).getByRole('button', { name: 'Copy' }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(JSON.stringify(example, null, 2)));
    expect(await within(panel).findByRole('button', { name: 'Copied' })).toBeInTheDocument();
  });

  it('offers no import without a run: report ids need one', async () => {
    page('/memories/tooling?tab=triage');
    await screen.findByRole('tab', { name: 'To decide · 3' });
    expect(screen.queryByRole('button', { name: 'Import decisions from a file…' })).not.toBeInTheDocument();
  });

  it('records a disposition with no reason and no guidance', async () => {
    page(`/memories/tooling?run=${RUN}&tab=triage`);
    const form = await screen.findByRole('form', { name: 'Decide on this finding' });
    // Valid is one click, and doesn't carry the reason the scan gave for another choice.
    memoryService.dispose.mockResolvedValue({ batch: 'd-3', kind: 'valid', applied: ['mem-t-035'], skipped: [], guidance: [] });
    fireEvent.click(within(form).getByRole('button', { name: 'Valid' }));
    await waitFor(() => expect(memoryService.dispose).toHaveBeenCalledWith('mem-t-035',
      expect.objectContaining({ kind: 'valid', why: '', guidance: undefined })));
  });

  it('Not an issue is stored as one of the three kinds it folds', async () => {
    ALL = [F01];
    memoryService.dispose.mockResolvedValue({ batch: 'd-5', kind: 'fp_wrong', applied: ['mem-t-001'], skipped: [], guidance: [] });
    page(`/memories/tooling?run=${RUN}&tab=triage`);
    const form = await screen.findByRole('form', { name: 'Decide on this finding' });
    // Nothing to fill in until a choice needs it.
    expect(within(form).queryByRole('radio')).not.toBeInTheDocument();
    expect(within(form).queryByRole('button', { name: /^Record/ })).not.toBeInTheDocument();
    fireEvent.click(within(form).getByRole('button', { name: 'Not an issue' }));
    expect(within(form).getByRole('radio', { name: 'The scan got it wrong' })).toBeChecked();
    fireEvent.change(within(form).getByLabelText(/^Why/), { target: { value: 'checked upstream' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Record' }));
    await waitFor(() => expect(memoryService.dispose).toHaveBeenLastCalledWith('mem-t-001',
      expect.objectContaining({ kind: 'fp_wrong', why: 'checked upstream', guidance: undefined, holdout: false })));
  });

  it('the reason becomes the guidance when it is also given to later scans', async () => {
    ALL = [F01];
    memoryService.dispose.mockResolvedValue({ batch: 'd-6', kind: 'fp_context', applied: ['mem-t-001'], skipped: [], guidance: ['g'] });
    page(`/memories/tooling?run=${RUN}&tab=triage`);
    const form = await screen.findByRole('form', { name: 'Decide on this finding' });
    fireEvent.click(within(form).getByRole('button', { name: 'Not an issue' }));
    fireEvent.change(within(form).getByLabelText(/^Why/), { target: { value: 'nonce is checked by the IdP library' } });
    fireEvent.click(within(form).getByRole('checkbox', { name: /Also give this to every later scan/ }));
    fireEvent.click(within(form).getByRole('button', { name: 'Record + guidance' }));
    await waitFor(() => expect(memoryService.dispose).toHaveBeenLastCalledWith('mem-t-001', expect.objectContaining({
      kind: 'fp_context', why: 'nonce is checked by the IdP library',
      guidance: { text: 'nonce is checked by the IdP library', scope: 'all', always: false },
    })));
  });

  it('a duplicate names what it duplicates', async () => {
    ALL = [F01];
    memoryService.dispose.mockResolvedValue({ batch: 'd-7', kind: 'duplicate', applied: ['mem-t-001'], skipped: [], guidance: [] });
    page(`/memories/tooling?run=${RUN}&tab=triage`);
    const form = await screen.findByRole('form', { name: 'Decide on this finding' });
    fireEvent.click(within(form).getByRole('button', { name: 'Duplicate' }));
    expect(within(form).getByRole('button', { name: 'Record' })).toBeDisabled();
    fireEvent.change(within(form).getByLabelText(/^Duplicate of/), { target: { value: 'FINDING-005' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Record' }));
    await waitFor(() => expect(memoryService.dispose).toHaveBeenLastCalledWith('mem-t-001',
      expect.objectContaining({ kind: 'duplicate', duplicateOf: 'FINDING-005', guidance: undefined })));
  });

  it('shows only the lists that hold something, beside To decide and Decided', async () => {
    ALL = [F01];
    page(`/memories/tooling?run=${RUN}&tab=triage`);
    expect(await screen.findByRole('tab', { name: 'To decide · 1' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Decided · 0' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Files not found · 1' })).toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: /^Later/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: /^With a suggestion/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: /^Proposed guidance/ })).not.toBeInTheDocument();
    // One repo: nothing to pick.
    expect(screen.queryByRole('combobox', { name: 'Repo' })).not.toBeInTheDocument();
  });

  it('holds a decision out from scans: no guidance, and the decision says so', async () => {
    page(`/memories/tooling?run=${RUN}&tab=triage`);
    const form = await screen.findByRole('form', { name: 'Decide on this finding' });
    fireEvent.click(within(form).getByRole('radio', { name: /It works as we intend/ }));
    fireEvent.click(within(form).getByRole('button', { name: 'More options' }));
    expect(within(form).getByLabelText(/^Guidance text/)).toBeInTheDocument();
    fireEvent.click(within(form).getByRole('checkbox', { name: /^Hold out from scans/ }));
    expect(within(form).queryByLabelText(/^Guidance text/)).not.toBeInTheDocument();
    expect(within(form).queryByRole('checkbox', { name: /Also give this to every later scan/ })).not.toBeInTheDocument();
    memoryService.dispose.mockResolvedValue({ batch: 'd-4', kind: 'by_design', applied: ['mem-t-035'], skipped: [], guidance: [] });
    fireEvent.click(within(form).getByRole('button', { name: 'Record' }));
    await waitFor(() => expect(memoryService.dispose).toHaveBeenCalledWith('mem-t-035',
      expect.objectContaining({ kind: 'by_design', holdout: true, guidance: undefined })));
  });

  it('shows an earlier finding this run found again, and says so', async () => {
    const OLD = finding('mem-t-020', 'Session not rotated', { finding: { global_id: 'FINDING-020', severity: 'Low' } },
      { run: 'earlier-run', seen_in_runs: [RUN], status: 'demoted', disposition: 'fp_wrong',
        decision: { kind: 'fp_wrong', why: '', by: 'human:asf:akm' } });
    ALL = [F35, OLD];
    memoryService.forRun.mockResolvedValue({
      run: { runId: RUN, visible: true, agentName: 'asvs_orchestrate', status: 'success' },
      domains: [{ domain: 'tooling', entries: 1, seen: 1 }],
    });
    page(`/memories/tooling?run=${RUN}&tab=triage`);
    expect(await screen.findByText(/wrote 1 entry · found 1 earlier one again/)).toBeInTheDocument();
    fireEvent.click(await screen.findByRole('tab', { name: 'Decided · 1' }));
    const list = screen.getByRole('generic', { name: 'Findings' });
    expect(await within(list).findByText('Found again: first recorded by an earlier scan')).toBeInTheDocument();
  });

  it('a decided finding shows the decision, with no form', async () => {
    page(`/memories/tooling?run=${RUN}&tab=triage`);
    fireEvent.click(await screen.findByRole('tab', { name: 'Decided · 1' }));
    expect(await screen.findByText(/Decided: duplicate/, { selector: 'b' })).toBeInTheDocument();
    expect(screen.getByText(/duplicate of FINDING-005/)).toBeInTheDocument();
    expect(screen.queryByRole('form')).not.toBeInTheDocument();
  });

  it('a decided finding can be reopened, however old the decision', async () => {
    memoryService.reopen.mockResolvedValue({ reopened: 'mem-t-006', batch: 'r-1' });
    page(`/memories/tooling?run=${RUN}&tab=triage`);
    fireEvent.click(await screen.findByRole('tab', { name: 'Decided · 1' }));
    await screen.findByText(/Decided: duplicate/, { selector: 'b' });
    const calls = memoryService.triage.mock.calls.length;
    fireEvent.click(screen.getByRole('button', { name: 'Reopen' }));
    await waitFor(() => expect(memoryService.reopen).toHaveBeenCalledWith('mem-t-006'));
    await waitFor(() => expect(memoryService.triage.mock.calls.length).toBeGreaterThan(calls));
  });

  it('proposals are accepted as the person\'s guidance, or rejected with a reason', async () => {
    page(`/memories/tooling?run=${RUN}&tab=triage`);
    fireEvent.click(await screen.findByRole('tab', { name: 'Proposed guidance · 1' }));
    expect(await screen.findByText('body of mem-t-p1')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Reject…' }));
    expect(screen.getByRole('button', { name: 'Reject' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    memoryService.acceptProposals.mockResolvedValue({ batch: 'p-1', accepted: [{ proposal: 'mem-t-p1', guidance: 'g' }], skipped: [] });
    fireEvent.click(screen.getByRole('button', { name: 'Accept' }));
    await waitFor(() => expect(memoryService.acceptProposals).toHaveBeenCalledWith(['mem-t-p1'], { edits: {} }));
    expect(await screen.findByText('Accepted: written as your guidance')).toBeInTheDocument();
  });

  it('a draft rule lists the decisions it came from, and a wrong one can be reopened', async () => {
    const rule = '- Do not report double-encoding. [mem-t-006, mem-t-g1, mem-t-gone]';
    memoryService.digest.mockResolvedValue({
      repo: REPO, current: null, pending: 0,
      draft: { id: 'd2', body: `${rule}\n` }, diff: { added: [rule], removed: [], kept: [] },
      cites: { [rule]: ['mem-t-006', 'mem-t-g1', 'mem-t-gone'] },
      sources: {
        'mem-t-006': { id: 'mem-t-006', title: 'Redirect double-encoding', origin: `asvs:finding:${REPO}`,
          disposition: 'fp_context', why: null, decided_by: 'human:asf:akm' },
        'mem-t-g1': { id: 'mem-t-g1', title: 'Redirects', origin: `guidance:context:${REPO}`, type: 'decision', trust_tier: 'curated' },
      },
    });
    memoryService.reopen.mockResolvedValue({ reopened: 'mem-t-006' });
    page(`/memories/tooling?run=${RUN}&tab=triage`);
    fireEvent.click(await screen.findByRole('button', { name: '3 sources' }));
    const panel = screen.getByRole('region', { name: `Guidance digest for ${REPO}` });
    expect(within(panel).getByRole('link', { name: 'Redirect double-encoding' })).toBeInTheDocument();
    expect(within(panel).getByText(/no reason recorded/)).toBeInTheDocument();
    expect(within(panel).getByText(/guidance, curated/)).toBeInTheDocument();
    expect(within(panel).getByText(/not found here/)).toBeInTheDocument();
    const loads = memoryService.digest.mock.calls.length;
    fireEvent.click(within(panel).getByRole('button', { name: 'Reopen' }));
    await waitFor(() => expect(memoryService.reopen).toHaveBeenCalledWith('mem-t-006'));
    await waitFor(() => expect(memoryService.digest.mock.calls.length).toBeGreaterThan(loads));
  });

  it('a new digest version shows what it changes, and loads only once accepted', async () => {
    memoryService.digest.mockResolvedValue({
      repo: REPO, current: { id: 'd1', created: '2026-11-10T00:00:00Z' }, pending: 0,
      draft: { id: 'd2', body: '- A\n- C\n' }, diff: { added: ['- C'], removed: ['- B'], kept: ['- A'] },
    });
    page(`/memories/tooling?run=${RUN}&tab=triage`);
    expect(await screen.findByText('A new version is waiting: 1 added, 1 removed, 1 unchanged')).toBeInTheDocument();
    expect(screen.getByText('Added: C')).toBeInTheDocument();
    expect(screen.getByText('Removed: B')).toBeInTheDocument();
    memoryService.acceptDigest.mockResolvedValue({ accepted: 'd2' });
    fireEvent.click(screen.getByRole('button', { name: 'Accept this version' }));
    await waitFor(() => expect(memoryService.acceptDigest).toHaveBeenCalledWith('d2'));
  });
});
