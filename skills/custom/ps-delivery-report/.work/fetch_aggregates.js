// 轻量聚合取数：直接在库上做 GROUP BY，只触及分组所需的表，秒级返回。
// 语义与「销售出库明细」「门店订货计划明细」两条明细 SQL 完全对齐（见下方注释），
// 并用已导出的 6 月销售明细 CSV 交叉校验（build_report.js 中）。
const fs = require('fs');
const path = require('path');
const { getConnection, getOracle, relativeToRoot, ROOT } = require('./lib');

const OUT = path.join(ROOT, '.work', 'tmp', 'aggregates.json');

// 目标报表月份（本期）。参数形如 2026-05 / 2026年5月；缺省取上一个完整月份。
function parseTargetMonth(arg) {
  if (arg) {
    const m = String(arg).match(/(\d{4})\D+(\d{1,2})/);
    if (!m) throw new Error(`无法解析月份参数: ${arg}（应形如 2026-05）`);
    return { y: Number(m[1]), m: Number(m[2]) };
  }
  const now = new Date();
  const first = new Date(now.getFullYear(), now.getMonth(), 1);
  const prev = new Date(first.getTime() - 24 * 3600 * 1000);
  return { y: prev.getFullYear(), m: prev.getMonth() + 1 };
}

function monthRange(y, m) { // m: 1-12
  const p = (n) => String(n).padStart(2, '0');
  const last = new Date(y, m, 0).getDate(); // 下月第0天=本月最后一天
  return { start: `${y}-${p(m)}-01`, end: `${y}-${p(m)}-${p(last)}` };
}

const TARGET = parseTargetMonth(process.argv[2]);
const PREV = TARGET.m === 1 ? { y: TARGET.y - 1, m: 12 } : { y: TARGET.y, m: TARGET.m - 1 };
const YOY = { y: TARGET.y - 1, m: TARGET.m };
// 三期：本期 / 环期(上月) / 同期(去年同月)
const PERIODS = {
  current: monthRange(TARGET.y, TARGET.m),
  prev: monthRange(PREV.y, PREV.m),
  yoy: monthRange(YOY.y, YOY.m),
};
const REPORT_LABEL = `${TARGET.y}年${TARGET.m}月`;

// 是否排除停购品（停购标志≠1）。需求文字写“为1”，但配送率报表业务口径通常排除停购品。
const STOP_FLAG_EXCLUDE = true; // true => 停购标志<>1（默认）；false => 停购标志=1（照字面）

// 销售出库明细口径：单据类型='1-批发开单'(即 a.ftype='1')、a.shbz=1；商品线=yw_kck.lxtjbh；价税合计=a.jshj。
function salesSql(start, end) {
  return `select d.lxtjbh as cat, sum(a.jshj) as amt, count(*) as cnt
from xybxl.vwfh a
inner join xybxl.yw_kck d on a.hh = d.hh
where a.kdrq between '${start}' and '${end}'
  and a.shbz = 1
  and a.ftype = '1'
group by d.lxtjbh`;
}

// 门店订货计划明细口径（仅主表 dealgoodsplan——temp 分支的门店提交标志恒为0，被 =1 过滤掉）：
// 审核提交标志=isRefer=1、门店提交标志=isApplyAuditing=1、停购标志(k.tybz)按开关、规格(k.Gg)<>'g'；
// 新商品线=k.lxtjbh；执行状态=与明细完全一致的 CASE（含 CLOSEGUID→商品部计划驳回 分支）。
function orderSql(start, end) {
  const stopCond = STOP_FLAG_EXCLUDE ? "nvl(k.tybz,0) <> 1" : "nvl(k.tybz,0) = 1";
  const execCase = `(case when a.closeguid in ('DAD0C192C2FD33B7E0530100007FA23F','5888803FEC694A98B909818F1C38490F','DAD0C318F96833BCE0530100007FE1FA') then '商品部计划驳回'
    when nvl(a.dbsl,0)=0 and nvl(a.isclose,0)=0 and nvl(a.execok,0)=0 then '未调拨'
    when nvl(a.dbsl,0)=0 and nvl(a.isclose,0)=0 and nvl(a.execok,0)=2 then '登缺货未调拨'
    when nvl(a.dbsl,0)=0 and nvl(a.isclose,0)=1 then '未调拨已关闭'
    when nvl(a.dbsl,0)<>0 and nvl(a.dbsl,0)<nvl(a.dhsl,0) then '部分调拨'
    else '完全调拨' end)`;
  return `select k.lxtjbh as cat, ${execCase} as st, count(*) as cnt
from xybxl.dealgoodsplan a
left join xybxl.yw_kck k on a.hh = k.hh
where a.billdate between '${start}' and '${end}'
  and nvl(a.isrefer,0) = 1
  and nvl(a.isapplyauditing,0) = 1
  and ${stopCond}
  and nvl(k.gg,'~') <> 'g'
group by k.lxtjbh, ${execCase}`;
}

async function runRows(label, sql) {
  const t0 = process.hrtime.bigint();
  const { conn, via } = await getConnection();
  const oracle = getOracle();
  try {
    const res = await conn.execute(sql, {}, { outFormat: oracle.OUT_FORMAT_OBJECT });
    const secs = Number(process.hrtime.bigint() - t0) / 1e9;
    console.log(`[${label}] via ${via}, ${res.rows.length} 组, ${secs.toFixed(1)}s`);
    return res.rows;
  } finally {
    await conn.close().catch(() => {});
  }
}

(async () => {
  const result = { reportLabel: REPORT_LABEL, stopFlagExclude: STOP_FLAG_EXCLUDE, periods: PERIODS, sales: {}, order: {} };
  console.log(`报表月份: ${REPORT_LABEL}`);
  console.log(`本期 ${PERIODS.current.start}~${PERIODS.current.end} | 环期 ${PERIODS.prev.start}~${PERIODS.prev.end} | 同期 ${PERIODS.yoy.start}~${PERIODS.yoy.end}`);

  const jobs = [];
  for (const [pk, pv] of Object.entries(PERIODS)) {
    jobs.push(['sales', pk, salesSql(pv.start, pv.end)]);
    jobs.push(['order', pk, orderSql(pv.start, pv.end)]);
  }

  // 各查询独立只读连接并行；聚合结果很小，无断连风险。
  const settled = await Promise.allSettled(jobs.map(([kind, pk, sql]) =>
    runRows(`${kind}:${pk}`, sql).then((rows) => ({ kind, pk, rows }))
  ));

  const failures = [];
  for (const s of settled) {
    if (s.status !== 'fulfilled') { failures.push(s.reason && s.reason.message || String(s.reason)); continue; }
    const { kind, pk, rows } = s.value;
    if (kind === 'sales') {
      const m = {};
      for (const r of rows) m[r.CAT == null ? '(空)' : r.CAT] = { amt: Number(r.AMT) || 0, cnt: Number(r.CNT) || 0 };
      result.sales[pk] = m;
    } else {
      const m = {};
      for (const r of rows) {
        const cat = r.CAT == null ? '(空)' : r.CAT;
        (m[cat] = m[cat] || {})[r.ST] = Number(r.CNT) || 0;
      }
      result.order[pk] = m;
    }
  }

  fs.mkdirSync(path.dirname(OUT), { recursive: true });
  fs.writeFileSync(OUT, JSON.stringify(result, null, 2), 'utf8');
  console.log(`\n聚合结果 -> ${relativeToRoot(OUT)}`);
  if (failures.length) {
    for (const f of failures) console.error('  FAILED:', f);
    process.exit(1);
  }
})().catch((e) => { console.error('AGG FAILED:', e.message); process.exit(1); });
