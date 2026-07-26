const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');

const ROOT = path.resolve(__dirname, '..');
const OUT_DIR = path.join(ROOT, '配送导出结果');
const TMP_DIR = path.join(ROOT, '.work', 'tmp');
const AGG_FILE = path.join(TMP_DIR, 'aggregates.json');
const REPORT_FILE = path.join(OUT_DIR, '配送部样表.xlsx');
const NODE = process.execPath;

function usage() {
  return [
    'Usage:',
    '  node .work/run_delivery_report.js "计算2026年6月配送"',
    '  node .work/run_delivery_report.js --period 2026-06',
    'Options:',
    '  --period YYYY-MM       Report month.',
    '  --build-only           Skip Oracle aggregate fetch and build from .work/tmp/aggregates.json.',
    '  --fetch-only           Fetch aggregates only.',
    '  --export-verify        Also run export_verify.js after report build.',
  ].join('\n');
}

function parseArgs(argv) {
  const opts = {
    fetch: true,
    build: true,
    exportVerify: false,
    text: [],
  };
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (!arg.startsWith('--')) {
      opts.text.push(arg);
      continue;
    }
    if (arg === '--help' || arg === '-h') {
      opts.help = true;
      continue;
    }
    if (arg === '--build-only' || arg === '--skip-fetch') {
      opts.fetch = false;
      continue;
    }
    if (arg === '--fetch-only') {
      opts.fetch = true;
      opts.build = false;
      continue;
    }
    if (arg === '--export-verify') {
      opts.exportVerify = true;
      continue;
    }
    const next = argv[i + 1];
    if (!next || next.startsWith('--')) throw new Error(`${arg} requires a value`);
    i++;
    if (arg === '--period') opts.period = next;
    else throw new Error(`unknown option: ${arg}`);
  }
  return opts;
}

function pad2(n) {
  return String(n).padStart(2, '0');
}

function parsePeriod(opts) {
  const text = [opts.period || '', ...opts.text].join(' ').trim();
  const match = text.match(/(20\d{2})\s*年\s*(1[0-2]|0?[1-9])\s*月/u)
    || text.match(/(20\d{2})[-/.](1[0-2]|0?[1-9])\b/u);
  if (!match) {
    throw new Error(`missing delivery report month. Provide --period YYYY-MM or include YYYY年M月 in the request.\n${usage()}`);
  }
  return {
    year: Number(match[1]),
    month: Number(match[2]),
    source: opts.period ? 'period-option' : 'natural-language',
  };
}

function rel(file) {
  return path.relative(ROOT, file).replace(/\\/g, '/');
}

function ensureDirs() {
  fs.mkdirSync(OUT_DIR, { recursive: true });
  fs.mkdirSync(TMP_DIR, { recursive: true });
}

function backupFile(file, label) {
  if (!fs.existsSync(file)) return null;
  const backupDir = path.join(TMP_DIR, '_vango_backups');
  fs.mkdirSync(backupDir, { recursive: true });
  const backup = path.join(backupDir, `${path.basename(file)}.${label}.${process.pid}.bak`);
  fs.copyFileSync(file, backup);
  return backup;
}

function restoreBackup(file, backup) {
  if (backup && fs.existsSync(backup)) {
    fs.copyFileSync(backup, file);
  } else if (fs.existsSync(file)) {
    fs.rmSync(file, { force: true });
  }
}

function cleanupBackup(backup) {
  if (backup && fs.existsSync(backup)) {
    fs.rmSync(backup, { force: true });
  }
}

function runNode(label, script, args, options = {}) {
  const commandArgs = ['--max-old-space-size=4096', script, ...args];
  const env = { ...process.env, PS_ROOT: ROOT, ...(options.env || {}) };
  console.log(`[${label}] node ${path.relative(ROOT, script).replace(/\\/g, '/')} ${args.join(' ')}`);
  const result = spawnSync(NODE, commandArgs, {
    cwd: ROOT,
    env,
    stdio: options.capture ? ['ignore', 'pipe', 'pipe'] : 'inherit',
    encoding: options.capture ? 'utf8' : undefined,
    maxBuffer: 64 * 1024 * 1024,
    windowsHide: true,
  });
  if (result.error) throw result.error;
  if (options.capture) {
    if (result.stdout) process.stdout.write(result.stdout);
    if (result.stderr) process.stderr.write(result.stderr);
  }
  if (result.status !== 0) throw new Error(`${label} failed with exit code ${result.status}`);
  return {
    stdout: result.stdout || '',
    stderr: result.stderr || '',
  };
}

function assertJson(file) {
  if (!fs.existsSync(file) || fs.statSync(file).size < 10) {
    throw new Error(`json missing or too small: ${rel(file)}`);
  }
  return JSON.parse(fs.readFileSync(file, 'utf8'));
}

function assertXlsx(file) {
  if (!fs.existsSync(file) || fs.statSync(file).size < 1024) {
    throw new Error(`xlsx missing or too small: ${rel(file)}`);
  }
  const head = fs.readFileSync(file).subarray(0, 2).toString('utf8');
  if (head !== 'PK') throw new Error(`xlsx zip signature is invalid: ${rel(file)}`);
}

function walk(dir) {
  const out = [];
  if (!fs.existsSync(dir)) return out;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const file = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...walk(file));
    else out.push(file);
  }
  return out;
}

function verifyArtifacts() {
  return walk(OUT_DIR)
    .filter((file) => /\.(csv|xlsx)$/i.test(file))
    .filter((file) => !path.basename(file).startsWith('~'))
    .sort();
}

function collectSummary(period, aggregates, report, verifyFiles) {
  const salesGroups = Object.values(aggregates.sales || {})
    .reduce((sum, rows) => sum + Object.keys(rows || {}).length, 0);
  const orderGroups = Object.values(aggregates.order || {})
    .reduce((sum, rows) => sum + Object.keys(rows || {}).length, 0);
  const artifacts = [];
  if (report) artifacts.push(report);
  if (fs.existsSync(AGG_FILE)) artifacts.push(AGG_FILE);
  for (const file of verifyFiles) {
    if (file !== report && file !== AGG_FILE) artifacts.push(file);
  }
  return {
    skill: 'ps-delivery-report',
    period: `${period.year}-${pad2(period.month)}`,
    report_label: aggregates.reportLabel || `${period.year}年${period.month}月`,
    report_file: report ? rel(report) : null,
    aggregates_file: fs.existsSync(AGG_FILE) ? rel(AGG_FILE) : null,
    sales_group_count: salesGroups,
    order_group_count: orderGroups,
    artifacts: artifacts.map(rel),
  };
}

function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (opts.help) {
    console.log(usage());
    return;
  }
  ensureDirs();
  const period = parsePeriod(opts);
  const periodArg = `${period.year}-${pad2(period.month)}`;
  const reportLabel = `${period.year}年${period.month}月`;
  console.log(`ps-delivery-report period ${periodArg}; source=${period.source}`);

  let aggBackup = null;
  if (opts.fetch) {
    aggBackup = backupFile(AGG_FILE, 'aggregates');
    try {
      runNode('fetch_aggregates', path.join(__dirname, 'fetch_aggregates.js'), [periodArg]);
      assertJson(AGG_FILE);
    } catch (err) {
      restoreBackup(AGG_FILE, aggBackup);
      throw err;
    } finally {
      cleanupBackup(aggBackup);
    }
  } else {
    console.log('[fetch_aggregates] skipped: requested build-only');
    assertJson(AGG_FILE);
  }

  let report = null;
  let reportBackup = null;
  if (opts.build) {
    reportBackup = backupFile(REPORT_FILE, 'report');
    try {
      runNode('build_report', path.join(__dirname, 'build_report.js'), [reportLabel]);
      assertXlsx(REPORT_FILE);
      report = REPORT_FILE;
    } catch (err) {
      restoreBackup(REPORT_FILE, reportBackup);
      throw err;
    } finally {
      cleanupBackup(reportBackup);
    }
  } else {
    console.log('[build_report] skipped');
  }

  let verifyFiles = [];
  if (opts.exportVerify) {
    runNode('export_verify', path.join(__dirname, 'export_verify.js'), []);
    verifyFiles = verifyArtifacts();
  }

  const aggregates = assertJson(AGG_FILE);
  const summary = collectSummary(period, aggregates, report, verifyFiles);
  console.log(`DONE ps-delivery-report: report=${summary.report_file || '-'}, salesGroups=${summary.sales_group_count}, orderGroups=${summary.order_group_count}`);
  console.log(`VANGO_SKILL_RESULT_JSON: ${JSON.stringify(summary)}`);
}

try {
  main();
} catch (err) {
  console.error(`ps-delivery-report failed: ${err.message}`);
  process.exit(1);
}
