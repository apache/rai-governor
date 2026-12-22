// Runs: the space's runs. A project's for its PMC (a committer's own), or
// with no project, the runs you started.
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import RunsPage from './RunsPage';
import { listRuns } from '../services/runService';
import { AuthContext } from '../contexts/AuthContextValue';
import { SpaceContext } from '../contexts/SpaceContextValue';

vi.mock('../services/runService', () => ({ listRuns: vi.fn() }));

const RUNS = [
  { runId: 'r-1', agentName: 'asvs', status: 'success', userId: 'asf:jane', project: 'tooling', workloadId: 'asvs-audit', startedAt: '2026-12-22T10:00:00' },
  { runId: 'r-2', agentName: 'asvs', status: 'success', userId: 'asf:bob', project: 'tooling', workloadId: 'asvs-audit', scheduleId: 's1', startedAt: '2026-12-22T09:00:00' },
  { runId: 'r-3', agentName: 'my_agent', status: 'error', userId: 'asf:jane', agentId: 'a1', startedAt: '2026-12-22T08:00:00' },
];

function Where() {
  const l = useLocation();
  return <div data-testid="where">{l.pathname}</div>;
}

function open(route, follow = vi.fn()) {
  render(
    <AuthContext.Provider value={{ user: { uid: 'asf:jane' } }}>
      <SpaceContext.Provider value={{ space: 'me', projects: [], domains: [], follow }}>
        <MemoryRouter initialEntries={[route]}>
          <Routes>
            <Route path="/jobs" element={<RunsPage />} />
            <Route path="*" element={<Where />} />
          </Routes>
        </MemoryRouter>
      </SpaceContext.Provider>
    </AuthContext.Provider>,
  );
  return follow;
}

describe('RunsPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    // As the API does: ?project= is that project's runs alone.
    listRuns.mockImplementation(async (_a, { project } = {}) => ({ runs: project ? RUNS.filter((r) => r.project === project) : RUNS }));
  });

  it("lists a project's runs with who started them, and opens a workload run's page", async () => {
    const follow = open('/jobs?project=tooling');
    expect(await screen.findByRole('heading', { name: 'Runs · tooling' })).toBeInTheDocument();
    expect(listRuns).toHaveBeenCalledWith(null, { project: 'tooling' });
    expect(follow).toHaveBeenCalledWith('tooling');
    expect(screen.getByText('Schedule')).toBeInTheDocument();
    expect(screen.getByText('asf:jane')).toBeInTheDocument();
    fireEvent.click(screen.getAllByText('asvs')[0]);
    expect(screen.getByTestId('where')).toHaveTextContent('/run/r-1');
  });

  it('lists only the runs you started in your own space', async () => {
    const follow = open('/jobs');
    expect(await screen.findByRole('heading', { name: 'Runs · mine' })).toBeInTheDocument();
    expect(follow).toHaveBeenCalledWith('me');
    await waitFor(() => expect(screen.getByText('my_agent')).toBeInTheDocument());
    // Bob's scheduled run of a project you're on is the project's, not yours.
    expect(screen.queryByText('Schedule')).toBeNull();
    expect(screen.getAllByText('asvs')).toHaveLength(1);
    // A sandbox run opens the run page too.
    fireEvent.click(screen.getByText('my_agent'));
    expect(screen.getByTestId('where')).toHaveTextContent('/run/r-3');
  });
});
