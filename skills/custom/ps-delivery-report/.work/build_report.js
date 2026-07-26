// 生成配送部月度报表：读取 .work/tmp/aggregates.json（三期聚合结果），
// 按需求文档口径计算 14 行 × 10 列指标，写入模板 配送导出结果/配送部样表.xlsx。
const fs = require('fs');
const path = require('path');
const ExcelJS = require('exceljs');
const { ROOT, relativeToRoot } = require('./lib');

const AGG = path.join(ROOT, '.work', 'tmp', 'aggregates.json');
const TEMPLATE = path.join(ROOT, '.work', 'templates', '配送部样表.template.xlsx');
const OUT = path.join(ROOT, '配送导出结果', '配送部样表.xlsx');

// 数据里的商品线取值（新商品线同名）
const CATS = ['品牌提升', '毛利贡献', '竞品', '一般', 'DTP产品', '院外产品', '集采产品'];

// 报表列 -> 由哪些商品线相加。新样表 B–M(12列)：
//  汇总块 B–F：C:E 数据区已合并，只写主格 C=「竞品+一般+其它」小计(D/E 为合并从属格，不写)；
//  明细块 G–M：7 个商品线各自独立。品毛贡(B) 沿用当前口径绕开留空(见 BYPASS_COLS)。
const COLS = [
  { col: 'B', name: '品毛贡', cats: ['品牌提升', '毛利贡献'] },
  { col: 'C', name: '竞品/一般/其它', cats: ['竞品', '一般', 'DTP产品', '院外产品', '集采产品'] },
  { col: 'F', name: '合计', cats: ['品牌提升', '毛利贡献', '竞品', '一般', 'DTP产品', '院外产品', '集采产品'] },
  { col: 'G', name: '品牌', cats: ['品牌提升'] },
  { col: 'H', name: '毛利贡献', cats: ['毛利贡献'] },
  { col: 'I', name: '竞品', cats: ['竞品'] },
  { col: 'J', name: '一般', cats: ['一般'] },
  { col: 'K', name: '集采', cats: ['集采产品'] },
  { col: 'L', name: 'DTP', cats: ['DTP产品'] },
  { col: 'M', name: '院外', cats: ['院外产品'] },
];

function sumCols(perCat) {
  // perCat: {商品线: number} -> {col: number}
  const out = {};
  for (const c of COLS) out[c.col] = c.cats.reduce((s, cat) => s + (perCat[cat] || 0), 0);
  return out;
}

// 销售：某期各商品线 批发开单 价税合计
function salesPerCat(agg, period) {
  const m = agg.sales[period] || {};
  const out = {};
  for (const cat of CATS) out[cat] = m[cat] ? m[cat].amt : 0;
  return out;
}

// 订货：某期各商品线的 请货计划(条)=全部；请货计划完成=全部-未调拨已关闭
function orderPerCat(agg, period) {
  const m = agg.order[period] || {};
  const total = {}, done = {}, m2 = {};
  for (const cat of CATS) {
    const st = m[cat] || {};
    const all = Object.values(st).reduce((s, v) => s + v, 0);
    const closed = st['未调拨已关闭'] || 0;
    total[cat] = all;
    done[cat] = all - closed; // 方法1
    m2[cat] = (st['完全调拨'] || 0) + (st['部分调拨'] || 0) + (st['未调拨'] || 0); // 方法2 交叉校验
  }
  return { total, done, m2 };
}

function ratio(cur, prev) {
  // 环比/同比 = (cur - prev) / prev
  const out = {};
  for (const c of COLS) {
    const p = prev[c.col];
    out[c.col] = (p === 0 || p == null) ? null : (cur[c.col] - p) / p;
  }
  return out;
}

function rate(numer, denom) {
  const out = {};
  for (const c of COLS) {
    const d = denom[c.col];
    out[c.col] = (d === 0 || d == null) ? null : numer[c.col] / d;
  }
  return out;
}

(async () => {
  const agg = JSON.parse(fs.readFileSync(AGG, 'utf8'));
  const REPORT_MONTH = process.argv[2] || agg.reportLabel || '';

  // ---- 销售(年计划口径) ----
  const sCur = sumCols(salesPerCat(agg, 'current'));
  const sPrev = sumCols(salesPerCat(agg, 'prev'));
  const sYoy = sumCols(salesPerCat(agg, 'yoy'));

  // ---- 订货(请货计划口径) ----
  const oCur = orderPerCat(agg, 'current');
  const oPrev = orderPerCat(agg, 'prev');
  const oYoy = orderPerCat(agg, 'yoy');
  const qtyCur = sumCols(oCur.total);      // 请货计划(条) 本期
  const doneCur = sumCols(oCur.done);      // 请货计划完成 本期
  const donePrev = sumCols(oPrev.done);    // 请货计划环期
  const doneYoy = sumCols(oYoy.done);      // 请货计划同期

  // ---- 组装报表行 ----
  // 行4 年计划、行6 完成率：由年初定义/外部给定，不在取数范围内，程序不计算，
  // 保持空白，由用户手动上传填写（详见 AGENTS.md 计算口径）。
  const rows = {
    5: sCur,                       // 年计划完成
    7: sPrev,                      // 年计划环期
    8: ratio(sCur, sPrev),         // 年计划环比
    9: sYoy,                       // 年计划同期
    10: ratio(sCur, sYoy),         // 年计划同比
    11: qtyCur,                    // 请货计划(条)
    12: doneCur,                   // 请货计划完成
    13: rate(doneCur, qtyCur),     // 配送率
    14: donePrev,                  // 请货计划环期
    15: ratio(doneCur, donePrev),  // 请货计划环比
    16: doneYoy,                   // 请货计划同期
    17: ratio(doneCur, doneYoy),   // 请货计划同比
  };

  const AMOUNT_ROWS = new Set([5, 7, 9]); // 金额行，写出按万元显示
  const RATIO_ROWS = new Set([8, 10, 13, 15, 17]);
  const INT_ROWS = new Set([11, 12, 14, 16]);
  const WAN = 10000;
  const BYPASS_COLS = new Set(); // 无绕开列；品毛贡(B)=品牌提升+毛利贡献 正常计算

  // ---- 数字格式：程序统一强制「纯数值 2 位小数、无千位分隔符」，不再沿用模板的百分比/整数/千位符 ----
  // 全部数据格用 0.00：金额/条数 2 位小数且不带千位符(如 71264.00)；比率/完成率/配送率 普通数值2位
  // (非百分比，即 0.89 而非 88.94%)。存储值仍为全精度小数(金额存全精度万元、比率存分数)，仅显示强制 2 位。
  // 只改数字格式，其余样式(字体/对齐/行高/边框)仍沿用模板。
  const VALUE_NUMFMT = '0.00'; // 金额行(5/7/9)、条数行(11/12/14/16)：2位小数、无千位符
  const RATIO_NUMFMT = '0.00'; // 比率行(8/10/13/15/17)、完成率行(6)：普通数值2位

  // ---- 写入模板 ----
  const wb = new ExcelJS.Workbook();
  await wb.xlsx.readFile(TEMPLATE);
  const s = wb.worksheets[0]; // 新样表工作表名为「6月」，其 id 未必是 1，按索引取第一张

  s.getCell('A1').value = `配送部${REPORT_MONTH}报表`;

  // ---- 计算单元格写成「活公式」，选中即在公式栏显示计算规则 ----
  // 明细列(G..M 七个商品线)=纯数据；聚合列 B/C/F 与比率行(8/10/13/15/17)=Excel 公式(带缓存结果)。
  // 金额存全精度万元(不预四舍五入)，聚合/比率公式引用同列单元格，结果与显示(由程序强制 numFmt 2 位)完全自洽。
  const DETAIL_COLS = new Set(['G', 'H', 'I', 'J', 'K', 'L', 'M']); // 七个商品线明细：纯数据
  const AGG_FORMULA = { // 聚合列公式：品毛贡=品牌+毛利贡献；小计=竞品+一般+集采+DTP+院外；合计=品毛贡+小计
    B: (r) => `G${r}+H${r}`,
    C: (r) => `I${r}+J${r}+K${r}+L${r}+M${r}`,
    F: (r) => `B${r}+C${r}`,
  };
  const RATIO_FORMULA = { // 比率行公式：环比/同比=(本期-对比期)/对比期；配送率=完成/计划
    8: (c) => `(${c}5-${c}7)/${c}7`,
    10: (c) => `(${c}5-${c}9)/${c}9`,
    13: (c) => `${c}12/${c}11`,
    15: (c) => `(${c}12-${c}14)/${c}14`,
    17: (c) => `(${c}12-${c}16)/${c}16`,
  };

  const colLetters = COLS.map((c) => c.col);
  for (const [rowStr, vals] of Object.entries(rows)) {
    const r = Number(rowStr);
    for (const c of colLetters) {
      const cell = s.getCell(`${c}${r}`);
      if (BYPASS_COLS.has(c)) { cell.value = null; continue; } // 绕开列(现为空集)
      const raw = vals[c]; // 计算结果：金额=元/条数=条/比率=小数；null=无值(如分母为0)
      // 写值/公式；数字格式由程序统一强制「纯数值2位小数」(见 VALUE_NUMFMT/RATIO_NUMFMT)，其余样式沿用模板。
      if (RATIO_ROWS.has(r)) {
        // 比率格写活公式；分母为0(raw==null)则留空，避免 #DIV/0!。
        cell.value = raw == null ? null : { formula: RATIO_FORMULA[r](c), result: raw };
      } else {
        // 数据行(5/7/9金额、11/12/14/16条数)：金额存全精度万元(不预四舍五入，保证聚合相加精确)。
        const val = raw == null ? null : (AMOUNT_ROWS.has(r) ? raw / WAN : raw);
        if (val == null) cell.value = null;
        else if (DETAIL_COLS.has(c)) cell.value = val; // 明细列：纯数据
        else cell.value = { formula: AGG_FORMULA[c](r), result: val }; // 聚合列 B/C/F：活公式
      }
      cell.numFmt = RATIO_ROWS.has(r) ? RATIO_NUMFMT : VALUE_NUMFMT; // 强制2位小数纯数值
    }
  }

  // ---- 完成率(行6) = 年计划完成(行5) / 年计划(行4)，为各列补活公式 ----
  // 完成率=完成/计划(与 B6 口径一致=X5/X4)。年计划(行4)为手动输入、build 不写；
  // B6 由用户在模板中手填(=B5/B4)，此处不覆盖，只给其余列补公式。
  // 用 IFERROR 兜住行4空值(否则 #DIV/0!)：年计划未填→显示空白，填了→自动算出，选中均显示计算规则。
  for (const c of colLetters) {
    s.getCell(`${c}6`).numFmt = RATIO_NUMFMT; // 完成率也统一为纯数值2位小数(含B6，仅改格式不动其公式)
    if (c === 'B') continue; // B6 保留用户手填公式
    const plan = s.getCell(`${c}4`).value; // 年计划(万元)，手动填，可能为空
    const done = rows[5][c];               // 年计划完成(元)
    const f6 = `IFERROR(${c}5/${c}4,"")`;
    s.getCell(`${c}6`).value = (typeof plan === 'number' && plan !== 0 && done != null)
      ? { formula: f6, result: (done / WAN) / plan }
      : { formula: f6 };
  }

  // ---- 样式：仅强制数字格式，其余不动 ----
  // 数字格式由程序统一设为「纯数值2位小数」(金额/条数 #,##0.00、比率/完成率 0.00)；
  // 字体/对齐/行高/边框等仍由用户手动整理的样表决定，程序不动。

  // 令 Excel 打开时重算全部公式：既保证「结果为0」的公式格(exceljs 不写缓存值)也显示计算值，
  // 也让用户手改明细后 合计/小计/比率 自动更新。
  wb.calcProperties.fullCalcOnLoad = true;
  await wb.xlsx.writeFile(OUT);

  // ---- 控制台打印，便于核对 ----
  const fmt = (r, v) => v == null ? '—' : (RATIO_ROWS.has(r) ? (v * 100).toFixed(2) + '%' : (AMOUNT_ROWS.has(r) ? (v / WAN).toFixed(2) : String(v)));
  const label = { 4: '年计划', 5: '年计划完成', 6: '完成率', 7: '年计划环期', 8: '年计划环比', 9: '年计划同期', 10: '年计划同比', 11: '请货计划(条)', 12: '请货计划完成', 13: '配送率', 14: '请货计划环期', 15: '请货计划环比', 16: '请货计划同期', 17: '请货计划同比' };
  console.log('停购标志口径:', agg.stopFlagExclude ? '停购标志≠1(排除停购品)' : '停购标志=1(照字面)', '| 金额单位: 万元 | 品毛贡(B)=品牌+毛利贡献 | 年计划(行4)/完成率(行6): 留空待用户手动上传');
  console.log('列: ' + COLS.map((c) => c.name).join(' | '));
  for (const rowStr of Object.keys(rows)) {
    const r = Number(rowStr);
    console.log(`[行${r} ${label[r]}] ` + colLetters.map((c) => BYPASS_COLS.has(c) ? '绕开' : `${fmt(r, rows[r][c])}`).join(' | '));
  }
  // 方法1 vs 方法2 交叉校验(本期)
  const m2 = sumCols(oCur.m2);
  const diff = colLetters.filter((c) => doneCur[c] !== m2[c]).map((c) => `${c}:${doneCur[c]}vs${m2[c]}`);
  console.log('\n请货计划完成 方法1(全部-未调拨已关闭) vs 方法2(完全+部分+未调拨) 差异:', diff.length ? diff.join(', ') : '完全一致');
  console.log(`\n报表已写入 -> ${relativeToRoot(OUT)}`);
})().catch((e) => { console.error('BUILD FAILED:', e.message, e.stack); process.exit(1); });
