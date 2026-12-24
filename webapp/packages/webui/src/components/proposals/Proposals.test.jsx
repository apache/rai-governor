import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { renderWithRouter } from '../../test/testUtils';
import Proposals from './Proposals';
import proposalService from '../../services/proposalService';

vi.mock('../../services/proposalService', () => ({
  default: { list: vi.fn(), apply: vi.fn(), dismiss: vi.fn(), later: vi.fn(), restore: vi.fn(), edit: vi.fn() },
}));

const P = (over) => ({
  id: 'a', op: 'comment', repo: 'apache/whimsy', number: 7, title: 'It breaks', url: 'https://github.com/apache/whimsy/issues/7',
  body: 'Which **version**?\n\n<img src=x onerror=alert(1)>', labels: [], reviewers: [], checks: [], status: 'pending', postable: true,
  source: 'issue-triage', group: 'NEEDS-INFO', why: 'No version given.', run_id: 'r1', ...over,
});
const LABEL = P({ id: 'b', op: 'add_labels', number: 8, title: 'Crash', url: 'https://github.com/apache/whimsy/issues/8', body: '', labels: ['bug'], checks: ['Mentions security terms.'] });
const TEXT = P({ id: 'c', op: 'text', postable: false, number: null, title: 'Vote email', url: 'javascript:alert(1)', body: '[VOTE] 1.0' });
const DONE = P({ id: 'd', op: 'close', number: 9, title: 'Old', status: 'applied', decided_by: 'asf:pmc', decided_at: '2026-12-24T10:00:00Z', result_note: 'Closed', result_url: 'https://github.com/apache/whimsy/issues/9' });
const data = (open, decided = [DONE], canApprove = true) => ({ project: 'whimsy', canApprove, open, decided, counts: { open: open.length, decided: decided.length } });
const card = (name) => screen.getByRole('article', { name });

describe('Proposals', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    proposalService.list.mockResolvedValue(data([P(), LABEL, TEXT]));
  });

  it('shows each draft and posts only what is approved', async () => {
    const onDecided = vi.fn();
    const { container } = renderWithRouter(<Proposals project="whimsy" run="r1" onDecided={onDecided} />);
    await screen.findByRole('region', { name: 'Proposed actions' });
    expect(proposalService.list).toHaveBeenCalledWith('whimsy', 'r1');
    const comment = card('Comment: #7 It breaks');
    expect(within(comment).getByText('version').tagName).toBe('STRONG');
    expect(container.querySelector('img')).toBeNull();
    expect(within(comment).getByRole('link', { name: '#7 It breaks' })).toHaveAttribute('href', 'https://github.com/apache/whimsy/issues/7');
    expect(within(card('Add label: #8 Crash')).getByText('Mentions security terms.')).toBeInTheDocument();
    // Text to copy: never posted, and only a GitHub address is a link.
    const text = card('Text to copy: Vote email');
    expect(within(text).queryByRole('link', { name: 'Vote email' })).toBeNull();
    expect(within(text).queryByRole('button', { name: 'Approve and post' })).toBeNull();
    expect(proposalService.apply).not.toHaveBeenCalled();

    proposalService.apply.mockResolvedValue({ results: [{ id: 'a', status: 'applied' }] });
    proposalService.list.mockResolvedValue(data([LABEL, TEXT], [P({ status: 'applied', decided_by: 'asf:pmc' }), DONE]));
    fireEvent.click(within(comment).getByRole('button', { name: 'Approve and post' }));
    expect(await screen.findByText('Posted 1.')).toBeInTheDocument();
    expect(proposalService.apply).toHaveBeenCalledWith('whimsy', ['a'], false);
    expect(onDecided).toHaveBeenCalled();
    fireEvent.click(await screen.findByRole('tab', { name: 'Decided · 2' }));
    expect(within(card('Close: #9 Old')).getByRole('link', { name: 'See it on GitHub' })).toHaveAttribute('href', 'https://github.com/apache/whimsy/issues/9');
  });

  it('approves several at once and says which were held back', async () => {
    renderWithRouter(<Proposals project="whimsy" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Select all 2' }));
    proposalService.apply.mockResolvedValue({ results: [
      { id: 'a', status: 'pending', changed: 'apache/whimsy#7 has changed since this was drafted.' },
      { id: 'b', status: 'skipped', error: 'No token to post to apache/whimsy with yet' }] });
    proposalService.list.mockResolvedValue(data([P({ changed: 'apache/whimsy#7 has changed since this was drafted.' }), LABEL]));
    fireEvent.click(screen.getByRole('button', { name: 'Approve and post 2' }));
    expect(await screen.findByText(/1 changed on GitHub since the draft, so it wasn't posted\. No token to post to apache\/whimsy with yet\./)).toBeInTheDocument();
    fireEvent.click(await screen.findByRole('button', { name: 'Post anyway' }));
    await waitFor(() => expect(proposalService.apply).toHaveBeenLastCalledWith('whimsy', ['a'], true));
  });

  it('edits, skips and sets aside', async () => {
    renderWithRouter(<Proposals project="whimsy" />);
    await screen.findByRole('region', { name: 'Proposed actions' });
    proposalService.edit.mockResolvedValue({});
    fireEvent.click(within(card('Comment: #7 It breaks')).getByRole('button', { name: 'Edit' }));
    fireEvent.change(screen.getByLabelText('What will be posted'), { target: { value: 'Which version, please?' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save text' }));
    await waitFor(() => expect(proposalService.edit).toHaveBeenCalledWith('whimsy', 'a', 'Which version, please?'));
    proposalService.dismiss.mockResolvedValue({ results: [{ id: 'b', status: 'dismissed' }] });
    fireEvent.click(within(card('Add label: #8 Crash')).getByRole('button', { name: 'Skip' }));
    await waitFor(() => expect(proposalService.dismiss).toHaveBeenCalledWith('whimsy', ['b']));
    proposalService.later.mockResolvedValue({ results: [{ id: 'a', status: 'pending' }] });
    proposalService.list.mockResolvedValue(data([P({ later: { by: 'asf:pmc' } })]));
    await waitFor(() => expect(within(card('Comment: #7 It breaks')).getByRole('button', { name: 'Later' })).toBeEnabled());
    fireEvent.click(within(card('Comment: #7 It breaks')).getByRole('button', { name: 'Later' }));
    expect(await screen.findByText('Set aside')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Bring back' })).toBeInTheDocument();
  });

  it('lets someone off the PMC read and decide nothing', async () => {
    proposalService.list.mockResolvedValue(data([P(), LABEL], [], false));
    renderWithRouter(<Proposals project="whimsy" run="r1" />);
    expect(await screen.findByText(/whimsy's PMC decides which are posted/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Approve|Skip|Later|Edit|Select/ })).toBeNull();
    expect(screen.queryByRole('checkbox')).toBeNull();
  });

  it('shows nothing when there is nothing, or it is not theirs to see', async () => {
    proposalService.list.mockResolvedValue(data([], []));
    const a = renderWithRouter(<Proposals project="whimsy" />);
    await waitFor(() => expect(proposalService.list).toHaveBeenCalledTimes(1));
    expect(a.container).toBeEmptyDOMElement();
    a.unmount();
    proposalService.list.mockRejectedValue(new Error('No such project'));
    const b = renderWithRouter(<Proposals project="whimsy" />);
    await waitFor(() => expect(proposalService.list).toHaveBeenCalledTimes(2));
    expect(b.container).toBeEmptyDOMElement();
  });
});
