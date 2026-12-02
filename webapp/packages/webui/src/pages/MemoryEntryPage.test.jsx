// An entry's page: where it came from links to those entries.
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import { Route, Routes } from 'react-router-dom';
import { renderWithRouter } from '../test/testUtils';
import MemoryEntryPage from './MemoryEntryPage';
import memoryService from '../services/memoryService';

vi.mock('../services/memoryService', () => ({
  default: { get: vi.fn(), history: vi.fn(), version: vi.fn() },
}));

const GUIDANCE = {
  frontmatter: {
    id: 'mem-scan-xyss8jnf', domain: 'dom-scan', type: 'policy', trust_tier: 'curated', author: 'human:asf:akm',
    created: '2026-12-02', summary: 'Code is not secret',
    source: ['mem-scan-ktc38504', 'mem-scan-hidden01', 'https://github.com/apache/tooling-trusted-releases/pull/1693'],
  },
  body: 'Code is not secret',
};
const FINDING = {
  frontmatter: { id: 'mem-scan-ktc38504', domain: 'dom-scan', title: 'Exception string exposed to user in SBOM operation error responses' },
  body: '# Exception string exposed\n\n- Finding: FINDING-004\n- Severity: Medium\n',
};

describe('MemoryEntryPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    memoryService.history.mockResolvedValue({ versions: [], reviews: [] });
    memoryService.get.mockImplementation((id) => {
      if (id === GUIDANCE.frontmatter.id) return Promise.resolve(GUIDANCE);
      if (id === FINDING.frontmatter.id) return Promise.resolve(FINDING);
      return Promise.reject(new Error('No such entry'));
    });
  });

  it('links each entry it came from, by its finding id and title', async () => {
    renderWithRouter(
      <Routes><Route path="/memories/entries/:id" element={<MemoryEntryPage />} /></Routes>,
      { route: '/memories/entries/mem-scan-xyss8jnf' },
    );
    const link = await screen.findByRole('link', {
      name: 'FINDING-004 · Exception string exposed to user in SBOM operation error responses',
    });
    expect(link).toHaveAttribute('href', '/memories/entries/mem-scan-ktc38504');
    // One the reader can't open stays its id, still a link.
    await waitFor(() => expect(memoryService.get).toHaveBeenCalledWith('mem-scan-hidden01'));
    expect(screen.getByRole('link', { name: 'mem-scan-hidden01' })).toHaveAttribute('href', '/memories/entries/mem-scan-hidden01');
    // A URL source stays a URL.
    expect(screen.getByRole('link', { name: 'github.com/apache/tooling-trusted-releases/pull/1693' })).toBeInTheDocument();
  });
});
