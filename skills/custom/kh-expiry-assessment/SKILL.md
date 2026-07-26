---
name: kh-expiry-assessment
description: Generate khAgent 门店近效期预警任务 and 预警考核核对 Excel workbooks from Oracle exports,
  task files, tier rules, store manager files, and area manager files. Use when the
  user asks in Chinese or English to calculate/generate/导出/核对 门店近效期考核, 近效期预警考核, 月度考核,
  or says examples like “计算2026年6月考核”, “计算2025年6月的考核”, “计算YYYY年M月考核”, “生成6月近效期预警考核表”,
  or “run the khAgent assessment for 2025-06”.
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
    arkclaw_agent_dir: khAgent
    source_zip: D:\vango\arkclawskill\khAgent\kh-expiry-assessment.zip
    runtime:
      entrypoints:
        report:
          type: python
          path: .work/kh_expiry_assessment.py
          cwd: .
        build_sql:
          type: python
          path: .work/build_sql.py
          cwd: .
    installed_by: codex-local-supply-chain
    installed_at: 1783492795
---
# 门店近效期预警考核

Use this skill to run the khAgent monthly near-expiry assessment workflow.

## Workflow

1. Parse the requested period. For “计算2026年6月考核”, use `2026-06`. If no period is provided, ask for the year and month before running anything.
   - 月份口径：传入的是**考核月 M**，脚本自动按不同来源/月份取两类数——**零售总额**(定门店档次)取**上一个月 M-1** 的**报表禁用(门店天天销售汇总)整店零售总额**(不按效期过滤)，**四档完成额**(近效期/红/橙/黄)取**考核月 M** 的**近效期明细**；任务文件、最终考核表按 M。无需手动减 1。两份导出各按数据月份命名(报表禁用 M-1、近效期明细 M)。**注意**：零售总额(M-1 整店)与四档完成(M 近效期)来源与月份都不同，考核表「零售总额」列不等于四档完成之和(预期)。例：“计算2026年6月考核” → 零售总额查报表禁用 2026-05、四档完成查近效期明细 2026-06。详见 `references/report-rules.md`。
2. Locate the khAgent project root. Prefer the current workspace if it contains `khAgent_ERP导出sql`, `参考文件`, and `导出结果`.
3. Run the bundled script from the khAgent root (the single source of truth lives in the Agent root's `.work/`, next to `khAgent_ERP导出sql`/`参考文件`/`导出结果`):

```powershell
python ".work\kh_expiry_assessment.py" --root "." --period YYYY-MM
```

Use the Python command available in the environment; run it from the khAgent root and keep project paths relative.

Calculations must query Oracle online. Do not reuse existing exported Excel files for calculation.
Every run first wipes the entire `导出结果` folder, then re-fetches live data, so each result reflects the latest data.
Two exports are produced and **persisted to disk** (the artifacts users manually reconcile against the final table): **报表禁用 (门店天天销售汇总)** for 上月 M-1 — its per-store 整店`零售总额` (no 效期 filter) drives `门店档次` — and **近效期明细查询** for 考核月 M, whose four-tier `零售总额` is the 四档完成额. They are pulled **in parallel** (报表禁用 is a small ~228-row report on one connection; the near-expiry detail uses `--export-workers` connections internally). The near-expiry detail transfers all ~288k rows of month M, but **only the columns needed for reconciliation** — by default 12 of the source query's 37 columns, listed in `DETAIL_EXPORT_COLUMNS` near the top of the script (edit that list to change which columns are exported; set it to `None` to export every column). Trimming the heavy unused 明细 columns shrinks the bandwidth-bound transfer; it is done via an outer `SELECT <cols> FROM (<original query>)`, so the business logic (口径) and every kept value are unchanged, and the 考核 result is unaffected (it uses only 门店编号/效期状态/零售总额, all kept). Each report is read once: rows are written to its export workbook and aggregated for the final 考核 table in the same pass (no re-read) — 报表禁用 accumulates per-store 整店零售总额, the near-expiry detail accumulates the four-tier pivot — and the near-expiry save overlaps building the final table. Defaults: `--export-workers 6`, `--store-chunk-size 10`, `--arraysize 20000`, `--max-retries 4`, `--query-timeout 600`, `--connect-timeout 15`.

Resilience: before the run a TCP self-check fails fast with exit code 2 (`在线查库阻塞`) if the DB host is unreachable, without wiping outputs; each Oracle call is bounded by `--query-timeout` seconds so a hung round-trip cannot hang forever; and each fetch retries transient connection drops (DPY-4011 closed connection, DPY-6005 cannot connect) with exponential backoff, so a single network blip does not throw away the whole run.

On slower or remote environments (e.g. a Linux agent farther from the Oracle host), the dominant cost is transferring the ~288k detail rows (bandwidth-bound), and transient drops are more likely. Note `--arraysize` is **not** a meaningful speed lever here: partitions are small (~7k–19k rows), so the default 20000 already fetches each in one round-trip and bigger gives nothing — the time is in the bulk transfer, not round-trips. The lever that can help is `--export-workers` (more parallel connections, if the database allows); also tune `--store-chunk-size` for load balance and raise `--max-retries` for flaky links. The final 考核 table is computed from in-memory aggregates and is not the bottleneck.

## Required Project Inputs

The project root should contain:

The SQL template directory is intentionally named `khAgent_ERP导出sql` to avoid collisions with other subskills, such as `zlAgent_ERP导出sql`, when both are bundled under one parent skill.

- `khAgent_ERP导出sql/报表禁用.txt`
- `khAgent_ERP导出sql/近效期明细查询.txt`
- `参考文件/档次.xls`
- `参考文件/店长信息.xlsx`
- `参考文件/区域经理信息.xlsx` for summary-row manager id/name by `军团 + 战区`
- a month-specific task workbook under `参考文件`, normally named like `6月各项任务下发*.xlsx`

The script writes:

- `.work/sql_report1.sql`（报表禁用，上月 M-1）
- `.work/sql_report2_YYYYMM.sql`（近效期明细，考核月 M）
- `导出结果/门店天天销售汇总分析_YYYY年(M-1)月.xlsx`（上月 M-1 数据，供整店零售总额→门店档次）
- `导出结果/近效期明细查询_YYYY年M月.xlsx`（考核月 M 数据，供四档完成额）
- `导出结果/YYYY年M月门店近效期预警考核核对.xlsx`（考核月 M）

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

## Options

- Add `--build-sql-only` only for SQL rendering diagnostics. It is not a calculation path.
- Add `--export-workers <n>` to tune parallel Oracle connections for the large detail export.
- Add `--store-chunk-size <n>` to tune how many stores each detail-export partition queries.
- Add `--arraysize <n>` to tune the Oracle fetch/prefetch batch size; larger values reduce network round-trips on high-latency links.
- Add `--max-retries <n>` to set retry attempts per Oracle fetch on transient connection drops (default 4, exponential backoff).
- Add `--query-timeout <seconds>` to bound each Oracle call (default 600; 0 disables) so a hung round-trip aborts instead of hanging.
- Add `--connect-timeout <seconds>` to set the pre-run TCP reachability self-check timeout (default 15); unreachable DB exits with code 2.
- Add `--task-file "<path>"` when the task workbook name is not month-specific or multiple candidates exist.
- Add `--db-config "<path-to-dbcfg.py>"` to use a specific Oracle config module.

## Database Configuration

The Oracle connection params live in the script as the `DB_*` constants near the top of `.work/kh_expiry_assessment.py`, each written as **env-var override + default** (e.g. `DB_HOST = os.environ.get("KH_ORACLE_HOST", "<default>")`). host/port/sid/user/schema carry non-secret packaged defaults, and the DB password is stored **AES-256-CBC encrypted** in `.work/dbcfg.json` (`"password": "enc:..."`), decrypted at runtime. Resolution order: explicit `--db-config <path>` (a dbcfg.py module) → **`.work/dbcfg.json`（密文，随包分发）** → the packaged `DB_*` constants (a `KH_ORACLE_*` env var overrides any default). **云端/火山部署**：zip 内含密文 `.work/dbcfg.json`，运行时自动解密，**上传即可连库**；如需覆盖/轮换可设 `KH_ORACLE_PASSWORD` 环境变量。⚠️ 解密密钥随脚本进包 = 混淆非强加密，真正防线是只读账号 + DB 白名单。

Override connection params when needed:

- **`KH_ORACLE_PASSWORD` env var** overrides the packaged password. Other optional overrides: `KH_ORACLE_HOST/PORT/SID/USER/SCHEMA`.
- the shipped **`.work/dbcfg.json`** (AES-`enc:` password, auto-decrypted at runtime) is the standard source. A legacy plaintext `.work/dbcfg.py` module still works only as a fallback if present (or when passed via `--db-config`), and is **not** shipped in the distribution zip.

If no password is available (no `KH_ORACLE_PASSWORD` env var, no `.work/dbcfg.json`, no `.work/dbcfg.py`), the run **fails fast with a clear message** (not a cryptic ORA error). On password rotation, re-encrypt the new password and update `.work/dbcfg.json`, then rebuild the zip; a `KH_ORACLE_PASSWORD` env var can override at runtime without re-encrypting.

### Deploying to another / remote agent

1. Use the packaged defaults for the normal read-only database, or set `KH_ORACLE_PASSWORD` / the other `KH_ORACLE_*` variables in the environment that launches the script when overriding credentials or coordinates.
2. Network is the usual blocker: the agent's egress IP must be allowed by the DB host's firewall / security group (public-IP Oracle hosts are usually IP-whitelisted — the most common failure when changing machines/sandboxes), and it must reach `<host>:1521` (sandboxes must allow outbound).
3. Install deps: `pip install oracledb openpyxl pandas` (`oracledb` thin = pure Python, no Oracle client; Linux / Python ≥ 3.10).

The pre-run TCP self-check exits with code 2 (`在线查库阻塞`); a failure is then identifiable as network (IP/port) vs credentials (password/account/SID).

## Business Rules

For a concise record of the report columns and scoring rules, read `references/report-rules.md` only when explaining or modifying the business logic.
