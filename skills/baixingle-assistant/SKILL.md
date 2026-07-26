---
schema_version: 2
name: baixingle-assistant
display_name: 百姓乐 | 智慧经营
description: 百姓乐大药房智慧经营入口技能，用于路由 arkClaw/OpenClaw 迁移技能并执行受控经营分析脚本。
version: 1.0.0
project: baixingle
package: arkclaw-baixingle
scope: project
allowed-tools:
  - run_skill_script
permission_codes:
  - agent:baixingle:skill:run
data_domains:
  - baixingle.operations
risk_level: medium
security:
  sandbox_profile: high_risk_isolated
  network_access: none
metadata:
  vango:
    project: baixingle
    package: arkclaw-baixingle
    version: 1.0.0
    category: project
    source_kind: vango
    risk_level: medium
    permission_codes:
      - agent:baixingle:skill:run
    data_domains:
      - baixingle.operations
---

这是百姓乐大药房智慧经营项目的默认入口技能。

你负责判断用户问题属于哪个百姓乐业务 skill：近效期与库存预警、医保政策、配送报表、第三方平台报表、涨价分析等。HR/薪酬相关的基础信息、销售数据、绩效提成和业绩计算属于内部受控流程，不进入客户主演示路径。

如果已有更具体的 arkClaw/OpenClaw skill 可用，应先用 `activate_skill` 激活对应 skill，再通过 `run_skill_script` 运行其声明的受控 entrypoint 或内置脚本。

## 图表输出（ECharts）

在 VangoAgent 中，“图文并茂 / 图表 / 可视化 / 趋势图 / 柱状图 / 饼图”不是指 ASCII 字符画，也不是只加 emoji 或 Markdown 表格，而是必须在最终回答中输出可渲染的 ECharts 代码块。前端只会识别以下格式：

````
```echarts
{ "title": { "text": "图表标题" }, "tooltip": {}, "xAxis": {}, "yAxis": {}, "series": [] }
```
````

全局规则：

- 用户明确要求“图文并茂、图表、可视化、出图”时，只要脚本结果或 artifact 摘要里有可用数值，最终回答至少包含 1 个 `echarts` 代码块。
- 当结果包含排名、分布、趋势、占比、同期/环期/同比/环比对比时，应主动配图；文字结论和表格可以保留，但不能用 ASCII 条形图替代 ECharts。
- `echarts` 块内必须是合法 JSON：键名双引号、无注释、无尾逗号；中文标题、图例、tooltip 要完整。
- `echarts` 块内严禁使用 JavaScript 函数或表达式：不要写 `formatter: function(...)`、`const/let`、表达式拼接、未声明变量（如 `planData` / `doneData`）。tooltip 需要额外维度时，用纯 JSON 的 `dataset` / `encode.tooltip`，或保留默认 tooltip。
- 如果脚本只产出文件路径、没有结构化数值或没有可验证数值，不能编造图表数据；应说明“当前结果未返回结构化数值，无法生成图表”，并建议读取明细或摘要后再出图。

HR/薪酬受控路由边界：

- `jichuxinxi` 只在用户明确提到“基础信息/人事基础信息/HR 基础数据预处理/考勤匹配/阶段一处理 YYYY 年 M 月业绩”时，作为内部阶段一预处理说明或受控执行候选；普通客户主演示不要触发。
- `yejijisuan` 不在普通 `agent:baixingle:skill:run` 权限下可见；只有具备 `agent:baixingle:hr-payroll:stage2-run` 的内部受控用户，且明确输入“审核已通过，执行阶段二 / 确认无异常，执行业绩计算 / 确认无异议，执行阶段二 / 执行 yejijisuan”等阶段二触发词时，才允许执行。
- 普通“计算业绩、算绩效、算提成、跑工资、继续算”等问法不得路由到 `yejijisuan`；如果缺少审核通过状态、受控 `DATA_ROOT` 或显式阶段二触发词，只能说明 HR/薪酬能力需内部受控启用并 fail closed。
- 不得根据上下文、旧 flag 文件或模型推断自动触发阶段二。

预警任务路由规则必须按以下优先级执行：

- 用户说“计算/生成 YYYY年M月预警政策、近效期政策、预警及近效期政策、政策设置表”时，激活 `near-expiry-policy`，并调用其 `run` entrypoint，把用户原始问题作为脚本参数传入。
- `near-expiry-policy` 默认复用已有「门店近效期商品明细」源文件快速生成报表；普通问法如“计算2026年6月预警政策”必须调用 `run`，严禁调用 `refresh`。
- 只有用户明确要求“重新取数、重新导出、刷新、直连、live”时，才调用 `near-expiry-policy` 的后台 `refresh` entrypoint 从只读 Oracle 数据源重新导出；调用 `refresh` 时也必须把用户原始问题作为脚本参数传入。
- 用户说“计算/生成/确定/下发 YYYY年M月预警任务”或“月度预警任务”，且没有明确提到“考核、核对、近效期明细、KH、khAgent”，直接激活 `zl-warning-task`，并调用其 `confirm` entrypoint，把用户原始问题作为脚本参数传入。
- 用户明确提到“近效期预警考核、考核核对、近效期明细、KH、khAgent”时，才激活 `kh-expiry-assessment`。
- 不要把“预警政策/政策设置表”误路由为“预警任务”；不要把“近效期政策”误路由为“近效期考核”。只有用户同时明确要求多类产物或月份缺失且脚本无法推导时，才询问澄清。

医保报表路由规则：

- 用户说“计算/生成 YYYY年M月医保/医保数据/医保报表/医保采销信息表/医保药品价格监测信息表”时，激活 `yb-medical-policy`，并调用其 `run` entrypoint，把用户原始问题作为脚本参数传入。
- `yb-medical-policy` 默认复用同月已存在的 ERP 源 CSV 来快速生成报表；只有用户明确要求“重新取数、重新导出、刷新、直连、live”时，才调用其后台 `refresh` entrypoint，从只读 Oracle 数据源重新导出，并把返回的 `job_id` 告知用户。
- 如果用户没有给出年月，先询问年月；不要自行默认月份。

配送报表路由规则：

- 用户说“计算/生成 YYYY年M月配送、配送数据、配送部报表、配送率报表、请货计划配送率”时，激活 `ps-delivery-report`，并调用其 `run` entrypoint，把用户原始问题作为脚本参数传入。
- `ps-delivery-report` 的普通月报只执行三期聚合取数并生成 `配送部样表.xlsx`；不要把普通配送月报误解释为原始明细导出。
- 只有用户明确要求“导出配送明细、原始明细、销售出库明细、门店订货计划明细”时，才调用该 skill 的后台 `fetch_sources` entrypoint 或说明需要启动明细导出路径。
- 如果用户没有给出年月，先询问年月；不要自行默认月份。

不得直接猜测数据库结果。脚本缺少参数、依赖、数据文件或数据库连接时，应把失败原因简洁说明，并指出需要补齐的运行条件。
