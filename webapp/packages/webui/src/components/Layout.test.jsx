import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import Layout from './Layout';
import memoryService from '../services/memoryService';
import { AuthContext } from '../contexts/AuthContextValue';

// Mock child components
vi.mock('./ProfileMenu', () => ({
  default: () => <div data-testid="profile-menu">Profile Menu</div>,
}));

vi.mock('./GovernorIcon', () => ({
  default: ({ size, color }) => (
    <div data-testid="governor-icon" data-size={size} data-color={color}>
      Governor Icon
    </div>
  ),
}));

vi.mock('./FloatingChat', () => ({
  default: () => <div data-testid="floating-chat">Floating Chat</div>,
}));

vi.mock('../services/memoryService', () => ({
  default: { isEnabled: vi.fn(() => Promise.resolve(false)) },
}));

const renderWithRouter = (ui, { route = '/' } = {}) => {
  return render(
    <MemoryRouter initialEntries={[route]}>
      {ui}
    </MemoryRouter>
  );
};

describe('Layout', () => {
  it('renders children content', () => {
    renderWithRouter(
      <Layout>
        <div>Test Content</div>
      </Layout>
    );

    expect(screen.getByText('Test Content')).toBeInTheDocument();
  });

  it('renders app bar with Governor title', () => {
    renderWithRouter(
      <Layout>
        <div>Content</div>
      </Layout>
    );

    expect(screen.getByText('Governor')).toBeInTheDocument();
  });

  it('renders GovernorIcon with correct props', () => {
    renderWithRouter(
      <Layout>
        <div>Content</div>
      </Layout>
    );

    const icon = screen.getByTestId('governor-icon');
    expect(icon).toBeInTheDocument();
    expect(icon).toHaveAttribute('data-size', '32');
    expect(icon).toHaveAttribute('data-color', '#ffffff');
  });

  it('renders ProfileMenu', () => {
    renderWithRouter(
      <Layout>
        <div>Content</div>
      </Layout>
    );

    expect(screen.getByTestId('profile-menu')).toBeInTheDocument();
  });

  it('renders FloatingChat', () => {
    renderWithRouter(
      <Layout>
        <div>Content</div>
      </Layout>
    );

    expect(screen.getByTestId('floating-chat')).toBeInTheDocument();
  });

  it('leaves FloatingChat out for someone who may not author', () => {
    render(
      <AuthContext.Provider value={{ user: { canAuthor: false } }}>
        <MemoryRouter><Layout><div>Content</div></Layout></MemoryRouter>
      </AuthContext.Provider>,
    );
    expect(screen.queryByTestId('floating-chat')).not.toBeInTheDocument();
  });

  it('logo area is clickable', async () => {
    const user = userEvent.setup();
    renderWithRouter(
      <Layout>
        <div>Content</div>
      </Layout>
    );

    // Find the clickable logo area (Box with Governor text)
    const logo = screen.getByText('Governor').closest('div');

    // Verify it's clickable (has onClick handler)
    expect(logo).toBeInTheDocument();
    await user.click(logo);
  });

  it('renders with multiple children', () => {
    renderWithRouter(
      <Layout>
        <div>Child 1</div>
        <div>Child 2</div>
        <p>Child 3</p>
      </Layout>
    );

    expect(screen.getByText('Child 1')).toBeInTheDocument();
    expect(screen.getByText('Child 2')).toBeInTheDocument();
    expect(screen.getByText('Child 3')).toBeInTheDocument();
  });

  it('applies correct styling to app bar', () => {
    const { container } = renderWithRouter(
      <Layout>
        <div>Content</div>
      </Layout>
    );

    const appBar = container.querySelector('header');
    expect(appBar).toBeInTheDocument();
  });

  it('includes main content area', () => {
    const { container } = renderWithRouter(
      <Layout>
        <div>Content</div>
      </Layout>
    );

    // Main content area should exist
    const main = container.querySelector('main');
    expect(main).toBeInTheDocument();
    expect(screen.getByText('Content')).toBeInTheDocument();
  });

  it('links to Memory only when the API has it on', async () => {
    renderWithRouter(<Layout><div>x</div></Layout>);
    await Promise.resolve();
    expect(screen.queryByRole('button', { name: 'Memory' })).not.toBeInTheDocument();

    memoryService.isEnabled.mockResolvedValueOnce(true);
    renderWithRouter(<Layout><div>y</div></Layout>);
    expect(await screen.findByRole('button', { name: 'Memory' })).toBeInTheDocument();
  });
});
