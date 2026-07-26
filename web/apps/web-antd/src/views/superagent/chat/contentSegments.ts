export type ColumnAlign = 'center' | 'left' | 'right';
export type InferredColumnType = 'date' | 'number' | 'percent' | 'text';

export interface MarkdownTableBlock {
  align: ColumnAlign[];
  columns: string[];
  id: string;
  inferredColumnTypes: InferredColumnType[];
  rows: string[][];
  sourceMarkdown: string;
  title?: string;
}

export interface InsightBlock {
  content: string;
  id: string;
  title: string;
}

export interface ContentSegment {
  content?: string;
  id?: string;
  insights?: InsightBlock[];
  option?: Record<string, any>;
  table?: MarkdownTableBlock;
  title?: string;
  type:
    | 'chart'
    | 'chart-loading'
    | 'insight-grid'
    | 'section-title'
    | 'table'
    | 'table-loading'
    | 'text';
}

export interface ParseSegmentsOptions {
  streaming?: boolean;
}

function skipString(input: string, start: number): number {
  const quote = input[start];
  let escaped = false;
  for (let i = start + 1; i < input.length; i += 1) {
    const ch = input[i];
    if (escaped) {
      escaped = false;
      continue;
    }
    if (ch === '\\') {
      escaped = true;
      continue;
    }
    if (ch === quote) return i + 1;
  }
  return input.length;
}

function scanFunctionValue(input: string, start: number): number {
  let bodyStart = -1;
  for (let i = start; i < input.length; i += 1) {
    const ch = input[i];
    if (ch === '"' || ch === "'") {
      i = skipString(input, i) - 1;
      continue;
    }
    if (ch === '{') {
      bodyStart = i;
      break;
    }
  }
  if (bodyStart === -1) return start;

  let depth = 0;
  for (let i = bodyStart; i < input.length; i += 1) {
    const ch = input[i];
    if (ch === '"' || ch === "'") {
      i = skipString(input, i) - 1;
      continue;
    }
    if (ch === '{') depth += 1;
    if (ch === '}') {
      depth -= 1;
      if (depth === 0) return i + 1;
    }
  }
  return start;
}

function isIdentifierPart(ch: string): boolean {
  return /[\w$]/.test(ch);
}

function findFunctionPropertyKeyStart(input: string, colonIndex: number): number {
  let cursor = colonIndex - 1;
  while (cursor >= 0 && /\s/.test(input[cursor] || '')) cursor -= 1;
  if (cursor < 0) return -1;

  const quote = input[cursor];
  if (quote === '"' || quote === "'") {
    for (let i = cursor - 1; i >= 0; i -= 1) {
      if (input[i] !== quote) continue;
      let slashCount = 0;
      for (let j = i - 1; j >= 0 && input[j] === '\\'; j -= 1) slashCount += 1;
      if (slashCount % 2 === 0) return i;
    }
    return -1;
  }

  while (cursor >= 0 && isIdentifierPart(input[cursor] || '')) cursor -= 1;
  const start = cursor + 1;
  return start < colonIndex ? start : -1;
}

function stripFunctionValuedProperties(input: string): string {
  let text = input;
  let searchFrom = 0;

  while (searchFrom < text.length) {
    const functionStart = text.indexOf('function', searchFrom);
    if (functionStart === -1) break;
    if (
      isIdentifierPart(text[functionStart - 1] || '') ||
      isIdentifierPart(text[functionStart + 'function'.length] || '')
    ) {
      searchFrom = functionStart + 'function'.length;
      continue;
    }

    let colon = functionStart - 1;
    while (colon >= 0 && /\s/.test(text[colon] || '')) colon -= 1;
    if (text[colon] !== ':') {
      searchFrom = functionStart + 'function'.length;
      continue;
    }

    const keyStart = findFunctionPropertyKeyStart(text, colon);
    if (keyStart === -1) {
      searchFrom = functionStart + 'function'.length;
      continue;
    }

    const valueEnd = scanFunctionValue(text, functionStart);
    if (valueEnd <= functionStart) {
      searchFrom = functionStart + 'function'.length;
      continue;
    }

    let removeStart = keyStart;
    let removeEnd = valueEnd;
    let prev = removeStart - 1;
    while (prev >= 0 && /\s/.test(text[prev] || '')) prev -= 1;
    let next = removeEnd;
    while (next < text.length && /\s/.test(text[next] || '')) next += 1;

    if (prev >= 0 && text[prev] === ',') {
      removeStart = prev;
    } else if (text[next] === ',') {
      removeEnd = next + 1;
    }

    text = `${text.slice(0, removeStart)}${text.slice(removeEnd)}`;
    searchFrom = removeStart;
  }

  return text;
}

export function parseEchartsOption(raw: string): null | Record<string, any> {
  const text = raw.trim();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    const withoutFunctions = stripFunctionValuedProperties(text);
    if (withoutFunctions === text) return null;
    try {
      return JSON.parse(withoutFunctions);
    } catch {
      return null;
    }
  }
}

function hashString(input: string): string {
  let hash = 0;
  for (let i = 0; i < input.length; i += 1) {
    hash = (hash * 31 + input.charCodeAt(i)) | 0;
  }
  return Math.abs(hash).toString(36);
}

function parsePipeRow(line: string): null | string[] {
  let text = line.trim();
  if (!text.includes('|')) return null;
  if (text.startsWith('|')) text = text.slice(1);
  if (text.endsWith('|')) text = text.slice(0, -1);
  const cells = text.split('|').map((cell) => cell.trim());
  return cells.length >= 2 ? cells : null;
}

function parseSeparator(line: string): null | ColumnAlign[] {
  const cells = parsePipeRow(line);
  if (!cells || cells.length < 2) return null;
  const align = cells.map((cell) => {
    const normalized = cell.replaceAll(' ', '');
    if (!/^:?-{3,}:?$/.test(normalized)) return null;
    if (normalized.startsWith(':') && normalized.endsWith(':')) return 'center';
    if (normalized.endsWith(':')) return 'right';
    return 'left';
  });
  return align.every(Boolean) ? (align as ColumnAlign[]) : null;
}

function normalizeRow(row: string[], length: number): string[] {
  return Array.from({ length }, (_, index) => row[index] ?? '');
}

function isFenceStart(line: string): boolean {
  return /^```/.test(line.trim());
}

function inferColumnType(values: string[]): InferredColumnType {
  const sample = values.map((value) => value.trim()).filter(Boolean).slice(0, 30);
  if (sample.length === 0) return 'text';
  const isPercent = (value: string) => /^-?\d{1,3}(?:,\d{3})*(?:\.\d+)?%$|^-?\d+(?:\.\d+)?%$/.test(value);
  const isNumber = (value: string) => /^-?\d{1,3}(?:,\d{3})*(?:\.\d+)?$|^-?\d+(?:\.\d+)?$/.test(value);
  const isDate = (value: string) =>
    /^\d{4}[-/年]\d{1,2}(?:[-/月]\d{1,2}日?)?$/.test(value) ||
    /^\d{4}年\d{1,2}月(?:\d{1,2}日)?$/.test(value);
  if (sample.every(isPercent)) return 'percent';
  if (sample.every(isNumber)) return 'number';
  if (sample.every(isDate)) return 'date';
  return 'text';
}

function alignForColumn(
  index: number,
  explicit: ColumnAlign | undefined,
  inferred: InferredColumnType,
): ColumnAlign {
  if (explicit && !(index === 0 && explicit === 'left')) return explicit;
  if (index === 0) return 'left';
  if (inferred === 'number' || inferred === 'percent') return 'right';
  if (inferred === 'date') return 'center';
  return 'left';
}

interface ParsedTable {
  end: number;
  reachedEnd: boolean;
  table: Omit<MarkdownTableBlock, 'id' | 'title'>;
}

function tryParseTableAt(lines: string[], start: number): null | ParsedTable {
  const columns = parsePipeRow(lines[start] ?? '');
  const separator = parseSeparator(lines[start + 1] ?? '');
  if (!columns || !separator) return null;

  const rows: string[][] = [];
  let cursor = start + 2;
  while (cursor < lines.length) {
    const line = lines[cursor] ?? '';
    if (!line.trim() || isFenceStart(line)) break;
    const row = parsePipeRow(line);
    if (!row) break;
    rows.push(normalizeRow(row, columns.length));
    cursor += 1;
  }

  const inferredColumnTypes = columns.map((_, columnIndex) =>
    inferColumnType(rows.map((row) => row[columnIndex] ?? '')),
  );
  const align = columns.map((_, columnIndex) =>
    alignForColumn(columnIndex, separator[columnIndex], inferredColumnTypes[columnIndex] ?? 'text'),
  );

  return {
    end: cursor,
    reachedEnd: cursor >= lines.length,
    table: {
      align,
      columns,
      inferredColumnTypes,
      rows,
      sourceMarkdown: lines.slice(start, cursor).join('\n'),
    },
  };
}

function looksLikeIncompleteTableTail(lines: string[], start: number): boolean {
  const current = parsePipeRow(lines[start] ?? '');
  if (!current) return false;
  const next = lines[start + 1];
  if (next === undefined) return true;
  if (!parsePipeRow(next)) return true;
  return !parseSeparator(next) && start >= lines.length - 3;
}

function stripMarkdownHeading(line: string): string {
  return line.trim().replace(/^#{1,6}\s+/, '').trim();
}

function isMarkdownHeading(line: string): boolean {
  return /^#{1,6}\s+\S/.test(line.trim());
}

function isLooseTitleCandidate(line: string): boolean {
  const trimmed = stripMarkdownHeading(line);
  if (!trimmed || trimmed.length > 36) return false;
  if (parsePipeRow(trimmed)) return false;
  if (/^[-*+]\s+/.test(trimmed) || /^\d+[.)、]\s+/.test(trimmed)) return false;
  if (/^>/.test(trimmed) || /^```/.test(trimmed)) return false;
  if (/[。；;,.?!？！]$/.test(trimmed)) return false;
  if (/^[📊📈📉📌✅⚠️🔎🔍💡]/u.test(trimmed)) return true;
  return /^[\p{Script=Han}A-Za-z0-9「」《》/（）()·\s-]{2,36}$/u.test(trimmed);
}

function titleText(line: string): string {
  return stripMarkdownHeading(line).replace(/[：:]$/, '').trim();
}

function extractTableTitle(buffer: string[]): string | undefined {
  let last = buffer.length - 1;
  while (last >= 0 && !buffer[last]?.trim()) last -= 1;
  if (last < 0) return undefined;
  const line = buffer[last] ?? '';
  if (!isMarkdownHeading(line) && !isLooseTitleCandidate(line)) return undefined;

  const title = titleText(line);
  buffer.splice(last);
  while (buffer.length > 0 && !buffer[buffer.length - 1]?.trim()) buffer.pop();
  return title;
}

function shouldRenderStandaloneTitle(lines: string[], index: number): boolean {
  const line = lines[index] ?? '';
  let next = index + 1;
  while (next < lines.length && !lines[next]?.trim()) next += 1;
  if (tryParseTableAt(lines, next)) return false;
  if (isMarkdownHeading(line)) return true;
  if (!isLooseTitleCandidate(line)) return false;

  const nextLine = lines[next] ?? '';
  if (!nextLine) return false;
  return (
    /^[-*+]\s+/.test(nextLine.trim()) ||
    /^\d+[.)、]\s+/.test(nextLine.trim()) ||
    /^>/.test(nextLine.trim()) ||
    Boolean(parsePipeRow(nextLine))
  );
}

function isBlockquoteLine(line: string): boolean {
  return /^>\s?/.test(line.trim());
}

function parseInsightGroup(lines: string[]): null | InsightBlock {
  const bodyLines = lines
    .map((line) => line.trim().replace(/^>\s?/, '').trim())
    .filter((line) => line && !/^\[!(?:NOTE|TIP|IMPORTANT|WARNING)\]/i.test(line));
  if (bodyLines.length === 0) return null;
  const first = bodyLines[0] ?? '';
  const match = /^\*\*(.+?)\*\*:?\s*(.*)$/.exec(first);
  if (!match) return null;
  const rest = [match[2] || '', ...bodyLines.slice(1)].filter(Boolean).join('\n');
  const title = match[1]?.trim() || '';
  if (!title) return null;
  return {
    content: rest,
    id: `ins-${hashString(`${title}\n${rest}`)}`,
    title,
  };
}

function tryParseInsightGridAt(
  lines: string[],
  start: number,
): null | { end: number; insights: InsightBlock[] } {
  const groups: InsightBlock[] = [];
  let cursor = start;

  while (cursor < lines.length && isBlockquoteLine(lines[cursor] ?? '')) {
    const groupLines: string[] = [];
    while (cursor < lines.length && isBlockquoteLine(lines[cursor] ?? '')) {
      groupLines.push(lines[cursor] ?? '');
      cursor += 1;
    }
    const insight = parseInsightGroup(groupLines);
    if (!insight) return null;
    groups.push(insight);

    const blankStart = cursor;
    while (cursor < lines.length && !(lines[cursor] ?? '').trim()) cursor += 1;
    if (!isBlockquoteLine(lines[cursor] ?? '')) {
      cursor = blankStart;
      break;
    }
  }

  return groups.length >= 2 ? { end: cursor, insights: groups.slice(0, 3) } : null;
}

function parseTextSegments(content: string, options: ParseSegmentsOptions): ContentSegment[] {
  const normalized = content.replaceAll('\r\n', '\n');
  const lines = normalized.split('\n');
  const segments: ContentSegment[] = [];
  const buffer: string[] = [];

  const flushText = () => {
    while (buffer.length > 0 && !buffer[0]?.trim()) buffer.shift();
    while (buffer.length > 0 && !buffer[buffer.length - 1]?.trim()) buffer.pop();
    const text = buffer.join('\n');
    buffer.length = 0;
    if (text.trim()) segments.push({ content: text, type: 'text' });
  };

  for (let i = 0; i < lines.length;) {
    const line = lines[i] ?? '';

    if (isFenceStart(line)) {
      const start = i;
      i += 1;
      while (i < lines.length && !isFenceStart(lines[i] ?? '')) i += 1;
      if (i < lines.length) i += 1;
      buffer.push(...lines.slice(start, i));
      continue;
    }

    const insight = tryParseInsightGridAt(lines, i);
    if (insight) {
      flushText();
      segments.push({
        id: `ig-${hashString(insight.insights.map((item) => item.id).join('|'))}`,
        insights: insight.insights,
        type: 'insight-grid',
      });
      i = insight.end;
      continue;
    }

    const table = tryParseTableAt(lines, i);
    if (table) {
      const title = extractTableTitle(buffer);
      flushText();
      const incompleteStreamingTable =
        options.streaming &&
        (table.reachedEnd || (table.table.rows.length === 0 && i >= lines.length - 3));
      if (incompleteStreamingTable) {
        segments.push({
          id: `tl-${hashString(table.table.sourceMarkdown)}`,
          title,
          type: 'table-loading',
        });
      } else {
        const sourceWithTitle = title
          ? `${title}\n${table.table.sourceMarkdown}`
          : table.table.sourceMarkdown;
        segments.push({
          table: {
            ...table.table,
            id: `tbl-${hashString(sourceWithTitle)}`,
            title,
          },
          type: 'table',
        });
      }
      i = incompleteStreamingTable && !table.reachedEnd ? lines.length : table.end;
      continue;
    }

    if (options.streaming && looksLikeIncompleteTableTail(lines, i)) {
      const title = extractTableTitle(buffer);
      flushText();
      segments.push({
        id: `tl-${hashString(lines.slice(i).join('\n'))}`,
        title,
        type: 'table-loading',
      });
      break;
    }

    if (shouldRenderStandaloneTitle(lines, i)) {
      flushText();
      segments.push({
        id: `title-${hashString(line)}`,
        title: titleText(line),
        type: 'section-title',
      });
      i += 1;
      continue;
    }

    buffer.push(line);
    i += 1;
  }

  flushText();
  return segments;
}

export function parseSegments(
  content: string,
  options: ParseSegmentsOptions = {},
): ContentSegment[] {
  if (!content) return [];
  const re = /```echarts\s*\n([\s\S]*?)```/g;
  const segs: ContentSegment[] = [];
  let last = 0;
  let match;
  while ((match = re.exec(content)) !== null) {
    if (match.index > last) {
      const beforeChart = stripTrailingOuterEchartsFence(content.slice(last, match.index));
      segs.push(...parseTextSegments(beforeChart, options));
    }
    const option = parseEchartsOption((match[1] ?? '').trim());
    segs.push(option ? { option, type: 'chart' } : { content: match[0], type: 'text' });
    last = consumeLeadingOuterEchartsFence(content, match.index + match[0].length);
  }
  if (last < content.length) {
    const tail = content.slice(last);
    const open = tail.indexOf('```echarts');
    if (open === -1) {
      segs.push(...parseTextSegments(tail, options));
    } else {
      if (open > 0) {
        segs.push(
          ...parseTextSegments(stripTrailingOuterEchartsFence(tail.slice(0, open)), options),
        );
      }
      segs.push({ type: 'chart-loading' });
    }
  }
  return segs.length > 0 ? segs : [{ content, type: 'text' }];
}

function stripTrailingOuterEchartsFence(text: string): string {
  return text.replace(/(?:\r?\n)?[ \t]*````+[ \t]*(?:\r?\n)?[ \t]*$/, '');
}

function consumeLeadingOuterEchartsFence(content: string, start: number): number {
  const match = /^[ \t]*(?:\r?\n)?[ \t]*````+[ \t]*(?:\r?\n)?/.exec(
    content.slice(start),
  );
  return match ? start + match[0].length : start;
}

function escapeDelimited(value: string, delimiter: ',' | '\t'): string {
  const text = value ?? '';
  if (delimiter === '\t') return text.replaceAll('\t', ' ').replaceAll(/\r?\n/g, ' ');
  return /[\n\r",]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}

export function serializeTableCsv(table: MarkdownTableBlock, bom = false): string {
  const lines = [
    table.columns.map((cell) => escapeDelimited(cell, ',')).join(','),
    ...table.rows.map((row) => row.map((cell) => escapeDelimited(cell, ',')).join(',')),
  ];
  return `${bom ? '\uFEFF' : ''}${lines.join('\n')}`;
}

export function serializeTableTsv(table: MarkdownTableBlock): string {
  return [
    table.columns.map((cell) => escapeDelimited(cell, '\t')).join('\t'),
    ...table.rows.map((row) => row.map((cell) => escapeDelimited(cell, '\t')).join('\t')),
  ].join('\n');
}

function escapeMarkdownCell(value: string): string {
  return value.replaceAll('|', '\\|').replaceAll(/\r?\n/g, '<br>');
}

export function serializeTableMarkdown(table: MarkdownTableBlock): string {
  const alignment = table.align.map((align) => {
    if (align === 'center') return ':---:';
    if (align === 'right') return '---:';
    return '---';
  });
  const rows = [
    `| ${table.columns.map(escapeMarkdownCell).join(' | ')} |`,
    `| ${alignment.join(' | ')} |`,
    ...table.rows.map((row) => `| ${row.map(escapeMarkdownCell).join(' | ')} |`),
  ];
  return [table.title ? `### ${table.title}` : '', rows.join('\n')]
    .filter(Boolean)
    .join('\n\n');
}
