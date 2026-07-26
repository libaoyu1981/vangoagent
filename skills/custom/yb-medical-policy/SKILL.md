---
name: yb-medical-policy
description: Generate ybAgent medical insurance result tables from ERP exports and
  the Weinan medical insurance store catalog, grouped per district — district-merge
  or per-store, configured per 区县 (华州区 merged; 临渭区/华阴区 per-store). Trigger whenever
  the user asks to 计算某年某月的医保数据, e.g. "计算2026年6月医保" / "计算2026年6月医保数据" — the 年/月 in
  the request selects the report month.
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
    source_kind: arkclaw
    runtime:
      entrypoints:
        run:
          type: node
          path: .work/run_medical_policy.js
          cwd: .
          timeout_s: 1800
        refresh:
          type: node
          path: .work/run_medical_policy.js
          cwd: .
          timeout_s: 1800
          background: true
          default_args:
          - --live
---
# ybAgent 医保报表

Use this skill to generate monthly attachment workbooks. The required inputs are the ERP export CSVs plus the fixed **附件1/附件2 样表** (sample workbooks under `医保基础数据/` — 附件1 样表 supplies 类别, 附件2 样表 supplies 货号/采购类型, 121 rows each aligned by 序号). The **filled** Attachment 1 and Attachment 2 result workbooks are the outputs; the script never reuses previously-generated result workbooks from `导出结果/<区县>/<月份>/` as templates. Grouping is configured **per district (区县)** via the `DISTRICT_REPORT_MODE` switch atop `build_medical_reports.js`:

- **District-merge** (`'district'`): all 医保 stores in the district are consolidated into ONE pair of workbooks — purchase quantity summed per drug code across the district's stores, sales quantity from the district sales column, filename carries only the 区县 name, stamp 单位 name `母公司名 + 区县` (e.g. `陕西咸阳百姓乐大药房连锁有限公司华州区`). **华州区** uses this.
- **Per-store** (`'store'`, default): one pair per store, filename carries the store code + full name, stamp 单位 is the store's full name. **临渭区** and **华阴区** use this.

The Weinan 战区 has 13 医保 stores (华州区 9 + 华阴区 1 + 临渭区 3). The current config produces **5 workbook pairs** — 华州区 merged (1), 华阴区 (1), 临渭区 (3) — i.e. 18 files (华州区 4 xlsx+pdf, 临渭区 12 xlsx+pdf, 华阴区 2 xlsx only).

## Runtime Inputs

- `医保基础数据/附件1 …样表.xlsx` 与 `附件2 …样表.xlsx` — the fixed 121-drug master (read-only; missing either is a hard error).
- `导出结果/门店入口明细_*.csv`
- `导出结果/总部库存门店销售查询（进价）_*.csv`
- `医保基础数据/渭南战区医保门店目录.xls`

The build script first chooses the newest inbound CSV, then chooses the stock/sales CSV with the same date range. It does not read district result workbooks from `导出结果/<区县>/<月份>/` as templates.

## Trigger & month selection

Triggered when the user asks to 计算某年某月医保, e.g. "计算2026年6月医保" / "计算2026年6月医保数据" (synonyms like "算一下2026年6月的医保数据" also trigger). The **年/月 in the request selects the report month**: map it to that month's date range (`--start` = 1st, `--end` = last day, e.g. 2026-06 → `2026-06-01`..`2026-06-30`) for `fetch_sources.js`, then build. If no 年/月 is given, ask which month before fetching.

## Workflow

Fetch source data first, for example for complete June 2026:

```powershell
node .work/fetch_sources.js --start 2026-06-01 --end 2026-06-30 --format csv
```

The `stock_sales_cost` fetch adds district sales columns and per-store sales columns such as `010211008门店销售`.

Then build stamped result workbooks and matching PDFs:

```powershell
.work/build_medical_reports.cmd
```

The runnable scripts live only in `.work/` (single source of truth). This skill directory holds just `SKILL.md` and `references/`; there is no `scripts/` copy. Distribution packs the whole Agent folder (including `.work/`).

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
- 图表数据只能来自脚本 stdout、生成的结构化摘要、JSON artifact 或已确认的 workbook 数值；没有结构化数值时要说明无法生成图表，不能编造。

## Rules

- Require the 附件1/附件2 样表 (sample workbooks) as the fixed drug master input; do not reuse previously-generated result workbooks as templates.
- Use `门店入口明细` to pivot purchase quantity by district and `货号`.
- Use the stock/sales CSV for sales quantity, `最后进价`, and `零售价`.
- Use `医保基础数据/渭南战区医保门店目录.xls` for store/district matching.
- Keep the latest run's outputs **per month**; never create backups. Different months coexist — regenerating one month never deletes another. SQL exports are overwrite-only **within the same date range**: each query, after writing its newest file, deletes only its own prior exports of the **same date range** (any timestamp / format); other date ranges (other months) are kept. Result tables are overwrite-only **within the same month**: overwrite same-name workbooks/PDFs and clean stale `附件1_*` / `附件2_*` (`.xlsx`/`.pdf`) **only inside the current run's month directories**; other months' directories are left untouched (no cross-month deletion).
- Do not generate root aggregate attachment files or JSON summary files. Export PDFs from the stamped workbooks.
- Stamping is per 区域 (see the `DISTRICT_*` switches atop `build_medical_reports.js`):
  - `临渭区` (`DISTRICT_STORE_STAMP`, per-store): each store is stamped with its OWN 分公司公章 image under `医保基础数据/` (e.g. `第二分公司.png`), fuzzy-matched against the store name (seal filename minus extension is a substring of the store name, or vice versa; longest match wins). Missing a store's seal image is a hard error.
  - `华州区` (区域合并): stamped with the parent-company seal `医保基础数据/ybgz.png` (unchanged).
  - `华阴区` (`DISTRICT_NO_STAMP` + `DISTRICT_NO_PDF`): no stamp, no PDF, xlsx only (unchanged).
