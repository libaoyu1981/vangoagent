// 把 .work/tmp/aggregates.json 的三期聚合结果导成小 CSV，便于手动核对报表。
// 输出到 配送导出结果/ ：
//   核对_销售按商品线_<月>.csv   —— 批发开单 价税合计/条数
//   核对_订货按新商品线_<月>.csv —— 请货计划(条)/各执行状态/完成
const fs = require('fs');
const path = require('path');
const { ROOT, cfg, relativeToRoot } = require('./lib');

const AGG = path.join(ROOT, '.work', 'tmp', 'aggregates.json');
const OUT_DIR = path.join(ROOT, '配送导出结果');
const CATS = ['品牌提升', '毛利贡献', '竞品', '一般', 'DTP产品', '院外产品', '集采产品'];
const STATES = ['完全调拨', '部分调拨', '未调拨', '登缺货未调拨', '未调拨已关闭', '商品部计划驳回'];

function csv(rows) {
  return '﻿' + rows.map((r) => r.map((v) => {
    const t = v == null ? '' : String(v);
    return /[",\r\n]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t;
  }).join(',')).join('\r\n') + '\r\n';
}

const agg = JSON.parse(fs.readFileSync(AGG, 'utf8'));
const label = agg.reportLabel || '';
const P = agg.periods;
const tag = (p) => `${p.start}~${p.end}`;

// ---- 销售：三期各商品线 价税合计(元/万元)+条数 ----
const sHead = ['商品线',
  `本期(${tag(P.current)})_价税合计_元`, `本期_万元`, `本期_条数`,
  `环期(${tag(P.prev)})_万元`, `同期(${tag(P.yoy)})_万元`];
const sRows = [sHead];
const sTot = { c: 0, cw: 0, cn: 0, p: 0, y: 0 };
for (const cat of CATS) {
  const c = agg.sales.current[cat] || { amt: 0, cnt: 0 };
  const p = agg.sales.prev[cat] || { amt: 0 };
  const y = agg.sales.yoy[cat] || { amt: 0 };
  sRows.push([cat, c.amt.toFixed(2), (c.amt / 1e4).toFixed(2), c.cnt, (p.amt / 1e4).toFixed(2), (y.amt / 1e4).toFixed(2)]);
  sTot.c += c.amt; sTot.cn += c.cnt; sTot.p += p.amt; sTot.y += y.amt;
}
sRows.push(['合计', sTot.c.toFixed(2), (sTot.c / 1e4).toFixed(2), sTot.cn, (sTot.p / 1e4).toFixed(2), (sTot.y / 1e4).toFixed(2)]);

// ---- 订货：本期各新商品线 各执行状态 + 请货计划(条)/完成，另附环期/同期完成 ----
const oHead = ['新商品线', '请货计划(条)', ...STATES, '请货计划完成', `环期(${tag(P.prev)})_完成`, `同期(${tag(P.yoy)})_完成`];
const oRows = [oHead];
const doneOf = (m) => { const o = {}; for (const cat of CATS) { const st = m[cat] || {}; const all = Object.values(st).reduce((s, v) => s + v, 0); o[cat] = all - (st['未调拨已关闭'] || 0); } return o; };
const donePrev = doneOf(agg.order.prev);
const doneYoy = doneOf(agg.order.yoy);
const oTot = { qty: 0, done: 0, dp: 0, dy: 0, st: {} };
for (const cat of CATS) {
  const st = agg.order.current[cat] || {};
  const all = Object.values(st).reduce((s, v) => s + v, 0);
  const done = all - (st['未调拨已关闭'] || 0);
  oRows.push([cat, all, ...STATES.map((s) => st[s] || 0), done, donePrev[cat], doneYoy[cat]]);
  oTot.qty += all; oTot.done += done; oTot.dp += donePrev[cat]; oTot.dy += doneYoy[cat];
  for (const s of STATES) oTot.st[s] = (oTot.st[s] || 0) + (st[s] || 0);
}
oRows.push(['合计', oTot.qty, ...STATES.map((s) => oTot.st[s] || 0), oTot.done, oTot.dp, oTot.dy]);

const m = label.replace(/[^0-9年月]/g, '') || 'x';
const f1 = path.join(OUT_DIR, `核对_销售按商品线_${m}.csv`);
const f2 = path.join(OUT_DIR, `核对_订货按新商品线_${m}.csv`);
fs.writeFileSync(f1, csv(sRows), 'utf8');
fs.writeFileSync(f2, csv(oRows), 'utf8');
console.log('报表月份:', label, '| schema:', cfg.schema);
console.log('已导出核对CSV:');
console.log('  ' + relativeToRoot(f1));
console.log('  ' + relativeToRoot(f2));
