// The top bar: one space switcher, the places a space has for this person,
// and the Build and Admin menus by role.
import { describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import TopNav from './TopNav';
import { AuthContext } from '../../contexts/AuthContextValue';
import { SpaceContext } from '../../contexts/SpaceContextValue';

const PROJECTS = [{ project: 'tooling', role: 'admin' }, { project: 'whimsy', role: 'member' }];
const DOMAINS = [
  { domain: 'tooling', kind: 'project' },
  { domain: 'dom-scan', kind: 'shared' },
];

function Where() {
  const l = useLocation();
  return <div data-testid="where">{l.pathname}{l.search}</div>;
}

function bar({ space = 'tooling', user = { canAuthor: false }, route = '/', projects = PROJECTS, domains = DOMAINS, memoryOn = true } = {}) {
  const follow = vi.fn();
  const ctx = { space, projects, domains, memoryOn, siteAdmin: !!user.isSiteAdmin, follow };
  render(
    <AuthContext.Provider value={{ user }}>
      <SpaceContext.Provider value={ctx}>
        <MemoryRouter initialEntries={[route]}>
          <TopNav />
          <Routes><Route path="*" element={<Where />} /></Routes>
        </MemoryRouter>
      </SpaceContext.Provider>
    </AuthContext.Provider>,
  );
  return follow;
}

const places = () => within(screen.getByRole('navigation', { name: 'Main' }))
  .queryAllByRole('button').map((b) => b.textContent)
  .filter((t) => ['Workloads', 'Findings', 'Knowledge', 'Runs', 'Data'].includes(t));

describe('TopNav', () => {
  it("shows a PMC three places in their project's space: runs and data are on Workloads", () => {
    bar();
    expect(places()).toEqual(['Workloads', 'Findings', 'Knowledge']);
    fireEvent.click(screen.getByRole('button', { name: 'Findings' }));
    expect(screen.getByTestId('where')).toHaveTextContent('/memories/tooling?tab=triage');
    fireEvent.click(screen.getByRole('button', { name: 'Knowledge' }));
    expect(screen.getByTestId('where')).toHaveTextContent('/memories/tooling');
  });

  it('counts the findings waiting for a decision', () => {
    bar({ domains: [{ domain: 'tooling', kind: 'project', triage: 7, proposals: 2 }] });
    const findings = screen.getByRole('button', { name: /^Findings/ });
    expect(within(findings).getByLabelText('9 to decide')).toHaveTextContent('9');
  });

  it("shows a committer the project's workloads, and no menus", () => {
    bar({ space: 'whimsy' });
    expect(places()).toEqual(['Workloads']);
    expect(screen.queryByRole('button', { name: 'Build' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Admin' })).toBeNull();
  });

  it('has only runs and data in your own space, and knowledge in the shared one', () => {
    bar({ space: 'me' });
    expect(places()).toEqual(['Runs', 'Data']);
  });

  it('opens the shared space on its knowledge and findings', () => {
    bar({ space: 'shared' });
    expect(places()).toEqual(['Findings', 'Knowledge']);
  });

  it('hides findings and knowledge where memory is off', () => {
    bar({ memoryOn: false });
    expect(places()).toEqual(['Workloads']);
  });

  it('marks the place the page is on', () => {
    bar({ route: '/memories/tooling?tab=triage' });
    expect(screen.getByRole('button', { name: 'Findings' })).toHaveAttribute('aria-current', 'page');
    expect(screen.getByRole('button', { name: 'Knowledge' })).not.toHaveAttribute('aria-current');
  });

  it('switches space and stays on the same place', () => {
    const follow = bar({ route: '/projects/tooling/workloads' });
    fireEvent.click(screen.getByRole('button', { name: 'Space: tooling' }));
    const menu = screen.getByRole('menu');
    expect(within(menu).getByText('committer')).toBeInTheDocument();
    expect(within(menu).queryByText('Another project…')).toBeNull();
    fireEvent.click(within(menu).getByText('whimsy'));
    expect(follow).toHaveBeenCalledWith('whimsy');
    expect(screen.getByTestId('where')).toHaveTextContent('/projects/whimsy/workloads');
  });

  it("goes to the new space's first place when it lacks the current one", () => {
    bar({ route: '/data-stores?project=tooling' });
    fireEvent.click(screen.getByRole('button', { name: 'Space: tooling' }));
    fireEvent.click(within(screen.getByRole('menu')).getByText('whimsy'));
    expect(screen.getByTestId('where')).toHaveTextContent('/projects/whimsy/workloads');
  });

  it('links to the admin panel only in a build that has it', () => {
    // Off, as on gov.apache.org: the link led to a page that isn't there.
    bar({ user: { canAuthor: true, isSiteAdmin: true }, route: '/projects/tooling/workloads' });
    fireEvent.click(screen.getByRole('button', { name: 'Admin' }));
    expect(screen.getByRole('menuitem', { name: 'Workload catalog' })).toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: 'Admin panel' })).toBeNull();
    cleanup();
    vi.stubEnv('VITE_ADMIN_PANEL_ENABLED', 'true');
    bar({ user: { canAuthor: true, isSiteAdmin: true }, route: '/projects/tooling/workloads' });
    fireEvent.click(screen.getByRole('button', { name: 'Admin' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Admin panel' }));
    expect(screen.getByTestId('where')).toHaveTextContent('/admin');
    vi.unstubAllEnvs();
  });

  it('gives authors Build and site admins Admin, and lets a site admin open any project', () => {
    const follow = bar({ user: { canAuthor: true, isSiteAdmin: true }, route: '/projects/tooling/workloads' });
    fireEvent.click(screen.getByRole('button', { name: 'Build' }));
    // Chat and Demo apps are no longer offered.
    expect(screen.queryByRole('menuitem', { name: 'Chat' })).toBeNull();
    expect(screen.queryByRole('menuitem', { name: 'Demo apps' })).toBeNull();
    expect(screen.getByRole('menuitem', { name: 'My runs' })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: 'My data' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('menuitem', { name: 'Agents' }));
    expect(screen.getByTestId('where')).toHaveTextContent('/agents');
    fireEvent.click(screen.getByRole('button', { name: 'Admin' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Workload catalog' }));
    expect(screen.getByTestId('where')).toHaveTextContent('/workload-catalog');
    fireEvent.click(screen.getByRole('button', { name: 'Space: tooling' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Another project…' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Project' }), { target: { value: 'Airflow' } });
    fireEvent.click(screen.getByRole('button', { name: 'Open' }));
    expect(follow).toHaveBeenCalledWith('airflow');
    expect(screen.getByTestId('where')).toHaveTextContent('/projects/airflow/workloads');
  });
});
