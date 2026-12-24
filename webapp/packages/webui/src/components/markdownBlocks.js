// Markdown's block structure: text in, a list of blocks out. Kept apart
// from the component that draws them (components/Markdown).
const FENCE = /^\s{0,3}(```+|~~~+)\s*([\w+-]*)\s*$/;
const HEADING = /^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/;
const RULE = /^\s{0,3}([-*_])(\s*\1){2,}\s*$/;
const BULLET = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
const QUOTE = /^\s{0,3}>\s?(.*)$/;
const TABLE_SEP = /^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)*\|?\s*$/;

const cells = (line) => line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim());

/** The text as a list of blocks: {type, ...}. Exported for its tests. */
export function blocks(text) {
  const lines = String(text ?? '').replace(/\r\n?/g, '\n').split('\n');
  const out = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i += 1; continue; }
    const fence = FENCE.exec(line);
    if (fence) {
      const body = [];
      i += 1;
      while (i < lines.length && !(FENCE.test(lines[i]) && lines[i].trim().startsWith(fence[1][0].repeat(3)))) {
        body.push(lines[i]);
        i += 1;
      }
      i += 1;
      out.push({ type: 'code', text: body.join('\n') });
      continue;
    }
    const heading = HEADING.exec(line);
    if (heading) { out.push({ type: 'heading', level: heading[1].length, text: heading[2] }); i += 1; continue; }
    if (RULE.test(line)) { out.push({ type: 'rule' }); i += 1; continue; }
    if (line.includes('|') && i + 1 < lines.length && TABLE_SEP.test(lines[i + 1]) && lines[i + 1].includes('-')) {
      const head = cells(line);
      const rows = [];
      i += 2;
      while (i < lines.length && lines[i].trim() && lines[i].includes('|')) { rows.push(cells(lines[i])); i += 1; }
      out.push({ type: 'table', head, rows });
      continue;
    }
    if (QUOTE.test(line)) {
      const body = [];
      while (i < lines.length && QUOTE.test(lines[i])) { body.push(QUOTE.exec(lines[i])[1]); i += 1; }
      out.push({ type: 'quote', text: body.join('\n') });
      continue;
    }
    const bullet = BULLET.exec(line);
    if (bullet) {
      const ordered = /\d/.test(bullet[2]);
      const items = [];
      while (i < lines.length) {
        const b = BULLET.exec(lines[i]);
        if (b && /\d/.test(b[2]) === ordered) {
          items.push({ depth: Math.min(3, Math.floor(b[1].replace(/\t/g, '  ').length / 2)), text: b[3] });
          i += 1;
        } else if (lines[i].trim() && /^\s+/.test(lines[i]) && items.length) {
          // An indented line carries its item on.
          items[items.length - 1].text += `\n${lines[i].trim()}`;
          i += 1;
        } else break;
      }
      out.push({ type: 'list', ordered, items });
      continue;
    }
    const para = [];
    while (i < lines.length && lines[i].trim() && !FENCE.test(lines[i]) && !HEADING.test(lines[i])
      && !RULE.test(lines[i]) && !QUOTE.test(lines[i]) && !(BULLET.test(lines[i]) && para.length === 0)) {
      // A list straight after a line of text starts the list.
      if (para.length && BULLET.test(lines[i])) break;
      para.push(lines[i]);
      i += 1;
    }
    out.push({ type: 'para', text: para.join('\n') });
  }
  return out;
}
