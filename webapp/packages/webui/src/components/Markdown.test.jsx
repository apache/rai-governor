import React from 'react';
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import Markdown from './Markdown';
import { blocks } from './markdownBlocks';

describe('Markdown', () => {
  it('renders headings, lists, code and tables', () => {
    const { container } = render(<Markdown text={[
      '# Report', '', 'Two **bold** words and `code`.', '', '- one', '- two', '  carried on', '',
      '1. first', '2. second', '', '```python', 'print("<b>")', '```', '',
      '| PR | Days |', '|----|------|', '| #1 | 12 |', '', '> quoted', '', '---',
    ].join('\n')} />);
    expect(screen.getByRole('heading', { name: 'Report' })).toBeInTheDocument();
    expect(container.querySelector('strong').textContent).toBe('bold');
    expect(container.querySelectorAll('ul li')).toHaveLength(2);
    expect(container.querySelectorAll('ul li')[1].textContent).toBe('two\ncarried on');
    expect(container.querySelectorAll('ol li')).toHaveLength(2);
    expect(container.querySelector('pre').textContent).toBe('print("<b>")');
    expect(screen.getByRole('columnheader', { name: 'Days' })).toBeInTheDocument();
    expect(screen.getByRole('cell', { name: '12' })).toBeInTheDocument();
    expect(container.querySelector('blockquote').textContent).toBe('quoted');
    expect(container.querySelector('hr')).not.toBeNull();
  });

  it('shows HTML as text and never as markup', () => {
    const { container } = render(<Markdown text={'<img src=x onerror=alert(1)> <script>alert(1)</script>\n\n<b>hi</b>'} />);
    expect(container.querySelector('img')).toBeNull();
    expect(container.querySelector('script')).toBeNull();
    expect(container.querySelector('b')).toBeNull();
    expect(container.textContent).toContain('<script>alert(1)</script>');
  });

  it('links only http and https, and opens them apart from the page', () => {
    const { container } = render(<Markdown text={
      '[ok](https://example.org/a) [bad](javascript:alert(1)) [data](data:text/html,x) ![pic](https://example.org/p.png) see https://example.org/b.'
    } />);
    const links = [...container.querySelectorAll('a')];
    expect(links.map((a) => a.getAttribute('href'))).toEqual(['https://example.org/a', 'https://example.org/p.png', 'https://example.org/b']);
    links.forEach((a) => {
      expect(a.getAttribute('rel')).toContain('noreferrer');
      expect(a.getAttribute('target')).toBe('_blank');
    });
    expect(container.querySelector('img')).toBeNull();
    expect(container.textContent).toContain('[bad](javascript:alert(1))');
  });

  it('keeps the line breaks of plain text', () => {
    const { container } = render(<Markdown text={'- Finding: FINDING-001\n- Severity: Medium\n\nline one\nline two'} />);
    expect(container.querySelectorAll('li')).toHaveLength(2);
    expect(container.querySelector('p').textContent).toBe('line one\nline two');
  });

  it('leaves snake_case and stray marks alone', () => {
    const { container } = render(<Markdown text={'session_service.py and delete_all_for_user, 2 * 3 * 4'} />);
    expect(container.querySelector('em')).toBeNull();
    expect(container.textContent).toBe('session_service.py and delete_all_for_user, 2 * 3 * 4');
  });

  it('takes an unclosed fence to the end and empty text as nothing', () => {
    expect(blocks('```\nabc')).toEqual([{ type: 'code', text: 'abc' }]);
    expect(blocks('')).toEqual([]);
    expect(blocks(null)).toEqual([]);
  });
});
