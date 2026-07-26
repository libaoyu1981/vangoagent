---
name: ps-delivery-report
description: Generate the psAgent 配送部 monthly delivery report (配送部样表.xlsx) from Oracle ERP — lightweight three-period (本期/环期/同期) aggregate fetch plus template-preserving workbook build covering 年计划完成、请货计划(条)、请货计划完成、配送率 and their 环比/同比. Also exports the raw 门店订货计划明细 / 销售出库明细 detail CSVs. Trigger whenever the user asks to 计算某年某月配送, e.g. "计算2026年6月配送" / "计算2026年6月配送数据" / "生成配送部6月报表" — the 年/月 in the request selects the report month.
project: baixingle
package: arkclaw-baixingle
scope: project
version: 1.0.0
risk_level: medium
allowed-tools:
- run_skill_script
permission_codes:
- agent:baixingle:skill:run
data_domains:
- baixingle.operations
security:
  sandbox_profile: high_risk_isolated
  network_access: allowlist
  network_allowlist:
  - oracle://124.70.96.106:1521/server
metadata:
  vango:
    project: baixingle
    package: arkclaw-baixingle
    scope: project
    version: 1.0.0
    risk_level: medium
    permission_codes:
    - agent:baixingle:skill:run
    data_domains:
    - baixingle.operations
    sandbox_profile: high_risk_isolated
    network_access: allowlist
    network_allowlist:
    - oracle://124.70.96.106:1521/server
    source_kind: arkclaw_fat_bundle
    arkclaw_agent_dir: psAgent
    source_zip: D:\vango\arkclawskill\psAgent\ps-delivery-report.zip
    runtime:
      entrypoints:
        run:
          type: node
          path: .work/run_delivery_report.js
          cwd: .
          timeout_s: 1800
        fetch_sources:
          type: node
          path: .work/fetch_sources.js
          cwd: .
          timeout_s: 1800
          background: true
    installed_by: codex-local-supply-chain
---

# psAgent 配送部月度报表

## VangoAgent 执行契约

在 VangoAgent 中必须按以下规则选择 entrypoint：

- 默认路径：用户说“计算/生成 YYYY年M月配送、配送数据、配送部报表”时，必须调用 `run` entrypoint，并把用户原始问题作为参数传入。`run` 会先做三期聚合取数，再构建 `配送导出结果/配送部样表.xlsx`。
- 月份要求：用户必须给出年月；如果缺少年月，先追问，不要自行默认上一个完整月份。
- 只读数据源：该 skill 只允许连接已批准的只读 Oracle `oracle://124.70.96.106:1521/server`，不得输出明文密码。
- 原始明细导出：只有用户明确要求“导出配送明细、原始明细、销售出库明细、门店订货计划明细”时，才调用 `fetch_sources` 或说明需要后台导出；普通配送月报不要导出全量明细。
- 失败保护：`run_delivery_report.js` 会在聚合取数或报表构建失败时恢复旧的 `aggregates.json` / `配送部样表.xlsx`，避免失败刷新破坏已有可用演示产物。

用本技能生成**配送部**月度报表 `配送导出结果/配送部样表.xlsx`（工作表 `6月`，`build_report.js` 用 `wb.worksheets[0]` 取，不依赖 sheetId）。报表布局固定在空白模板 `.work/templates/配送部样表.template.xlsx` 里（含标题合并 `A1:M1`、数据区 `C4:E4…C17:E17` 每行合并等），程序只写数据区主格、不动表头与合并结构，故换样表只需覆盖该模板文件。

两类产物：

- **月度报表**（主流程）：`fetch_aggregates.js` 三期聚合取数 → `build_report.js` 计算并写入样表。
- **原始明细导出**（可选）：`fetch_sources.js` 导出 `门店订货计划明细` / `销售出库明细` 明细 CSV/XLSX，用于对账或临时分析。

## 触发与月份选择

用户说「计算XXXX年XX月配送」「计算XXXX年XX月配送数据」「生成配送部XX月报表」（含同义说法，如「算一下2026年6月的配送」）即触发。请求里的 **年/月 决定报表月份**：

- 传给 `fetch_aggregates.js` 的月份参数形如 `2026-06` 或 `2026年6月`。
- 三期由参数自动推算：**本期** = 该月，**环期** = 上月，**同期** = 去年同月（`parseTargetMonth` / 跨年自动进位，无需改代码）。
- 未指定年/月时，缺省取**上一个完整月份**；若用户意图不明确，先确认要算哪个年月再取数，避免误用其它月份。

## 运行输入

- `.work/templates/配送部样表.template.xlsx` — 空白模板（表头/合并结构，只读；缺失是硬错误）。
- Oracle 只读库 `xybxl`（连接串与账号只放 `.work/dbcfg.json`）。
- `配送ERP导出sql/门店订货计划明细.txt`、`配送ERP导出sql/销售出库明细.txt` — 仅原始明细导出（`fetch_sources.js`）用；报表主流程用脚本内置的精简聚合 SQL。

## 主流程（生成月度报表）

首次先装依赖（依赖独立放在 `.work/node_modules`）：

```powershell
npm install --prefix .work
```

生成 2026 年 6 月报表：

```powershell
node .work\fetch_aggregates.js 2026-06     # 三期聚合取数 -> .work/tmp/aggregates.json
node .work\build_report.js 2026年6月        # 计算并写入 配送导出结果/配送部样表.xlsx
```

可选：导出核对 CSV（各商品线金额/条数、各执行状态）到 `配送导出结果/`：

```powershell
node .work\export_verify.js
```

## 图表输出（ECharts）

当用户明确要求“图文并茂 / 图表 / 可视化 / 出图”，或脚本输出包含可汇总的排名、分布、趋势、占比、同期/环期/同比/环比对比数据时，最终回答必须用 ECharts 代码块配图。前端只识别以下格式：

````
```echarts
{ "title": { "text": "图表标题" }, "tooltip": {}, "xAxis": {}, "yAxis": {}, "series": [] }
```
````

要求：
- 先给文字结论，再紧跟 `echarts` 图表；Markdown 表格可以保留，但不能用 ASCII 字符条形图、emoji 或普通代码块替代 ECharts。
- option 必须是合法 JSON：键名双引号，无注释，无尾逗号；标题、图例、tooltip、坐标轴/标签用中文。
- option 中严禁使用任何 JavaScript 语法：不要写 `function(...)`、`const/let`、表达式拼接、未声明变量（如 `planData` / `doneData`）。需要 tooltip 明细时，用纯 JSON 的 `dataset` / `encode.tooltip` 或默认 tooltip；不要写函数 formatter。
- 图表数据只能来自脚本 stdout、生成的结构化摘要、JSON artifact 或已确认的 workbook 数值；没有结构化数值时要说明无法生成图表，不能编造。

## 配送图表模板（ECharts）

`run` 入口会生成 `.work/tmp/aggregates.json` 和 `配送导出结果/配送部样表.xlsx`。当用户要求“图文并茂”或需要可视化配送经营结果时，读取脚本 stdout / `aggregates.json` / workbook 中的真实数值，最终回答至少 3 个 `echarts` 图表：

1. 金额三期对比：bar，xAxis 为 `本期 / 环期 / 同期`，series 为合计金额（万元）；必要时加第二 series 展示请货计划条数。
2. 商品线完成金额结构：pie 或横向 bar，维度为 `品牌 / 毛利贡献 / 竞品 / 一般 / 集采 / DTP / 院外`，值为本期完成金额。
3. 配送率排行：横向 bar，维度同商品线，值为本期配送率；按配送率从高到低排序。若要在 tooltip 展示计划条数、完成条数、配送率，优先用纯 JSON 的 `dataset.dimensions` + `series.encode.tooltip`，不得使用 `formatter: function(...)`。
4. 可选：计划 vs 完成条数对比：双系列 bar。

模板约束：
- “图文并茂”请求不得只输出 ASCII 条形图；必须至少包含上述 3 个 `echarts` 代码块。
- 若 `aggregates.json` 缺失或无法读取，只能用脚本 stdout 中已打印的真实汇总值；仍缺数值时说明无法出图，不得估算。

## 原始明细导出（可选）

```powershell
node .work\fetch_sources.js --start 2026-06-01 --end 2026-06-30
```

常用参数：`--start`/`--end`（日期范围，订货按 `billdate`、销售按 `kdrq` 过滤）、`--store 门店编号`（仅订货明细，单门店）、`--queries all|order_plan|sales_out`、`--format csv|xlsx|both`（默认 csv）、`--outdir 相对路径`（默认 `配送导出结果`，禁绝对路径）、`--fetch-size N`（默认 10000）、`--dry-run`（只把清洗后 SQL 写到 `.work/logs/`，不连库）。两条查询各用独立只读连接并行，整体耗时≈最慢的单条查询。

## 为什么报表用聚合而非明细全量

明细 SQL 15 表连接、单期约 176MB / 74 分钟且易断连；精简聚合只连分组所需的表（销售 `vwfh`+`yw_kck`，订货 `dealgoodsplan`+`yw_kck`），三期 6 条查询秒级返回。语义与两条明细 SQL 完全对齐，已用 6 月销售明细 CSV 交叉校验（批发开单 233,190 行一致）。详细计算口径见 [`references/workflow.md`](references/workflow.md)。

## 规则（不变量）

- 生产库只读；SQL 必过 `assertSelectOnly` 只读校验；数据库凭据只在 `.work/dbcfg.json`（密码为 AES 密文，随分发包但不进 git）；**明文密码**不入日志/报表/git。
- ERP 表按 `xybxl.` 补齐（`KNOWN_SCHEMA_OBJECTS`）+ 会话 `CURRENT_SCHEMA=xybxl`；新增引用新表需补进列表。
- 报表三期统一取同一次聚合快照（商品线是动态主数据），保证环比/同比同口径。
- 只写数据区主格，不动模板表头/合并；合并从属格 `D/E` 不写。**数字格式由程序统一强制为「纯数值 2 位小数、无千位分隔符」**（金额/条数/比率/完成率/配送率一律 `0.00`，即 `71264.00`、`0.89` 而非 `71,264.00`、`88.94%`）；除数字格式外的样式（字体/对齐/行高/边框）仍沿用模板、程序不动。
- **计算单元格写成 Excel 活公式**（选中即在公式栏显示计算规则）：聚合列 `B=品牌+毛利贡献 / C=竞品+一般+集采+DTP+院外 / F=品毛贡+小计`、比率行 `环比/同比=(本期-对比期)/对比期`、`配送率=完成/计划`。明细列 `G–M`（7 商品线）与金额（存全精度万元、显示由程序强制 `numFmt` 控 2 位）为纯数据。分母为 0 的比率格留空避免 `#DIV/0!`；设 `fullCalcOnLoad`，Excel 打开即重算全部公式。完成率（行6）=完成/计划=`X5/X4` 亦为活公式：B6 由用户在模板手填 `=B5/B4`（程序不覆盖），其余列 C/F/G–M 程序补 `=IFERROR(X5/X4,"")`（年计划 行4 未填→空白，填了→自动算）。
- 年计划（行4）为手动输入（年初定义/外部给定），不在取数范围，程序不写、留空待填；完成率（行6）是其派生活公式（见上，随 年计划 填入自动算出）。不伪造缺失字段。
- 取数导出覆盖式：写出最新文件后删除该查询历史导出，只保留本次最新，不做备份；样表 `配送部样表.xlsx` 前缀不同，不受清理影响。
- 两个可调口径假设见 `build_report.js` / `fetch_aggregates.js` 顶部：`STOP_FLAG_EXCLUDE`（默认排除停购品 `停购标志≠1`）、`BYPASS_COLS`（现为空集，无绕开列）。
