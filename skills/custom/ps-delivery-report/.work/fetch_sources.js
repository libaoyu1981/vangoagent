const fs = require('fs');
const path = require('path');

const {
  LOG_DIR,
  getOracle,
  outputDirFromOption,
  buildSql,
  checkReachable,
  getConnection,
  stamp,
  dateStamp,
  relativeToRoot,
  csvField,
} = require('./lib');

const QUERIES = [
  {
    key: 'order_plan',
    label: '门店订货计划明细',
    file: '门店订货计划明细.txt',
  },
  {
    key: 'sales_out',
    label: '销售出库明细',
    file: '销售出库明细.txt',
  },
];

function parseArgs(argv) {
  const opts = {
    queries: 'all',
    format: 'csv',
    dryRun: false,
    fetchSize: Number(process.env.PS_FETCH_SIZE || 10000),
  };
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === '--dry-run') {
      opts.dryRun = true;
      continue;
    }
    if (!arg.startsWith('--')) throw new Error(`未知参数: ${arg}`);
    const key = arg.slice(2);
    const next = argv[i + 1];
    if (!next || next.startsWith('--')) throw new Error(`参数 ${arg} 缺少值`);
    i++;
    if (key === 'start') opts.start = next;
    else if (key === 'end') opts.end = next;
    else if (key === 'store') opts.store = next;
    else if (key === 'queries') opts.queries = next;
    else if (key === 'format') opts.format = next;
    else if (key === 'outdir') opts.outdir = next;
    else if (key === 'fetch-size') opts.fetchSize = Number(next);
    else throw new Error(`未知参数: ${arg}`);
  }
  const range = defaultPreviousMonthRange();
  opts.start = opts.start || range.start;
  opts.end = opts.end || range.end;
  validateDate(opts.start, '--start');
  validateDate(opts.end, '--end');
  if (!['csv', 'xlsx', 'both'].includes(opts.format)) {
    throw new Error('--format 只允许 csv、xlsx、both');
  }
  if (!Number.isFinite(opts.fetchSize) || opts.fetchSize <= 0) {
    throw new Error('--fetch-size 必须是正整数');
  }
  return opts;
}

function validateDate(value, name) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    throw new Error(`${name} 日期格式应为 YYYY-MM-DD`);
  }
}

function defaultPreviousMonthRange() {
  const now = new Date();
  const firstOfThisMonth = new Date(now.getFullYear(), now.getMonth(), 1);
  const lastOfPrevMonth = new Date(firstOfThisMonth.getTime() - 24 * 3600 * 1000);
  const firstOfPrevMonth = new Date(lastOfPrevMonth.getFullYear(), lastOfPrevMonth.getMonth(), 1);
  return {
    start: fmtDate(firstOfPrevMonth),
    end: fmtDate(lastOfPrevMonth),
  };
}

function fmtDate(d) {
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

function selectedQueries(value) {
  if (value === 'all') return QUERIES;
  const keys = new Set(value.split(',').map((v) => v.trim()).filter(Boolean));
  const picked = QUERIES.filter((q) => keys.has(q.key) || keys.has(q.label));
  if (picked.length !== keys.size) {
    throw new Error(`--queries 包含未知项。可选: all, ${QUERIES.map((q) => q.key).join(', ')}`);
  }
  return picked;
}

function safeFilePart(value) {
  return String(value).replace(/[<>:"/\\|?*\x00-\x1F]/g, '_');
}

function makeBaseName(query, opts, runStamp) {
  const range = `${dateStamp(opts.start)}-${dateStamp(opts.end)}`;
  const store = opts.store ? `_门店${safeFilePart(opts.store)}` : '';
  return `${query.label}_${range}${store}_${runStamp}`;
}

// 覆盖式导出：某条查询写入成功后，删除该查询的历史导出文件（任意日期范围/时间戳/格式），
// 仅保留本次刚写出的最新文件；不做备份。先写新文件、后删旧文件，避免取数失败时丢数据。
function cleanupOlderExports(outDir, query, keepOutputs) {
  const keep = new Set(keepOutputs.map((o) => path.resolve(o.file).toLowerCase()));
  let names;
  try {
    names = fs.readdirSync(outDir);
  } catch (err) {
    return 0;
  }
  const prefix = `${query.label}_`;
  let removed = 0;
  for (const name of names) {
    if (!name.startsWith(prefix) || !/\.(csv|xlsx)$/i.test(name)) continue;
    const full = path.join(outDir, name);
    if (keep.has(path.resolve(full).toLowerCase())) continue;
    try {
      fs.unlinkSync(full);
      removed++;
    } catch (err) {}
  }
  if (removed) {
    console.log(`[${query.key}] 清理历史导出: 删除 ${removed} 个旧文件（仅保留本次最新，不做备份）`);
  }
  return removed;
}

async function exportCsv(rs, columns, outPath, fetchSize, label) {
  const out = fs.createWriteStream(outPath, { encoding: 'utf8' });
  out.write('﻿');
  out.write(columns.map(csvField).join(',') + '\r\n');
  let rows = 0;
  for (;;) {
    const batch = await rs.getRows(fetchSize);
    if (!batch.length) break;
    let chunk = '';
    for (const row of batch) chunk += row.map(csvField).join(',') + '\r\n';
    out.write(chunk);
    rows += batch.length;
    console.log(`  [${label}] ${rows} rows...`);
  }
  await new Promise((resolve, reject) => {
    out.end(resolve);
    out.on('error', reject);
  });
  return rows;
}

async function exportXlsx(rs, columns, outPath, fetchSize, label) {
  let ExcelJS;
  try {
    ExcelJS = require('exceljs');
  } catch (err) {
    throw new Error('缺少依赖 exceljs，无法导出 xlsx。请运行 npm --prefix .work install，或改用 --format csv。');
  }
  const workbook = new ExcelJS.stream.xlsx.WorkbookWriter({
    filename: outPath,
    useStyles: false,
    useSharedStrings: false,
  });
  const sheet = workbook.addWorksheet('data');
  sheet.addRow(columns).commit();
  let rows = 0;
  for (;;) {
    const batch = await rs.getRows(fetchSize);
    if (!batch.length) break;
    for (const row of batch) sheet.addRow(row).commit();
    rows += batch.length;
    console.log(`  [${label}] ${rows} rows...`);
  }
  sheet.commit();
  await workbook.commit();
  return rows;
}

async function runQuery(conn, query, sql, opts, outDir, runStamp) {
  const baseName = makeBaseName(query, opts, runStamp);
  const oracle = getOracle();
  const result = await conn.execute(sql, {}, {
    resultSet: true,
    outFormat: oracle.OUT_FORMAT_ARRAY,
    fetchArraySize: opts.fetchSize,
    prefetchRows: opts.fetchSize,
    fetchAsString: [oracle.DATE],
  });
  const columns = result.metaData.map((m) => m.name);
  const outputs = [];
  try {
    if (opts.format === 'csv' || opts.format === 'both') {
      const csvPath = path.join(outDir, `${baseName}.csv`);
      console.log(`[${query.key}] CSV -> ${relativeToRoot(csvPath)}`);
      const rows = await exportCsv(result.resultSet, columns, csvPath, opts.fetchSize, query.key);
      outputs.push({ format: 'csv', rows, file: csvPath });
    }
    if (opts.format === 'xlsx' || opts.format === 'both') {
      if (outputs.length > 0) {
        await result.resultSet.close();
        return runQuery(conn, query, sql, { ...opts, format: 'xlsx' }, outDir, runStamp)
          .then((extra) => outputs.concat(extra));
      }
      const xlsxPath = path.join(outDir, `${baseName}.xlsx`);
      console.log(`[${query.key}] XLSX -> ${relativeToRoot(xlsxPath)}`);
      const rows = await exportXlsx(result.resultSet, columns, xlsxPath, opts.fetchSize, query.key);
      outputs.push({ format: 'xlsx', rows, file: xlsxPath });
    }
  } finally {
    try { await result.resultSet.close(); } catch (err) {}
  }
  return outputs;
}

function writeDryRunSql(query, sql, opts, runStamp) {
  fs.mkdirSync(LOG_DIR, { recursive: true });
  const baseName = makeBaseName(query, opts, runStamp);
  const file = path.join(LOG_DIR, `${baseName}.sql`);
  fs.writeFileSync(file, sql + '\n', 'utf8');
  console.log(`[dry-run] ${query.key} -> ${relativeToRoot(file)}`);
}

// 单条查询：自建独立只读连接 -> 执行 -> 导出 -> 关闭连接。
// 每条查询用各自的连接，便于两条 SQL 真正并行（同一连接的语句会被串行化）。
async function fetchOne(item, opts, outDir, runStamp) {
  const startMs = process.hrtime.bigint();
  const { conn, via } = await getConnection();
  console.log(`[${item.query.key}] connected via ${via}; schema=xybxl`);
  try {
    console.log(`[${item.query.key}] start`);
    const outputs = await runQuery(conn, item.query, item.sql, opts, outDir, runStamp);
    cleanupOlderExports(outDir, item.query, outputs);
    const secs = Number(process.hrtime.bigint() - startMs) / 1e9;
    console.log(`[${item.query.key}] done in ${secs.toFixed(1)}s`);
    return outputs;
  } finally {
    await conn.close().catch(() => {});
  }
}

(async () => {
  const opts = parseArgs(process.argv.slice(2));
  const outDir = outputDirFromOption(opts.outdir);
  const queries = selectedQueries(opts.queries);
  const runStamp = stamp();
  fs.mkdirSync(outDir, { recursive: true });

  console.log(`日期范围: ${opts.start} 至 ${opts.end}`);
  console.log(`查询: ${queries.map((q) => q.key).join(', ')}`);
  console.log(`导出格式: ${opts.format}`);

  const sqlList = queries.map((query) => ({
    query,
    sql: buildSql(query.file, opts),
  }));

  if (opts.dryRun) {
    for (const item of sqlList) writeDryRunSql(item.query, item.sql, opts, runStamp);
    return;
  }

  const reach = await checkReachable();
  if (!reach.ok) {
    console.error(`FETCH FAILED: ${reach.err}`);
    process.exit(2);
  }

  // 并行导出：每条查询各开一个独立只读连接，整体耗时≈最慢的单条查询。
  console.log(`并行取数: ${sqlList.length} 个查询（各用独立只读连接）`);
  const wallStart = process.hrtime.bigint();
  const settled = await Promise.allSettled(
    sqlList.map((item) => fetchOne(item, opts, outDir, runStamp))
  );

  const summary = [];
  const failures = [];
  settled.forEach((res, i) => {
    const q = sqlList[i].query;
    if (res.status === 'fulfilled') {
      for (const output of res.value) {
        summary.push({
          query: q.key,
          format: output.format,
          rows: output.rows,
          file: relativeToRoot(output.file),
        });
      }
    } else {
      const msg = res.reason && res.reason.message ? res.reason.message : String(res.reason);
      failures.push({ query: q.key, error: msg });
    }
  });

  const wallSecs = Number(process.hrtime.bigint() - wallStart) / 1e9;
  console.log(`DONE in ${wallSecs.toFixed(1)}s`);
  for (const item of summary) {
    console.log(`  ${item.query} ${item.format}: ${item.rows} rows -> ${item.file}`);
  }
  if (failures.length) {
    for (const f of failures) console.error(`  FAILED ${f.query}: ${f.error}`);
    throw new Error(`${failures.length}/${sqlList.length} 个查询失败`);
  }
})().catch((err) => {
  console.error(`FETCH FAILED: ${err.message}`);
  process.exit(1);
});
