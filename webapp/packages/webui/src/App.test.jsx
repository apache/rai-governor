import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

const auth = vi.hoisted(() => ({ user: null }));
vi.mock('./contexts/AuthContextValue', async (original) => ({ ...(await original()), useAuth: () => ({ user: auth.user, loading: false }) }));
vi.mock('./contexts/ConfigContextValue', async (original) => ({ ...(await original()), useConfig: () => ({ config: { auth: { provider: 'session' } } }) }));
vi.mock('./components/Layout', () => ({ default: ({ children }) => <div>{children}</div> }));
vi.mock('./services/observabilityService', () => ({ default: { log: vi.fn() } }));
vi.mock('./services/authService', () => ({ default: {}, sessionAuth: {}, fetchAuthProviders: () => new Promise(() => {}) }));
vi.mock('./config/routesConfig', async () => {
  const { default: LoginPage } = await vi.importActual('./pages/LoginPage');
  return { loadRoutesConfig: () => [{ path: '/run/:id', element: <p>the run</p> }, { path: '/login', element: <LoginPage />, private: false, layout: false }] };
});

import App from './App';

describe('signing in', () => {
  it('goes back to the page that was asked for', async () => {
    window.history.pushState({}, '', '/run/abc?tab=details');
    const view = render(<App />);
    expect(await screen.findByText('Governor')).toBeInTheDocument();
    expect(window.location.pathname + window.location.search).toBe(`/login?returnTo=${encodeURIComponent('/run/abc?tab=details')}`);
    view.unmount();

    auth.user = { uid: 'asf:akm' };           // back from the provider, signed in
    render(<App />);
    expect(await screen.findByText('the run')).toBeInTheDocument();
    expect(window.location.pathname + window.location.search).toBe('/run/abc?tab=details');
  });
});
