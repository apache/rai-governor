// Markdown, for text that agents and models write: a run's report, a
// memory entry, a finding. Built as React elements, never as HTML, so
// nothing in the text can become markup or script. Raw HTML shows as the
// text it is, images are not loaded, and only http and https links are
// links.
//
// Covers what reports use: headings, paragraphs, lists, quotes, fenced
// code, tables, rules, and inline code, bold, italic and links. Anything
// else is shown as written.
import React from 'react';
import { Box } from '@mui/material';
import { blocks } from './markdownBlocks';

const HTTP = /^https?:\/\/[^\s<>"']+$/i;

// Inline: `code`, **bold**, *italic*, _italic_, [text](url), bare URLs.
const INLINE = /(`+)([^`]|[^`][\s\S]*?[^`])\1(?!`)|\*\*([^*\n]+?)\*\*|\*([^*\s][^*\n]*?)\*|(?<![A-Za-z0-9])_([^_\s][^_\n]*?)_(?![A-Za-z0-9])|\[([^\]\n]+)\]\(([^)\s]+)\)|(https?:\/\/[^\s<>"')\]]+)/g;

function link(href, children, key) {
  return <a key={key} href={href} target="_blank" rel="noreferrer noopener">{children}</a>;
}

function inline(text, keyBase = 'i') {
  const out = [];
  let last = 0;
  let n = 0;
  for (const m of text.matchAll(INLINE)) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const key = `${keyBase}-${n++}`;
    if (m[1]) out.push(<code key={key}>{m[2]}</code>);
    else if (m[3] !== undefined) out.push(<strong key={key}>{inline(m[3], key)}</strong>);
    else if (m[4] !== undefined) out.push(<em key={key}>{inline(m[4], key)}</em>);
    else if (m[5] !== undefined) out.push(<em key={key}>{inline(m[5], key)}</em>);
    else if (m[6] !== undefined) {
      // A link that isn't a web link stays the text it was written as.
      out.push(HTTP.test(m[7]) ? link(m[7], inline(m[6], key), key) : m[0]);
    } else {
      // A sentence's full stop or comma after a URL isn't part of it.
      const url = m[8].replace(/[.,;:!?]+$/, '');
      out.push(link(url, url, key));
      if (url.length < m[8].length) out.push(m[8].slice(url.length));
    }
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

const sx = {
  fontSize: '0.875rem',
  lineHeight: 1.6,
  overflowWrap: 'anywhere',
  '& > :first-of-type': { mt: 0 },
  '& > :last-child': { mb: 0 },
  '& p': { my: 1, whiteSpace: 'pre-wrap' },
  '& h1, & h2, & h3, & h4, & h5, & h6': { fontWeight: 600, lineHeight: 1.3, mt: 2, mb: 0.75 },
  '& h1': { fontSize: '1.15rem' },
  '& h2': { fontSize: '1.05rem' },
  '& h3, & h4, & h5, & h6': { fontSize: '0.95rem' },
  '& ul, & ol': { my: 1, pl: 3 },
  '& li': { my: 0.25, whiteSpace: 'pre-wrap' },
  '& code': { fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace', fontSize: '0.85em', bgcolor: '#f4f4f5', px: 0.5, borderRadius: 0.5 },
  '& pre': { my: 1, p: 1.5, bgcolor: '#fafafa', border: '1px solid #e4e4e7', borderRadius: 1, overflow: 'auto', fontSize: '0.8rem', lineHeight: 1.55 },
  '& pre code': { bgcolor: 'transparent', p: 0, fontSize: 'inherit' },
  '& blockquote': { my: 1, mx: 0, pl: 1.5, borderLeft: '3px solid #d4d4d8', color: '#3f3f46', whiteSpace: 'pre-wrap' },
  '& hr': { border: 0, borderTop: '1px solid #e4e4e7', my: 2 },
  '& table': { borderCollapse: 'collapse', my: 1, fontSize: '0.85rem' },
  '& th, & td': { border: '1px solid #e4e4e7', px: 1, py: 0.5, textAlign: 'left', verticalAlign: 'top' },
  '& th': { bgcolor: '#f4f4f5', fontWeight: 600 },
  '& a': { color: '#1d4ed8' },
};

function List({ block, k }) {
  // Deeper items indent; the list stays one list so numbering holds.
  const Tag = block.ordered ? 'ol' : 'ul';
  return (
    <Tag>
      {block.items.map((it, j) => (
        <li key={j} style={it.depth ? { marginLeft: `${it.depth * 1.25}rem` } : undefined}>{inline(it.text, `${k}-${j}`)}</li>
      ))}
    </Tag>
  );
}

export default function Markdown({ text, sx: extra }) {
  const parsed = blocks(text);
  return (
    <Box sx={{ ...sx, ...extra }} className="markdown">
      {parsed.map((b, k) => {
        if (b.type === 'heading') {
          // A report's "# Title" sits under the page's own headings.
          const Tag = `h${Math.min(6, b.level + 2)}`;
          return <Tag key={k}>{inline(b.text, k)}</Tag>;
        }
        if (b.type === 'code') return <pre key={k}><code>{b.text}</code></pre>;
        if (b.type === 'rule') return <hr key={k} />;
        if (b.type === 'quote') return <blockquote key={k}>{inline(b.text, k)}</blockquote>;
        if (b.type === 'list') return <List key={k} block={b} k={k} />;
        if (b.type === 'table') {
          return (
            <Box key={k} sx={{ overflowX: 'auto' }}>
              <table>
                <thead><tr>{b.head.map((c, j) => <th key={j} scope="col">{inline(c, `${k}-h${j}`)}</th>)}</tr></thead>
                <tbody>
                  {b.rows.map((r, j) => (
                    <tr key={j}>{b.head.map((_, c) => <td key={c}>{inline(r[c] || '', `${k}-${j}-${c}`)}</td>)}</tr>
                  ))}
                </tbody>
              </table>
            </Box>
          );
        }
        return <p key={k}>{inline(b.text, k)}</p>;
      })}
    </Box>
  );
}
