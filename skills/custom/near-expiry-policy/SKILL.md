---
name: near-expiry-policy
description: 生成 mgAgent「预警及近效期政策」月度 Excel 报表。用户说“计算/生成 YYYY年M月预警政策/近效期政策/政策设置表”时使用；默认复用已有源文件快速构建，只有明确要求刷新/直连/live/重新取数或本地缺源文件时才连只读 Oracle 拉数。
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
    arkclaw_agent_dir: mgAgent
    source_zip: D:\vango\arkclawskill\mgAgent\near-expiry-policy.zip
    runtime:
      entrypoints:
        run:
          type: node
          path: .work/run_near_expiry_policy.js
          cwd: .
          timeout_s: 1800
        refresh:
          type: node
          path: .work/run_near_expiry_policy.js
          cwd: .
          timeout_s: 1800
          background: true
          default_args:
          - --live
    installed_by: codex-local-supply-chain
---

# 预警及近效期政策报表

## VangoAgent 执行契约

在 VangoAgent 中必须按以下规则选择 entrypoint：

- 默认路径：用户只说“计算/生成 YYYY年M月预警政策、近效期政策、预警及近效期政策、政策设置表”时，必须调用 `run` entrypoint，并把用户原始问题作为参数传入。`run` 会优先复用 `导出结果/` 中已存在的完整源文件或 complete batch；若已有源文件，绝不重新连库取数。
- live refresh 路径：只有用户明确出现“刷新、重新取数、重新导出、直连、live”之一时，才调用 `refresh` entrypoint。调用 `refresh` 时必须同时传入原始用户问题或 `--period YYYY-MM`，否则后台任务没有月份参数会失败。
- 禁止把“计算2026年6月预警政策”这类普通演示问法解释为 live refresh。该问法必须走 `run`，用于客户主演示和发布前 baseline。

把「门店近效期商品明细」按效期分档，为每个商品算出「预警政策」建议售价，产出 Excel（带活公式、毛利率、颜色图例、条件格式；字体统一微软雅黑 11 号，所有工作区域单元格带黑色边框；表头蓝色 `#00B0F0`，预警政策列黄底且整列右对齐）。

## 何时触发
用户请求里出现「预警政策 / 近效期政策」并带月份，例如：
- "计算2026年6月预警政策"
- "生成预警及近效期政策报表"
- "跑一下7月的近效期政策"

从请求解析出年、月，记为 `MONTH`（格式 `YYYY-MM`，如 `2026-06`）。
- 没给月份就先问用户是哪个月；脚本默认无参数会取「当前月的下一月」。
- 注意：`MONTH` 同时决定**政策分档基准**和**输出文件名的月份**，务必和用户说的月份一致。

## 前置检查
1. 装了 `node`，且**能连到 Oracle 数据库**（公司网络内）。
2. 脚本与依赖的**唯一正版都在 `.work/`**（技能目录只放 SKILL.md 与 reference/）：
   - `.work/lib.js`（连库+SQL，含 `expirySQLWithDays`）、`.work/dbcfg.json`（连库凭据）
   - `基础数据/*.txt`（SQL 模板，在 Agent 根目录）
   - `.work/node_modules/`（`archiver` + `oracledb` + `exceljs` + `xlsx`，已含 win/mac/linux 多平台二进制）
   - ⚠️ **`.work/dbcfg.json` 含数据库密码**：敏感文件，勿公开外发 / 提交公共仓库（`.gitignore` 已忽略；分发包不携带它）。
   - 若 `.work/node_modules/` 丢失：执行 `npm --prefix .work install` 重建。
3. 连不上库时，构建退回使用 `导出结果/` 里已有的最新源文件（手动兜底）。

## 执行步骤（在项目根目录运行）
约定：`STAMP` = 今天 YYYYMMDD。脚本唯一正版在 `.work/`，均从 Agent 根目录运行。

**1. 连库拉取最新源数据**（`fetch_sources.js` 连 Oracle，落源文件到 `导出结果/`）：
```bash
POLICY_ROOT="$PWD" node --max-old-space-size=4096 .work/fetch_sources.js
```
- 成功：生成 `门店近效期商品明细_<STAMP>.xlsx`（**已内联「成本价」列，构建直接用，默认不再单独跑储备库存查询**）。近效期窗口默认 365 天（`POLICY_EXPIRY_DAYS` 可改）。
- **性能优化（2026-06）**：成本内联进近效期查询 → 砍掉整条储备查询；结果集只回传报表用到的 23 列（列裁剪）；游标批量加大；连库前先做 TCP 连通性自检。日志带分段打点（连通性 / 连接 / `execute()` / 抓取+写盘），首跑请记录真实耗时。
- 可调环境变量：`POLICY_FETCH_SIZE`（游标批量，默认 20000）、`POLICY_SDU`（默认 1048576=1MB，远程链路提吞吐）、`POLICY_RECV_BUF`/`POLICY_SEND_BUF`（socket 缓冲，默认不设）、`POLICY_SLIM_COLS=0`（关列裁剪回退全列，排查用）、`POLICY_FETCH_RESERVE=1`（另存储备 CSV 供人工审计）、`POLICY_CALL_TIMEOUT`（秒，单次往返超时，默认 0=不设）。
- 失败（连不上库等，退出码非 0；连通性自检失败退出码 2）：**兜底**——跳过本步，用 `导出结果/` 里已有的最新源文件继续，并明确告诉用户"用的是旧数据"。旧版储备 CSV 仍在时，构建会自动回退按 CSV 取成本（向后兼容）。
- 优化后只剩一条近效期查询（含内联成本）。**Windows 内网实测（2026-06-23）：fetch 547s→265s（约 2×），端到端 ~9.3min→~4.6min**（解包+构建+校验仅 ~12s）；分段：`execute()` 74s + 抓取写盘 135s，源文件 24.6MB(47列)→13.8MB(23列)。Linux 远程链路过网受限、降幅应更大，以该机日志打点为准。

**2. 解包近效期 xlsx 到 `.work/_pkg`**（`ls -t` 选最新那份；必须先清空——脚本会就地改写 `_pkg`）：
```bash
EXP=$(ls -t 导出结果/*门店近效期商品明细*.xlsx | grep -v '/~' | head -1)
rm -rf .work/_pkg && unzip -q -o "$EXP" -d .work/_pkg
ls .work/_pkg/xl/worksheets/sheet0.xml   # 必须存在
```

**3. 跑构建**（传 `MONTH`；`POLICY_ROOT` 定位项目根 = 输出落地处）：
```bash
POLICY_ROOT="$PWD" node --max-old-space-size=4096 .work/build_policy_report.js "MONTH"
```
读 stdout，记下并向用户复述：
- `低毛利单调保底: …的行数 = N`（毛利率<30.5% 且零售价档低于成本×1.15 时，改走成本×1.15 的条数）
- `成本保底: …的行数 = N`（低毛利单调保底之后，仍需走成本×1.05 的条数）
- `预警政策 文本"无政策"(毛利率<15%)=N` —— 毛利率<15%（含负毛利）的行预警政策写文本「无政策」（红字加粗），不给数值政策
- `预警政策<成本=N(红)` —— **正常应为 0**；`预警政策>零售价=N(橙)` —— **自 2026-07-06 起低毛利已改「无政策」，此值应≈0**（仅剩零售价≤0 等异常数据行；橙色规则以 `ISNUMBER` 排除文本，详见步骤 6 与 `reference/policy-rules.md`）
- `output target: <OUT>` —— 这就是最终文件名（按月派生），记为 `OUT`
- 删除行数、合计（库存数量/零售金额）

**4. 校验临时文件完整性**：
```bash
unzip -tqq "导出结果/~build_tmp.xlsx" && echo "tmp OK"
```
同时抽查样式：字体应统一为微软雅黑 11 号；A:Y 输出区域单元格应带黑色中等(medium)边框（`#000000`；用 medium 而非 thin 是因细边框在 <100% 缩放下会次像素消失），且工作表网格线应关闭（sheetView `showGridLines="0"`，使黑框清晰可见）；表头行应为 `#00B0F0` 蓝色，预警政策列非表头单元格应为黄色背景，且预警政策整列（含表头）单元格右对齐（`<alignment horizontal="right"/>`）。

**5. 备份旧版（若已存在同名 `OUT`）再提升新版**：
```bash
[ -f "导出结果/OUT" ] && mv "导出结果/OUT" "导出结果/OUT.bak-<STAMP>.xlsx"
mv "导出结果/~build_tmp.xlsx" "导出结果/OUT"
```
（把 `OUT`、`<STAMP>` 替换成实际值。）

**6. 汇报**：数据来源（DB 实时 / 旧文件兜底）、输出路径、政策月 M0、低毛利单调保底命中行数、成本保底命中行数、「无政策」行数（毛利率<15%，红字加粗）、红（应为 0）/橙（自 2026-07-06 起低毛利改「无政策」后应≈0，仅剩零售价≤0 异常行）、保留并标注行数（毛利率<15% / 缺数据）、删除行数（仅电商）、合计。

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

## 业务规则
分档、低毛利单调保底与成本保底的完整定义见 `reference/policy-rules.md`。
要改系数（单调保底阈值 `MONOTONIC_MARGIN_THRESHOLD`、保底 `COST_FLOOR`、各档折扣）就改 `.work/build_policy_report.js` 顶部的 `policySpec()`、`MONOTONIC_MARGIN_THRESHOLD` 和 `COST_FLOOR`。

## 可选：抽查交付文件
需要核对时，从 `OUT` 解出 `xl/worksheets/sheet0.xml`，按 X 列（预警政策）公式分类抽样：
- `=V?*1.15` 包含 offset 1–2 成本档，以及低毛利单调保底命中的零售价档；后者应满足：毛利率<30.5%，且原零售价档政策价 < 成本×1.15。
- `=V?*1.05`（成本保底）应满足：低毛利单调保底之后仍有零售价档政策价 ≤ 成本，且 成本 < 政策 < 零售价。
- `=W?*0.8`（未触发保底）应满足：零售×0.8 ≥ 成本×1.15 或毛利率≥30.5%。
- 各档行数之和应等于日志里的 `预警政策 filled`；低毛利单调保底、成本保底命中数应分别与对应规则抽样一致。
