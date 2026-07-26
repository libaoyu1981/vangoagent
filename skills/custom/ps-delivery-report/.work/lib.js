const fs = require('fs');
const path = require('path');
const net = require('net');

let oracledb;
try {
  oracledb = require('oracledb');
} catch (err) {
  oracledb = null;
}

const ROOT = process.env.PS_ROOT ? path.resolve(process.env.PS_ROOT) : path.resolve(__dirname, '..');
const SQL_DIR = path.join(ROOT, '配送ERP导出sql');
const DEFAULT_OUT_DIR = path.join(ROOT, '配送导出结果');
const LOG_DIR = path.join(ROOT, '.work', 'logs');

// 配送 两条 SQL 中出现的 ERP 表/视图，统一补 xybxl. schema 前缀。
// 会话本身也会 ALTER SESSION SET CURRENT_SCHEMA = xybxl，双保险。
const KNOWN_SCHEMA_OBJECTS = [
  'dealgoodsplantemp',
  'dealgoodsplan',
  'operators',
  'gl_ryk',
  'yw_kck',
  'dataitem',
  'subphk',
  'phk',
  'gl_dept',
  'organization',
  'gl_custom',
  'gl_stock',
  'wmsshipinfo',
  'bidtype',
  'kclb',
  'vwfh',
];

function assertRelativeOption(name, value) {
  if (value && path.isAbsolute(value)) {
    throw new Error(`${name} 不允许使用绝对路径: ${value}`);
  }
}

function outputDirFromOption(value) {
  assertRelativeOption('--outdir', value);
  return value ? path.join(ROOT, value) : DEFAULT_OUT_DIR;
}

// 可逆解密 dbcfg.json 里 "enc:" 前缀的密码（AES-256-CBC，随包密钥；明文值原样返回）。
// 注意：密钥随脚本分发 = 混淆，非强加密；会读代码者可解出。真正防线是只读账号 + 数据库白名单。
function _decPwd(v){ if(typeof v!=='string'||!v.startsWith('enc:'))return v; const _c=require('crypto'); const _k=_c.createHash('sha256').update('arkclaw::dbcfg::v1','utf8').digest(); const _r=Buffer.from(v.slice(4),'base64'); const _d=_c.createDecipheriv('aes-256-cbc',_k,_r.subarray(0,16)); return Buffer.concat([_d.update(_r.subarray(16)),_d.final()]).toString('utf8'); }

function loadConfig() {
  const cfgPath = path.join(__dirname, 'dbcfg.json');
  let cfg = {};
  if (fs.existsSync(cfgPath)) {
    cfg = JSON.parse(fs.readFileSync(cfgPath, 'utf8'));
  }
  cfg.jdbcUrl = process.env.PS_DB_JDBC_URL || cfg.jdbcUrl;
  cfg.host = process.env.PS_DB_HOST || cfg.host;
  cfg.port = process.env.PS_DB_PORT || cfg.port;
  cfg.sidOrService = process.env.PS_DB_NAME || cfg.sidOrService;
  cfg.user = process.env.PS_DB_USER || cfg.user;
  cfg.password = process.env.PS_DB_PASSWORD || _decPwd(cfg.password);
  cfg.schema = (process.env.PS_DB_SCHEMA || cfg.schema || 'xybxl').toLowerCase();

  if (cfg.jdbcUrl && (!cfg.host || !cfg.port || !cfg.sidOrService)) {
    Object.assign(cfg, parseJdbcUrl(cfg.jdbcUrl));
  }
  for (const key of ['host', 'port', 'sidOrService', 'user', 'password', 'schema']) {
    if (!cfg[key]) throw new Error(`数据库配置缺少 ${key}`);
  }
  cfg.port = Number(cfg.port);
  return cfg;
}

function parseJdbcUrl(url) {
  let m = String(url).match(/@([^:/]+):(\d+):([^/?\s]+)/);
  if (m) return { host: m[1], port: Number(m[2]), sidOrService: m[3] };
  m = String(url).match(/@\/\/([^:/]+):(\d+)\/([^/?\s]+)/);
  if (m) return { host: m[1], port: Number(m[2]), sidOrService: m[3] };
  throw new Error('无法解析 jdbcUrl，请改用 host/port/sidOrService 配置');
}

const cfg = loadConfig();

function getOracle() {
  if (!oracledb) {
    throw new Error('缺少依赖 oracledb。请运行 npm --prefix .work install 安装本项目依赖。');
  }
  return oracledb;
}

function decodeSmart(buf) {
  let utf8 = buf.toString('utf8');
  if (!utf8.includes('�')) return stripBom(utf8);
  try {
    return stripBom(new TextDecoder('gbk').decode(buf));
  } catch (err) {
    return stripBom(utf8);
  }
}

function stripBom(text) {
  return text.replace(/^﻿/, '');
}

function readTextSmart(file) {
  return decodeSmart(fs.readFileSync(file));
}

// 清洗从业务系统复制出来的 SQL：统一换行、把全角符号换回半角、去掉行尾分号。
function normalizeSql(sql) {
  return sql
    .replace(/\r\n/g, '\n')
    .replace(/，/g, ',')
    .replace(/（/g, '(')
    .replace(/）/g, ')')
    .replace(/；/g, ';')
    .replace(/\b(inner\s+join|left\s+join|right\s+join|full\s+join|join|from)\s*\(/gi, '$1 (')
    .replace(/;\s*$/g, '')
    .trim();
}

function replaceAll(text, needle, value) {
  return text.split(needle).join(value);
}

function sqlTextValue(value) {
  return String(value == null ? '' : value).replace(/'/g, "''");
}

function applyTemplate(sql, params) {
  let out = sql;
  out = replaceAll(out, '[起始日期]', sqlTextValue(params.start));
  out = replaceAll(out, '[结束日期]', sqlTextValue(params.end));
  out = replaceAll(out, '[门店编号]', sqlTextValue(params.store || ''));
  return out;
}

function qualifyKnownObjects(sql, schema = cfg.schema) {
  const names = KNOWN_SCHEMA_OBJECTS
    .slice()
    .sort((a, b) => b.length - a.length)
    .map(escapeRegExp)
    .join('|');
  const re = new RegExp(`(^|[^\\w.])(${names})(?![\\w])`, 'gi');
  return sql.replace(re, (match, lead, name) => `${lead}${schema}.${name}`);
}

function escapeRegExp(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function stripLeadingComments(sql) {
  let s = sql.trim();
  for (;;) {
    const before = s;
    s = s.replace(/^--[^\n]*(\n|$)/, '').trimStart();
    s = s.replace(/^\/\*[\s\S]*?\*\//, '').trimStart();
    if (s === before) return s;
  }
}

function assertSelectOnly(sql) {
  const s = stripLeadingComments(sql).toLowerCase();
  if (!/^(select|with)\b/.test(s)) {
    throw new Error('只允许执行 SELECT/WITH 查询');
  }
  const banned = /\b(insert|update|delete|merge|create|drop|truncate|alter|grant|revoke|commit|rollback|execute|exec|call)\b/i;
  if (banned.test(s)) {
    throw new Error('SQL 中包含非只读关键字，已拒绝执行');
  }
}

function buildSql(fileName, params) {
  const file = path.join(SQL_DIR, fileName);
  let sql = readTextSmart(file);
  sql = normalizeSql(sql);
  sql = applyTemplate(sql, params);
  sql = qualifyKnownObjects(sql, cfg.schema);
  assertSelectOnly(sql);
  return sql;
}

function buildConnectString(kind) {
  const connectTimeout = Number(process.env.PS_CONNECT_TIMEOUT || 20);
  const sdu = Number(process.env.PS_SDU || 1048576);
  const desc = [
    `(CONNECT_TIMEOUT=${connectTimeout})`,
    '(TRANSPORT_CONNECT_TIMEOUT=10)',
    '(RETRY_COUNT=0)',
  ];
  if (sdu > 0) desc.push(`(SDU=${sdu})`);
  return `(DESCRIPTION=${desc.join('')}(ADDRESS=(PROTOCOL=TCP)(HOST=${cfg.host})(PORT=${cfg.port}))(CONNECT_DATA=(${kind}=${cfg.sidOrService})))`;
}

function checkReachable(timeoutMs) {
  const ms = timeoutMs || Number(process.env.PS_CONNECT_TIMEOUT || 15) * 1000;
  return new Promise((resolve) => {
    const socket = new net.Socket();
    let done = false;
    const finish = (ok, err) => {
      if (done) return;
      done = true;
      socket.destroy();
      resolve({ ok, err });
    };
    socket.setTimeout(ms);
    socket.once('connect', () => finish(true));
    socket.once('timeout', () => finish(false, `TCP 连接 ${cfg.host}:${cfg.port} 超时`));
    socket.once('error', (err) => finish(false, `TCP 连接 ${cfg.host}:${cfg.port} 失败: ${err.message}`));
    socket.connect(cfg.port, cfg.host);
  });
}

async function getConnection() {
  const oracle = getOracle();
  const variants = [
    ['SID', buildConnectString('SID')],
    ['SERVICE_NAME', buildConnectString('SERVICE_NAME')],
  ];
  let lastErr;
  for (const [tag, connectString] of variants) {
    try {
      const conn = await oracle.getConnection({
        user: cfg.user,
        password: cfg.password,
        connectString,
      });
      const callTimeout = Number(process.env.PS_CALL_TIMEOUT || 0);
      if (callTimeout > 0) conn.callTimeout = callTimeout * 1000;
      await conn.execute(`ALTER SESSION SET CURRENT_SCHEMA = ${cfg.schema}`).catch(() => {});
      await conn.execute("ALTER SESSION SET NLS_DATE_FORMAT = 'YYYY-MM-DD'").catch(() => {});
      await conn.execute('SET TRANSACTION READ ONLY').catch(() => {});
      return { conn, via: tag };
    } catch (err) {
      lastErr = err;
      if (!/ORA-12505|ORA-12514|ORA-12504|listener/i.test(err.message)) throw err;
    }
  }
  throw lastErr;
}

function stamp() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`;
}

function dateStamp(value) {
  return String(value).replace(/-/g, '');
}

function relativeToRoot(file) {
  return path.relative(ROOT, file).replace(/\\/g, '/');
}

function csvField(value) {
  if (value == null) return '';
  const text = value instanceof Date ? value.toISOString().slice(0, 10) : String(value);
  return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

module.exports = {
  ROOT,
  SQL_DIR,
  LOG_DIR,
  cfg,
  oracledb,
  getOracle,
  outputDirFromOption,
  buildSql,
  checkReachable,
  getConnection,
  stamp,
  dateStamp,
  relativeToRoot,
  csvField,
};
