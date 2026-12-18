// Discuss this run: ask a model about a finished run's result.
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { Route, Routes } from 'react-router-dom';
import { renderWithRouter } from '../test/testUtils';
import RunDiscussPage from './RunDiscussPage';
import { discussModels } from '../components/workloads/discussModels';
import workloadService from '../services/workloadService';
import chatService from '../services/chatService';
import { discussRun } from '../services/runService';

vi.mock('../services/workloadService', () => ({ default: { getRun: vi.fn() } }));
vi.mock('../services/chatService', () => ({ default: { getProviders: vi.fn() } }));
vi.mock('../services/runService', () => ({ discussRun: vi.fn() }));

const RUN = {
  runId: 'r-1', project: 'airflow', agentName: 'allowlist_review', status: 'success',
  inputDict: { sourceRepo: 'apache/airflow' }, userId: 'asf:jarek',
};
const PROVIDERS = {
  llmao: { models: { 'gemma4-26b': {}, 'qwen3.8-27b': {} } },
  openai: { models: { 'gpt-5': { api_style: 'responses' }, 'gpt-4.1': {} } },
  gofannon: { models: { some_agent: {} } },
};

const open = () => renderWithRouter(
  <Routes><Route path="/run/:runId/discuss" element={<RunDiscussPage />} /></Routes>,
  { route: '/run/r-1/discuss' },
);

function answers(...replies) {
  replies.forEach((reply) => {
    discussRun.mockImplementationOnce(async (_id, _body, { onEvent }) => {
      if (reply instanceof Error) throw reply;
      onEvent({ type: 'context', ...(reply.context || { cut: false, keptTokens: 10, resultTokens: 10 }) });
      reply.parts.forEach((text) => onEvent({ type: 'delta', text }));
      onEvent(reply.error ? { type: 'error', message: reply.error } : { type: 'done' });
    });
  });
}

// The answer streams in after the click: wait inside act until it has.
async function ask(text) {
  fireEvent.change(screen.getByRole('textbox', { name: /Ask/ }), { target: { value: text } });
  const calls = discussRun.mock.calls.length;
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
    expect(discussRun).toHaveBeenCalledTimes(calls + 1);   // called on the click itself
    await discussRun.mock.results[calls].value.catch(() => {});
    await new Promise((resolve) => { setTimeout(resolve, 0); });   // and the page's last updates
  });
}

describe('RunDiscussPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    workloadService.getRun.mockResolvedValue(RUN);
    chatService.getProviders.mockResolvedValue(PROVIDERS);
  });

  it('offers plain models that keep a conversation', () => {
    expect(discussModels(PROVIDERS)).toEqual(['llmao/gemma4-26b', 'llmao/qwen3.8-27b', 'openai/gpt-4.1']);
  });

  it('asks about the run, then follows up with the earlier answer', async () => {
    answers({ parts: ['It proposes ', 'two entries.'] }, { parts: ['The second.'] });
    open();
    expect(await screen.findByRole('heading', { name: 'Discuss this run' })).toBeInTheDocument();
    expect(screen.getByText(/isn't saved/)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Model' })).toHaveTextContent('llmao/gemma4-26b'));
    await ask('What does it propose?');
    const convo = await screen.findByRole('list', { name: 'Conversation' });
    await waitFor(() => expect(within(convo).getByText('It proposes two entries.')).toBeInTheDocument());
    expect(discussRun).toHaveBeenLastCalledWith('r-1', {
      provider: 'llmao', model: 'gemma4-26b', messages: [{ role: 'user', content: 'What does it propose?' }],
    }, expect.anything());
    await ask('Which is riskier?');
    await waitFor(() => expect(within(convo).getByText('The second.')).toBeInTheDocument());
    expect(discussRun.mock.calls[1][1].messages).toEqual([
      { role: 'user', content: 'What does it propose?' },
      { role: 'assistant', content: 'It proposes two entries.' },
      { role: 'user', content: 'Which is riskier?' },
    ]);
  });

  it('says when the result was cut to fit the model', async () => {
    answers({ parts: ['Partly.'], context: { cut: true, keptTokens: 90000, resultTokens: 250000 } });
    open();
    await screen.findByRole('heading', { name: 'Discuss this run' });
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Model' })).toHaveTextContent('llmao/'));
    await ask('Summarise it.');
    expect(await screen.findByText(/first 90,000 of 250,000 tokens/)).toBeInTheDocument();
  });

  it('shows a refusal and keeps the question to try again', async () => {
    const tooLong = Object.assign(new Error('This conversation is too long. Start again.'), { status: 413 });
    answers(tooLong);
    open();
    await screen.findByRole('heading', { name: 'Discuss this run' });
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Model' })).toHaveTextContent('llmao/'));
    await ask('Why?');
    expect(await screen.findByText('This conversation is too long. Start again.')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: /Ask/ })).toHaveValue('Why?');
    expect(screen.queryByRole('list', { name: 'Conversation' })).toBeNull();
  });

  it('keeps a partial answer and says why it stopped', async () => {
    answers({ parts: ['So far '], error: 'cannot reach llmao' });
    open();
    await screen.findByRole('heading', { name: 'Discuss this run' });
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Model' })).toHaveTextContent('llmao/'));
    await ask('Hi');
    expect(await screen.findByText('cannot reach llmao')).toBeInTheDocument();
    expect(screen.getByText('So far')).toBeInTheDocument();
  });

  it('is a 404 like the run page for a run you cannot see', async () => {
    workloadService.getRun.mockRejectedValue(Object.assign(new Error('nope'), { status: 404 }));
    open();
    expect(await screen.findByText('No such run, or not one you can see.')).toBeInTheDocument();
    expect(discussRun).not.toHaveBeenCalled();
  });

  it('waits for a run that has not finished', async () => {
    workloadService.getRun.mockResolvedValue({ ...RUN, status: 'running' });
    open();
    expect(await screen.findByText(/hasn't finished/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Ask' })).toBeNull();
  });
});
