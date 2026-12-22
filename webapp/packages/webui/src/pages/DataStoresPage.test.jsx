// Data: your own data store, or a project's for its PMC and site admins.
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import DataStoresPage from './DataStoresPage';
import dataStoreService from '../services/dataStoreService';
import { SpaceContext } from '../contexts/SpaceContextValue';

vi.mock('../services/dataStoreService', () => ({ default: { listNamespaces: vi.fn(), clearNamespace: vi.fn() } }));

function Where() {
  const l = useLocation();
  return <div data-testid="where">{l.pathname}{l.search}</div>;
}

function open(route) {
  const follow = vi.fn();
  render(
    <SpaceContext.Provider value={{ space: 'me', projects: [], domains: [], follow }}>
      <MemoryRouter initialEntries={[route]}>
        <Routes>
          <Route path="/data-stores" element={<DataStoresPage />} />
          <Route path="*" element={<Where />} />
        </Routes>
      </MemoryRouter>
    </SpaceContext.Provider>,
  );
  return follow;
}

describe('DataStoresPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    dataStoreService.listNamespaces.mockResolvedValue({
      namespaces: [{ namespace: 'files:apache/tooling', recordCount: 3, sizeBytes: 10, updatedAt: '2026-12-01T00:00:00', agents: [] }],
      totalRecordCount: 3, totalSizeBytes: 10,
    });
  });

  it("lists a project's data store and keeps the project when opening a namespace", async () => {
    const follow = open('/data-stores?project=tooling');
    expect(await screen.findByRole('heading', { name: 'Data · tooling' })).toBeInTheDocument();
    expect(dataStoreService.listNamespaces).toHaveBeenCalledWith('tooling');
    expect(follow).toHaveBeenCalledWith('tooling');
    fireEvent.click(await screen.findByText('files:apache/tooling'));
    expect(screen.getByTestId('where')).toHaveTextContent('/data-stores/files%3Aapache%2Ftooling?project=tooling');
  });

  it('lists your own with no project', async () => {
    const follow = open('/data-stores');
    expect(await screen.findByRole('heading', { name: 'Data · mine' })).toBeInTheDocument();
    expect(dataStoreService.listNamespaces).toHaveBeenCalledWith(null);
    expect(follow).toHaveBeenCalledWith('me');
  });
});
