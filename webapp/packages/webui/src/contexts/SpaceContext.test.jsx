// Which space the top bar shows, and how pages move it.
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import SpaceProvider from './SpaceContext';
import { AuthContext } from './AuthContextValue';
import { useFollowSpace, useSpace } from './SpaceContextValue';
import workloadService from '../services/workloadService';
import memoryService from '../services/memoryService';

vi.mock('../services/workloadService', () => ({ default: { projects: vi.fn() } }));
vi.mock('../services/memoryService', () => ({ default: { domains: vi.fn() } }));

function Show({ follows }) {
  useFollowSpace(follows);
  const { space, loaded } = useSpace();
  return <div data-testid="space">{loaded ? space : '…'}</div>;
}

const mount = (user = { uid: 'asf:jane' }, follows = null) => render(
  <AuthContext.Provider value={{ user }}>
    <SpaceProvider><Show follows={follows} /></SpaceProvider>
  </AuthContext.Provider>,
);

describe('SpaceProvider', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    workloadService.projects.mockResolvedValue({ projects: [{ project: 'tooling', role: 'admin' }, { project: 'whimsy', role: 'member' }] });
    memoryService.domains.mockResolvedValue({ domains: [{ domain: 'tooling', kind: 'project' }] });
  });

  it('starts on your first project', async () => {
    mount();
    await waitFor(() => expect(screen.getByTestId('space')).toHaveTextContent('tooling'));
  });

  it('follows the page and remembers it', async () => {
    const { unmount } = mount(undefined, 'whimsy');
    await waitFor(() => expect(screen.getByTestId('space')).toHaveTextContent('whimsy'));
    unmount();
    mount();
    await waitFor(() => expect(screen.getByTestId('space')).toHaveTextContent('whimsy'));
  });

  it("drops a remembered project you've left, and a shared space you can't read", async () => {
    window.localStorage.setItem('governor.space', 'airflow');
    const { unmount } = mount();
    await waitFor(() => expect(screen.getByTestId('space')).toHaveTextContent('tooling'));
    unmount();
    window.localStorage.setItem('governor.space', 'shared');
    mount();
    await waitFor(() => expect(screen.getByTestId('space')).toHaveTextContent('me'));
  });

  it("keeps any project for a site admin, and your own space when you're on none", async () => {
    window.localStorage.setItem('governor.space', 'airflow');
    const { unmount } = mount({ uid: 'asf:root', isSiteAdmin: true });
    await waitFor(() => expect(screen.getByTestId('space')).toHaveTextContent('airflow'));
    unmount();
    window.localStorage.clear();
    workloadService.projects.mockResolvedValue({ projects: [] });
    mount();
    await waitFor(() => expect(screen.getByTestId('space')).toHaveTextContent('me'));
  });

  it('asks nothing before sign-in', () => {
    mount(null);
    expect(workloadService.projects).not.toHaveBeenCalled();
    expect(memoryService.domains).not.toHaveBeenCalled();
  });
});
