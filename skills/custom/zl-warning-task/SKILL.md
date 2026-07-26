---
name: zl-warning-task
description: Generate the zlAgent monthly near-expiry warning task Excel report by
  live Oracle queries only. Use when the user asks in Chinese to calculate, generate,
  or refresh 预警任务/近效期预警任务/预警任务确定表 from latest database data, especially exact prompts
  like “计算2026年6月预警任务”, “生成2026年6月预警任务”, or requests involving 近效期、红色预警、橙色预警、黄色预警任务.
  Do not use offline workbook recalculation as a substitute for live database calculation.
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
  network_access: none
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
    network_access: none
    source_kind: arkclaw_fat_bundle
    arkclaw_agent_dir: zlAgent
    source_zip: D:\vango\arkclawskill\zlAgent\zl-warning-task.zip
    runtime:
      entrypoints:
        confirm:
          type: python
          path: .work/confirm_warning_task.py
          cwd: .
    installed_by: codex-local-supply-chain
    installed_at: 1783498728
---
# zlAgent Warning Task



## Purpose



Generate the “预警任务确定制表日期.xlsx” workbook for zlAgent from latest Oracle data, with the date appended as M.D and no parentheses, for example “预警任务确定6.23.xlsx”. This skill must run live database queries every time; there is no offline fallback calculation.



```text

任务 = round_to_nearest_100((M-2月完成 + M-1月完成 + 当前月MTD完成) / 3 * 1.2)

```



Example: `5210.712 -> 5200`; `5250 -> 5300`.



## Resources



- `.work/confirm_warning_task.py`: online generator and single source of truth, located in the Agent root's `.work/`. Connects to Oracle, reads the SQL templates, computes tasks, and writes a three-sheet workbook. Run it from the Agent root.

- `.work/warning_task_export.py`: SQL builder and date helper imported by the online generator (same `.work/` directory).

- `.work/assets/erp_export_sql/`: SQL templates read at runtime (`store_inventory.txt` = 门店库存, `sales_detail.txt` = 销售完成, `hq_inventory.txt` = 库房). ASCII filenames keep them extractable on every platform.

- `references/spec.md`: detailed business rules, workbook layout, formulas, and known limitations. Read this reference when the user asks for detailed explanation or when changing business logic.

- `requirements.txt`: Python runtime dependencies for Linux or clean environments.



## Trigger Handling



For a prompt like `计算2026年6月预警任务`, treat `2026-06` as the task month itself. The calculation/current month used in the formula is the previous month (`2026-05`). If no task month is provided, use the run date as the table date and generate the next task month.



On Linux or any non-Windows remote agent, do not assume the original Windows workspace or its `导出结果/*.xlsx` files exist. A true calculation requires live Oracle access. If live Oracle access is unavailable, the task is blocked.



The online generator accepts full dates or natural-language phrases:



```powershell

python .work\confirm_warning_task.py "计算2026年6月预警任务"

python .work\confirm_warning_task.py "2026-06-18"

```



If the phrase contains only a year-month or month, that month is the task month. If the phrase contains a full date, that date is the table date and the task month is the following month.



The four task values depend on the calculation month: M-2 complete-month sales, M-1 complete-month sales, and calculation-month MTD sales. For an explicit historical task month, the calculation month is the task month minus one and is treated as complete if it is not the real current month. Current inventory is displayed but does not enter the task formula; calculation-month estimated completion is used for completion-rate fields.



## Online Generation Workflow



1. Locate a usable Python interpreter.

2. Confirm `openpyxl` and `oracledb` are installed.

3. Run from the target workspace so output defaults to `<workspace>/导出结果`.

4. Invoke:



```powershell

$env:ZL_WARNING_TASK_ROOT = (Get-Location).Path

python .work\confirm_warning_task.py "计算2026年6月预警任务"

```



Linux example:



```bash

python3 -m pip install -r skills/zl-warning-task/requirements.txt

export ZL_WARNING_TASK_ROOT="$PWD"

python3 .work/confirm_warning_task.py "计算2026年6月预警任务"

```



Optional environment variables:



- `ZL_WARNING_TASK_ROOT`: output root; default is current working directory.

- `ZL_WARNING_TASK_OUT_DIR`: exact output directory; default is `<root>/导出结果`.

- `ZL_WARNING_TASK_SQL_DIR`: SQL template directory; default is `.work/assets/erp_export_sql` (next to the scripts).

- `ZL_WARNING_TASK_DB_HOST`, `ZL_WARNING_TASK_DB_PORT`, `ZL_WARNING_TASK_DB_SID`: Oracle endpoint.

- `ZL_WARNING_TASK_DB_USER`, `ZL_WARNING_TASK_DB_PASSWORD`, `ZL_WARNING_TASK_DB_SCHEMA`: Oracle credentials/schema. **密码**随包 `.work/dbcfg.json`（AES-256-CBC 密文 `enc:...`，运行时自动解密）提供，**上传即可连库**；`ZL_WARNING_TASK_DB_PASSWORD` 环境变量可覆盖/轮换。两者都无时开跑报「在线查库阻塞」退出。⚠️ 解密密钥随脚本进包 = 混淆非强加密，真正防线是只读账号 + DB 白名单。

- `ZL_WARNING_TASK_DB_CONNECT_TIMEOUT`: connection timeout in seconds; also bounds the pre-run TCP reachability check.

- `ZL_WARNING_TASK_QUERY_TIMEOUT`: per-query timeout in seconds (default `600`, `0` disables). On timeout the run reports blocked instead of hanging until the caller's tool timeout.

- `ZL_WARNING_TASK_DB_PARALLEL`: number of concurrent Oracle connections used to run the 5 independent queries (inventory, M-2/M-1/MTD sales, HQ) in parallel; default `5`, set `1` to run serially if the database account limits concurrent sessions.

- `ZL_WARNING_TASK_FETCH_SIZE`: Oracle cursor arraysize/prefetch/fetchmany size; default is `50000`.

- `ZL_WARNING_TASK_SHOW_DATA_ROWS`: number of store input rows printed before calculation; default is `50`, use `all` for all rows or `0` for totals only.

- `ZL_WARNING_TASK_PREV_TASK_FILE`: exact path to the calculation-month "tasks issued" workbook used for the 底表 reference column. If unset, the generator looks for a `参考数据/` directory anchored to a concrete location (never the process current working directory): first `ZL_WARNING_TASK_ROOT/参考数据/`, otherwise the first `参考数据/` found by walking up from the script's own directory. Inside it, it picks an `.xlsx` whose name starts with `{calc-month}月` (e.g. `6月*.xlsx`). Missing file or columns leave the reference column blank and do not block generation.



If Oracle is slow, unreachable, blocked by network policy, or credentials are missing, report that live generation is blocked. Do not perform offline workbook recalculation, and do not claim the report was calculated from latest data.



The generator guards this automatically: it runs a TCP preflight before querying and aborts within `ZL_WARNING_TASK_DB_CONNECT_TIMEOUT` seconds if the database `host:port` is unreachable, and it aborts any single query that exceeds `ZL_WARNING_TASK_QUERY_TIMEOUT`. In both cases it prints a clear `在线查库阻塞` message and exits non-zero (code 2) without writing a workbook, instead of hanging until the caller's tool timeout.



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

## Validation


After generation:



1. Confirm the target workbook exists under `导出结果`.

2. Check the workbook has sheets `底表`, `确定版`, and `任务数据`.

3. Verify all four task columns are multiples of 100.

4. Verify `底表` task totals equal store detail sums.

5. Verify `确定版` total values match the corresponding `底表` task totals.

6. Verify the four task column headers in `底表` and `确定版` are prefixed with the task month (`{task-month}月{color}预警任务`) and the per-store task cells use the category fills (近效期=blue `00B0F0`, 红色=red `FF0000`, 橙色=orange `FFC000`, 黄色=yellow `FFFF00`).



## Blocking Conditions



If the environment cannot connect to Oracle, the task cannot be completed in that agent. Ask the user for:



- network/database access for live Oracle generation;

- correct database host, port, SID, credentials, and schema values through environment variables;

- network allowlisting or a runtime environment that can reach the database.



## Important Notes



- The workbook only outputs these task categories: `近效期`, `红色`, `橙色`, `黄色`.

- Task columns in both `底表` and `确定版` are named `{task-month}月{color}预警任务` (e.g. for a July task: `7月近效期预警任务`/`7月红色预警任务`/`7月橙色预警任务`/`7月黄色预警任务`). Per-store task cells are filled by category color: 近效期=blue (`00B0F0`), 红色=red (`FF0000`), 橙色=orange (`FFC000`), 黄色=yellow (`FFFF00`). In `确定版`, 战区小计/总计 rows keep their whole-row orange fill (it takes precedence over the per-category task fill).

- 底表 has 34 columns: each color block carries an extra calculation-month reference column `{calc-month}月{color}任务` (e.g. `6月近效期任务`) right after `{color}预警库存`. It is read from the 参考数据 issued-task workbook (see `ZL_WARNING_TASK_PREV_TASK_FILE`), not computed, and is blank when the store is absent. 确定版 and 任务数据 are unchanged.

- SQL may also classify `蓝色预警`, `过期`, and `正常`, but those are not included in task columns.

- Store inventory SQL is wrapped to return only calculation fields and aggregate in Oracle by `门店编号 + 效期状态`, reducing detail rows transferred to the agent.

- 门店预警库存按「预警效期下限」过滤：仅保留预警效期 ≥ 任务月+2 月1号 的库存明细，早于该月份的全部剔除（如计算 2026 年 7 月任务 → `2026-09-01` 起）。该下限由运行时任务月推导(`first_of_month(TASK_Y, TASK_M, 2)`)，写入门店库存 SQL 的 `[预警效期下限]` 占位符，经 `build_inventory(expiry_floor)` 替换。仅门店库存(`store_inventory`)生效，库房(`hq_inventory`)与销售完成(`sales_detail`)口径不变。

- 底表的派生列写成 **Excel 公式**（而非静态值），点单元格即可在编辑栏看到计算规则：`预估完成 = 当前完成 ÷ 已过天数 × 当月天数`、`预估完成率 = IFERROR(预估完成 ÷ 计算月已下发任务, "")`、`预警任务 = ROUND((M-2 + M-1 + MTD) ÷ 3 × 系数, -2)`。库存 / 计算月已下发任务 / 各月完成是查库或参考原值，按数值写入（编辑栏即原值，无公式）。合计 / 确定版 / 任务数据为汇总或下发视图，按计算值写入。生成时设置 `fullCalcOnLoad`，Excel 打开即重算。

- Before calculating the workbook, the generator prints the query aggregates actually used for calculation: store inventory, M-2 sales, M-1 sales, MTD sales, and HQ inventory totals.

- The bundled online generator includes the same read-only Oracle connection configuration as the source zlAgent project.

- Do not expose database credentials in user-facing summaries.
