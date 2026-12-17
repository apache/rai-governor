// A workload's schedules on a project's page.
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { renderWithRouter } from '../../test/testUtils';
import Schedules from './Schedules';
import { cadenceText } from './cadence';
import workloadService from '../../services/workloadService';

vi.mock('../../services/workloadService', () => ({
  default: {
    schedules: vi.fn(),
    addSchedule: vi.fn(),
    changeSchedule: vi.fn(),
    deleteSchedule: vi.fn(),
  },
}));

const ASVS = {
  id: 'asvs-audit',
  name: 'ASVS audit',
  inputs: [
    { name: 'sourceRepo', label: 'Repository', kind: 'repository', choices: ['apache/tooling-llmao', 'apache/tooling-agents'] },
    { name: 'level', label: 'ASVS level', kind: 'choice', choices: ['L1', 'L2', 'L3'], default: 'L1' },
  ],
};

const WEEKLY = {
  id: 's1', project: 'tooling', workloadId: 'asvs-audit', enabled: true,
  cadence: { every: 'week', weekday: 0, time: '06:00' },
  inputs: { sourceRepo: 'apache/tooling-agents' },
  runsAs: 'schedule:tooling', createdBy: 'asf:akm', nextRunAt: '2026-12-21T06:00:00',
  last: { slot: '2026-12-14T06:00:00', outcome: 'started', runId: 'r-1', detail: null },
};
const SKIPPED = {
  ...WEEKLY, id: 's2', enabled: false, cadence: { every: 'day', time: '23:30' }, inputs: {}, nextRunAt: null,
  last: { slot: '2026-12-16T23:30:00', outcome: 'skipped', runId: null, detail: 'the previous scheduled run was still going' },
};

describe('Schedules', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    workloadService.schedules.mockResolvedValue({ schedules: [WEEKLY, SKIPPED], canManage: true });
    workloadService.addSchedule.mockResolvedValue({});
    workloadService.changeSchedule.mockResolvedValue({});
    workloadService.deleteSchedule.mockResolvedValue(null);
  });

  it('says when each runs, with what, and how the last firing went', async () => {
    renderWithRouter(<Schedules workload={ASVS} project="tooling" canManage />);
    const weekly = await screen.findByRole('listitem', { name: 'Every Monday at 06:00 UTC' });
    expect(within(weekly).getByText('Repository: apache/tooling-agents')).toBeInTheDocument();
    expect(within(weekly).getByRole('link', { name: 'Open run' })).toHaveAttribute('href', '/run/r-1');
    const daily = screen.getByRole('listitem', { name: 'Every day at 23:30 UTC' });
    expect(within(daily).getByText(/· paused/)).toBeInTheDocument();
    expect(within(daily).getByText("The project's defaults")).toBeInTheDocument();
    expect(within(daily).getByText(/Skipped .*: the previous scheduled run was still going/)).toBeInTheDocument();
    expect(within(daily).getByRole('button', { name: 'Resume' })).toBeInTheDocument();
  });

  it('adds a weekly schedule with the inputs set and blanks left to the project', async () => {
    workloadService.schedules.mockResolvedValue({ schedules: [], canManage: true });
    renderWithRouter(<Schedules workload={ASVS} project="tooling" canManage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Add a schedule' }));
    const dialog = await screen.findByRole('dialog', { name: 'Schedule ASVS audit' });
    fireEvent.change(within(dialog).getByLabelText('At (UTC)'), { target: { value: '04:15' } });
    fireEvent.mouseDown(within(dialog).getByLabelText('ASVS level'));
    fireEvent.click(await screen.findByRole('option', { name: 'L2' }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add the schedule' }));
    await waitFor(() => expect(workloadService.addSchedule).toHaveBeenCalledWith('asvs-audit', {
      project: 'tooling', cadence: { every: 'week', weekday: 0, time: '04:15' }, inputs: { level: 'L2' }, enabled: true,
    }));
    await waitFor(() => expect(workloadService.schedules).toHaveBeenCalledTimes(2));
  });

  it('pauses, resumes and deletes', async () => {
    renderWithRouter(<Schedules workload={ASVS} project="tooling" canManage />);
    const weekly = await screen.findByRole('listitem', { name: 'Every Monday at 06:00 UTC' });
    fireEvent.click(within(weekly).getByRole('button', { name: 'Pause' }));
    await waitFor(() => expect(workloadService.changeSchedule).toHaveBeenCalledWith('asvs-audit', 's1', {
      project: 'tooling', cadence: WEEKLY.cadence, inputs: WEEKLY.inputs, enabled: false,
    }));
    fireEvent.click(within(weekly).getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(workloadService.deleteSchedule).toHaveBeenCalledWith('asvs-audit', 's1', 'tooling'));
  });

  it('shows members the schedules but no controls, and nothing when there are none', async () => {
    const { unmount } = renderWithRouter(<Schedules workload={ASVS} project="tooling" canManage={false} />);
    const weekly = await screen.findByRole('listitem', { name: 'Every Monday at 06:00 UTC' });
    expect(within(weekly).queryByRole('button')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Add a schedule' })).toBeNull();
    unmount();
    workloadService.schedules.mockResolvedValue({ schedules: [], canManage: false });
    renderWithRouter(<Schedules workload={ASVS} project="tooling" canManage={false} />);
    await waitFor(() => expect(workloadService.schedules).toHaveBeenCalledTimes(2));
    expect(screen.queryByText('Schedules')).toBeNull();
  });

  it('names cadences', () => {
    expect(cadenceText({ every: 'week', weekday: 6, time: '23:30' })).toBe('Every Sunday at 23:30 UTC');
    expect(cadenceText({ every: 'day', time: '00:05' })).toBe('Every day at 00:05 UTC');
  });
});
