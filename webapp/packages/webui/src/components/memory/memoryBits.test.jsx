// Sources and a scan's evidence come from agents, which write what they
// read. Only web addresses become links.
import React from 'react';
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { SourceLink } from './memoryBits';
import { httpUrl } from './memoryFormat';

describe('links from entries', () => {
  it('takes only http and https for a link', () => {
    expect(httpUrl('https://github.com/apache/x/pull/1')).toBe('https://github.com/apache/x/pull/1');
    expect(httpUrl(' HTTP://example.org ')).toBe('HTTP://example.org');
    for (const bad of ['javascript:alert(1)', ' JavaScript:alert(1)', 'data:text/html,<script>1</script>',
      'vbscript:x', '//evil.example', '/relative', 'file:///etc/passwd', '', null, undefined, 7, {}]) {
      expect(httpUrl(bad)).toBeNull();
    }
  });

  it('shows anything else as text', () => {
    const { rerender } = render(<SourceLink source="https://github.com/apache/x/issues/2" />);
    expect(screen.getByRole('link')).toHaveAttribute('href', 'https://github.com/apache/x/issues/2');
    rerender(<SourceLink source="javascript:alert(document.cookie)" />);
    expect(screen.queryByRole('link')).toBeNull();
    expect(screen.getByText('javascript:alert(document.cookie)')).toBeInTheDocument();
  });
});
