// The run page keeps what it shows while it reloads the run for its final
// status. It used to clear itself when the stream reported the end (which a
// finished run's stream does straight away), so every run page showed, went
// blank and showed again.
import React, { useEffect, useState } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { Route, Routes } from 'react-router-dom';
import { renderWithRouter } from '../test/testUtils';
import RunPage from './RunPage';
import RunDiscussRedirect from './RunDiscussRedirect';
import { AuthContext } from '../contexts/AuthContextValue';
import workloadService from '../services/workloadService';
import memoryService from '../services/memoryService';
import proposalService from '../services/proposalService';

vi.mock('../services/workloadService', () => ({
  default: { getRun: vi.fn(), list: vi.fn(() => Promise.resolve({ workloads: [] })), stopRun: vi.fn() },
}));
vi.mock('../services/chatService', () => ({ default: { getProviders: vi.fn(() => Promise.resolve({})) } }));
vi.mock('../services/proposalService', () => ({ default: { list: vi.fn(() => Promise.reject(new Error('no'))) } }));
vi.mock('../services/memoryService', () => ({
  default: {
    isEnabled: vi.fn(() => Promise.resolve(false)), forRun: vi.fn(), triage: vi.fn(), get: vi.fn(), digest: vi.fn(),
    runFindings: vi.fn(() => Promise.reject(new Error('no'))),
    dispose: vi.fn(), later: vi.fn(),
  },
}));
// The stream reports the run's end a moment after the page loads (unless
// fakeStream.ends is false).
const fakeStream = { ends: true };
function useFakeRun() {
  const [final, setFinal] = useState(null);
  useEffect(() => {
    if (!fakeStream.ends) return undefined;
    const t = setTimeout(() => setFinal({ type: 'final', status: 'success' }), 20);
    return () => clearTimeout(t);
  }, []);
  return { events: [], status: final ? 'success' : 'running', final, reconnect: () => {} };
}
vi.mock('../hooks/useRun', () => ({ default: useFakeRun }));

const RUN = {
  runId: 'f6c9b9a0-0000-4000-8000-000000000001', project: 'tooling', agentName: 'asvs_orchestrate',
  status: 'success', userId: 'asf:akm', startedAt: '2026-11-17T03:00:00', completedAt: '2026-11-17T05:00:00',
  inputDict: { sourceRepo: 'apache/rai-governor', commit: 'abc1234' },
};

describe('RunPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.useRealTimers();
    fakeStream.ends = true;
    workloadService.getRun.mockResolvedValue(RUN);
  });

  it('keeps the page while it reloads the run at its end', async () => {
    renderWithRouter(<Routes><Route path="/run/:runId" element={<RunPage />} /></Routes>,
      { route: `/run/${RUN.runId}` });
    const heading = await screen.findByRole('heading', { level: 1 });
    await waitFor(() => expect(workloadService.getRun).toHaveBeenCalledTimes(2));
    await new Promise((r) => setTimeout(r, 30));
    // The same element: the page was never swapped for the spinner.
    expect(heading.isConnected).toBe(true);
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
  });

  it('shows Touchstone\'s evaluation when the run returned one', async () => {
    workloadService.getRun.mockResolvedValue({ ...RUN, result: { touchstone: { verdict: 'out_of_bounds', reasons: ['3 sections skipped'] } } });
    renderWithRouter(<Routes><Route path="/run/:runId" element={<RunPage />} /></Routes>,
      { route: `/run/${RUN.runId}` });
    const card = await screen.findByRole('region', { name: 'Touchstone' });
    expect(card).toHaveTextContent('Out of bounds');
    expect(card).toHaveTextContent('3 sections skipped');
  });

  it('shows a queued run\'s place, lets it be stopped, and notices when it starts', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    fakeStream.ends = false;
    const queued = { ...RUN, status: 'queued', queueAhead: 2, completedAt: null };
    workloadService.getRun.mockResolvedValueOnce(queued).mockResolvedValue({ ...queued, status: 'running', queueAhead: undefined });
    renderWithRouter(<Routes><Route path="/run/:runId" element={<RunPage />} /></Routes>,
      { route: `/run/${RUN.runId}` });
    expect(await screen.findByText('Queued — 2 ahead of you')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Stop' })).toBeInTheDocument();
    // The poll's state updates land inside act, as React expects in tests.
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(await screen.findByText('Running for')).toBeInTheDocument();
    expect(screen.queryByText(/Queued/)).not.toBeInTheDocument();
    vi.useRealTimers();
  });

  it('shows the report first, as text to read, and the rest under Details', async () => {
    workloadService.getRun.mockResolvedValue({
      ...RUN, agentId: 'a1', opsLog: [{ op: 'set', namespace: 'files:x', key: 'k' }],
      result: { outputText: '# Audit\n\nFound **2** things.\n\n- one\n- two', extra: { n: 2 } },
    });
    renderWithRouter(
      <AuthContext.Provider value={{ user: { canAuthor: true } }}>
        <Routes><Route path="/run/:runId" element={<RunPage />} /></Routes>
      </AuthContext.Provider>,
      { route: `/run/${RUN.runId}` });
    expect(await screen.findByRole('tab', { name: 'Report', selected: true })).toBeInTheDocument();
    const report = screen.getByRole('region', { name: 'Report' });
    expect(within(report).getByRole('heading', { name: 'Audit' })).toBeInTheDocument();
    expect(within(report).getAllByRole('listitem')).toHaveLength(2);
    // A finished run's log, inputs and raw result are a tab away.
    expect(screen.queryByRole('region', { name: 'Progress log' })).toBeNull();
    expect(screen.queryByText('sourceRepo')).toBeNull();
    expect(screen.getByRole('link', { name: 'Open in sandbox' })).toHaveAttribute('href', `/agent/a1/runs/${RUN.runId}`);
    await act(async () => { fireEvent.click(screen.getByRole('tab', { name: 'Details' })); });
    expect(screen.getByRole('region', { name: 'Progress log' })).toBeInTheDocument();
    expect(within(screen.getByRole('region', { name: 'Inputs' })).getByText('apache/rai-governor')).toBeInTheDocument();
    expect(within(screen.getByRole('region', { name: 'Result' })).getByText(/"extra"/)).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Trace' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Data operations' })).toHaveTextContent('Data store (1)');
  });

  it('says so when a finished run returned nothing to read', async () => {
    workloadService.getRun.mockResolvedValue({ ...RUN, result: { count: 3 } });
    renderWithRouter(<Routes><Route path="/run/:runId" element={<RunPage />} /></Routes>, { route: `/run/${RUN.runId}` });
    expect(await screen.findByText(/This run returned no report to read\. What it returned is under Details\./)).toBeInTheDocument();
  });

  it('opens the tabs old links name', async () => {
    renderWithRouter(<Routes><Route path="/run/:runId" element={<RunPage />} /></Routes>, { route: `/run/${RUN.runId}?tab=trace` });
    expect(await screen.findByRole('tab', { name: 'Details', selected: true })).toBeInTheDocument();
  });

  it('shows the run\'s findings on the page, to decide there', async () => {
    memoryService.isEnabled.mockResolvedValue(true);
    memoryService.forRun.mockResolvedValue({
      run: { runId: RUN.runId, visible: true },
      domains: [{ domain: 'tooling', entries: 4, live: 4, by_type: { fact: 1, convention: 3 }, canReview: true }],
    });
    const hit = {
      id: 'mem-t-001', title: 'OIDC nonce missing', type: 'fact', trust_tier: 'raw', run: RUN.runId,
      origin: 'asvs:finding:apache/rai-governor', evidence: { finding: { global_id: 'FINDING-001', severity: 'Medium' } },
    };
    memoryService.triage.mockResolvedValue({ hits: [hit], total: 1, counts: { needs: 1 }, repos: ['apache/rai-governor'] });
    memoryService.get.mockResolvedValue({ body: 'The nonce is never checked.' });
    memoryService.digest.mockResolvedValue({ current: null, draft: null, pending: 0 });
    memoryService.dispose.mockResolvedValue({ batch: 'd-1', kind: 'valid', applied: ['mem-t-001'], skipped: [], guidance: [] });
    renderWithRouter(<Routes><Route path="/run/:runId" element={<RunPage />} /></Routes>, { route: `/run/${RUN.runId}` });
    const findings = await screen.findByRole('region', { name: 'Findings' });
    expect(memoryService.triage).toHaveBeenCalledWith('tooling', expect.objectContaining({ run: RUN.runId, view: 'needs' }));
    expect(await within(findings).findByText('The nonce is never checked.')).toBeInTheDocument();
    // What else the run kept is one line, not work.
    expect(within(findings).getByText(/The run also kept 3 notes for later runs to use\./)).toBeInTheDocument();
    expect(screen.queryByText(/Memories from this run/)).toBeNull();
    fireEvent.click(within(findings).getByRole('button', { name: 'Valid' }));
    await waitFor(() => expect(memoryService.dispose).toHaveBeenCalledWith('mem-t-001', expect.objectContaining({ kind: 'valid' })));
    memoryService.isEnabled.mockResolvedValue(false);
  });

  it('shows a committer what their own run found, to read and not to decide', async () => {
    memoryService.isEnabled.mockResolvedValue(true);
    // They read none of the project's memory.
    memoryService.forRun.mockResolvedValue({ run: { runId: RUN.runId, visible: true }, domains: [] });
    memoryService.runFindings.mockResolvedValue({
      run: RUN.runId, project: 'tooling', counts: { needs: 1, later: 0, decided: 1 },
      findings: [
        { finding: 'FINDING-001', title: 'OIDC nonce missing', severity: 'Medium', file: 'src/a.py', decision: null, later: false },
        { finding: 'FINDING-002', title: 'Open redirect', severity: 'Low', file: null, decision: 'by_design', later: false },
      ],
    });
    renderWithRouter(<Routes><Route path="/run/:runId" element={<RunPage />} /></Routes>, { route: `/run/${RUN.runId}` });
    const findings = await screen.findByRole('region', { name: 'Findings' });
    expect(memoryService.runFindings).toHaveBeenCalledWith(RUN.runId);
    expect(within(findings).getByText('OIDC nonce missing')).toBeInTheDocument();
    expect(within(findings).getByText('Not decided yet')).toBeInTheDocument();
    expect(within(findings).getByText('Decided: by design')).toBeInTheDocument();
    expect(within(findings).getByText(/tooling's PMC decides on each/)).toBeInTheDocument();
    expect(within(findings).queryByRole('button')).toBeNull();
    expect(memoryService.triage).not.toHaveBeenCalled();
    memoryService.isEnabled.mockResolvedValue(false);
    memoryService.runFindings.mockRejectedValue(new Error('no'));
  });

  it('shows what the run proposes between its report and its findings', async () => {
    proposalService.list.mockResolvedValue({
      project: RUN.project, canApprove: true, decided: [], counts: { open: 1, decided: 0 },
      open: [{ id: 'p', op: 'comment', repo: 'apache/x', number: 3, title: 'Broken', body: 'Which version?', status: 'pending', postable: true }],
    });
    renderWithRouter(<Routes><Route path="/run/:runId" element={<RunPage />} /></Routes>, { route: `/run/${RUN.runId}` });
    const section = await screen.findByRole('region', { name: 'Proposed actions' });
    expect(proposalService.list).toHaveBeenCalledWith(RUN.project, RUN.runId);
    expect(within(section).getByRole('button', { name: 'Approve and post' })).toBeInTheDocument();
    proposalService.list.mockRejectedValue(new Error('no'));
  });

  it('asks about a finished run in a panel beside the page, and keeps the conversation', async () => {
    renderWithRouter(
      <Routes>
        <Route path="/run/:runId" element={<RunPage />} />
        <Route path="/run/:runId/discuss" element={<RunDiscussRedirect />} />
      </Routes>,
      { route: `/run/${RUN.runId}/discuss` });
    // An old /discuss link opens the panel.
    const panel = await screen.findByRole('region', { name: 'Ask about this run' });
    const box = within(panel).getByRole('textbox', { name: /Ask about the result/ });
    fireEvent.change(box, { target: { value: 'half a question' } });
    fireEvent.click(within(panel).getByRole('button', { name: 'Close' }));
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Ask about this run' })).toBeNull());
    fireEvent.click(screen.getByRole('button', { name: 'Ask about this run' }));
    expect(within(await screen.findByRole('region', { name: 'Ask about this run' })).getByRole('textbox', { name: /Ask about the result/ }))
      .toHaveValue('half a question');
  });

  it('shows a running run\'s log, and offers Ask only once it has finished', async () => {
    fakeStream.ends = false;
    workloadService.getRun.mockResolvedValue({ ...RUN, status: 'running', completedAt: null });
    renderWithRouter(<Routes><Route path="/run/:runId" element={<RunPage />} /></Routes>, { route: `/run/${RUN.runId}?tab=discuss` });
    expect(await screen.findByRole('tab', { name: 'Report', selected: true })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Progress log' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Ask about this run' })).toBeNull();
    expect(screen.queryByRole('region', { name: 'Ask about this run' })).toBeNull();
    // No sandbox link for a run that wasn't started from an agent page.
    expect(screen.queryByRole('link', { name: 'Open in sandbox' })).toBeNull();
    fakeStream.ends = true;
  });
});
