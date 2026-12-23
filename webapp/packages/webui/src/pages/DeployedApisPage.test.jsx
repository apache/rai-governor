// Deployed APIs, laid out as the other list pages are.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, screen, within } from '@testing-library/react';
import { renderWithRouter } from '../test/testUtils';
import DeployedApisPage from './DeployedApisPage';
import agentService from '../services/agentService';
import workloadService from '../services/workloadService';

vi.mock('../services/agentService', () => ({ default: { getDeployments: vi.fn() } }));
vi.mock('../services/workloadService', () => ({ default: { projects: vi.fn() } }));

const api = (friendlyName, agentId) => ({
  friendlyName, agentId, description: `${friendlyName} does things`,
  inputSchema: { [`${friendlyName}_in`]: 'string' }, outputSchema: { [`${friendlyName}_out`]: 'string' },
});

describe('DeployedApisPage', () => {
  beforeEach(() => {
    agentService.getDeployments.mockResolvedValue([api('Zeta', 'a3'), api('Beta', 'a2'), api('alpha', 'a1')]);
    workloadService.projects.mockResolvedValue({ projects: [], isSiteAdmin: true });
  });
  afterEach(() => vi.restoreAllMocks());

  it('is a table like the agent list, in the same order', async () => {
    const errors = vi.spyOn(console, 'error').mockImplementation(() => {});
    renderWithRouter(<DeployedApisPage />);
    const table = await screen.findByRole('table');
    expect(within(table).getAllByRole('columnheader').map((h) => h.textContent))
      .toEqual(['Name', 'Description', 'Endpoint', 'Actions']);
    expect(within(table).getAllByText(/^POST \/rest\//).map((e) => e.textContent))
      .toEqual(['POST /rest/alpha', 'POST /rest/Beta', 'POST /rest/Zeta']);
    expect(screen.getByRole('heading', { level: 1, name: 'Deployed APIs' })).toHaveClass('MuiTypography-h5');
    expect(await screen.findAllByRole('link', { name: 'Publish as workload' })).toHaveLength(3);
    expect(errors).not.toHaveBeenCalled();
  });

  it('opens one API\'s schemas from its row or its button', async () => {
    renderWithRouter(<DeployedApisPage />);
    const button = await screen.findByRole('button', { name: 'Schemas of Beta' });
    expect(button).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText(/Beta_in/)).toBeNull();
    fireEvent.click(button);
    expect(button).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText(/Beta_in/)).toBeInTheDocument();
    expect(screen.getByText(/Beta_out/)).toBeInTheDocument();
    expect(screen.queryByText(/alpha_in/)).toBeNull();
    fireEvent.click(screen.getByText('alpha'));
    expect(screen.getByText(/alpha_in/)).toBeInTheDocument();
  });
});
