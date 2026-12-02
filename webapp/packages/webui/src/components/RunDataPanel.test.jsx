import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import RunDataPanel from './RunDataPanel';

const op = (i) => ({ op: 'set', namespace: 'default', agent: 'a', ts: '2026-12-02T00:00:00', key: `k${i}` });

describe('RunDataPanel', () => {
  it('says how many operations a long run dropped, and counts only the ones kept', () => {
    const log = [op(0), op(1), { op: 'truncated', namespace: '', agent: 'a', ts: '', dropped: 7,
      message: '7 operations not kept here: this log keeps the first 2 and the latest 1.' }, op(9)];
    render(<RunDataPanel opsLog={log} />);
    expect(screen.getByRole('tab', { name: 'Operations (3 of 10)' })).toBeInTheDocument();
    expect(screen.getByText('7 operations not kept here: this log keeps the first 2 and the latest 1.')).toBeInTheDocument();
    expect(screen.getByText('3 W')).toBeInTheDocument();
  });

  it('shows a whole log as it is', () => {
    render(<RunDataPanel opsLog={[op(0), op(1)]} />);
    expect(screen.getByRole('tab', { name: 'Operations (2)' })).toBeInTheDocument();
  });
});
