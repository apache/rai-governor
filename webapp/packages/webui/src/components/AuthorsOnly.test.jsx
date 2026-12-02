import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { AuthContext } from '../contexts/AuthContextValue';
import AuthorsOnly from './AuthorsOnly';

const at = (user) => render(
  <AuthContext.Provider value={{ user }}>
    <MemoryRouter initialEntries={['/chat']}>
      <Routes>
        <Route path="/chat" element={<AuthorsOnly><div>chat page</div></AuthorsOnly>} />
        <Route path="/projects" element={<div>workloads</div>} />
      </Routes>
    </MemoryRouter>
  </AuthContext.Provider>,
);

describe('AuthorsOnly', () => {
  it('sends someone who may not author to Workloads', () => {
    at({ canAuthor: false });
    expect(screen.getByText('workloads')).toBeInTheDocument();
    expect(screen.queryByText('chat page')).not.toBeInTheDocument();
  });

  it('shows the page to an author', () => {
    at({ canAuthor: true });
    expect(screen.getByText('chat page')).toBeInTheDocument();
  });

  it('shows the page when the API does not say', () => {
    at({});
    expect(screen.getByText('chat page')).toBeInTheDocument();
  });
});
