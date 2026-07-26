---
name: mt-platform-report
description: 生成门管部第三方平台(美团/淘宝闪购/百姓乐/京东)月度报表。当用户要求"核算/计算某年某月第三方订单""计算某年某月外卖订单""计算/生成某月第三方平台报表""门管部月报""美团淘宝月度报表"等时触发。连Oracle取ERP成本、连MySQL取中台订单，结合美团基础数据下4个手动导出文件，按需求文档计算并写入结果表的「月」sheet完成行。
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
    arkclaw_agent_dir: mtAgent
    source_zip: D:\vango\arkclawskill\mtAgent\mt-platform-report.zip
    runtime:
      entrypoints:
        export:
          type: node
          path: .work/export_data.js
          cwd: .work
        compute:
          type: node
          path: .work/compute_report.js
          cwd: .work
        render_month:
          type: node
          path: .work/render_month.js
          cwd: .work
    installed_by: codex-local-supply-chain
    installed_at: 1783493301
---
# 门管部第三方平台月度报表

按 `京东美团等电商平台.docx` 需求，把美团 / 淘宝闪购 / 百姓乐健康小程序(/京东)的平台导出与
ERP 成本(Oracle)、中台订单(MySQL)结合，计算「月」报表「完成」行并写入 `导出结果/`。

底线与口径详见根目录 **SOUL.md**、**AGENTS.md**；本文件给执行步骤。运行脚本与依赖在 `.work/`，
账号密码在 `.work/dbcfg.json`(禁止外发/提交/打印)。

## 触发条件
- "核算/计算 2026年5月 第三方订单""计算 2026年5月 外卖订单""计算/生成 2026年5月 第三方平台报表""门管部月报""美团淘宝闪购月度报表"等（核算/计算 + 年月 + 第三方订单/外卖订单/平台报表）。
- 先确认报表期间(年-月)；据此设置 `.work/config.js` 的 `REPORT`(或环境变量 `YM`)，并核对 `美团基础数据/` 里 4 个文件是否为该月。

## 运行时输入
- `美团基础数据/` 下 4 个手动导出(每月更新，文件名写入 `config.FILES`)：
  - 美团商品明细(算美团毛利率)
  - 美团账单详情(`订单明细` sheet：美团 订单数/佣金/退单数/销售金额)
  - 淘宝单供应商汇总(`销售账单明细` sheet：淘宝 订单数/佣金/退单数/销售金额)
  - 淘宝连锁…订单明细(`订单导出` sheet：算淘宝毛利率)
- 数据库：Oracle `xybxl.yw_kck`(成本) + MySQL `oms.so`(中台订单)，只读。
- 样表(2026-07 起)：`导出结果/<年>第三方平台报表.xlsx`(当年，写入目标，4 sheet：月计划/月/季度/年)＋`导出结果/<年-1>第三方平台报表.xlsx`(上一年，作 同期/环期 数据源)。见下「新样表工作流」。
  - 旧的根目录 `结果表.xlsx` 单块模板 / `结果表_生成` 输出**已废弃**，compute 不再使用。

## 执行流程
```powershell
# 首次：装依赖
npm --prefix .work install

# 1) 确认期间与文件名后，一键：连库导出 + 计算 + 写结果 + 打印对账
npm --prefix .work run all

# 仅重算(数据库已导出过)：
npm --prefix .work run compute
```
- 结果写入 `导出结果/<年>第三方平台报表.xlsx`「月」sheet 对应月区块（compute 写全 7 行，写前自动备份到 `_备份/`）；控制台打印各平台明细与对账。
- 连不上库：用 `.work/data/` 已有导出兜底，并明确声明数据日期。

## 新样表工作流（2026-07 起）
样表改为年份命名两份（见「运行时输入」）。读写逻辑集中在 `.work/report_lib.js`，两种入口：
```powershell
# ① 完成数据齐（当月已结束 + 4 个手动导出到位）：compute 一次写全 7 行
$env:YM='2026-05'; npm --prefix .work run all      # 连库导出 + 计算写区块 + 对账
npm --prefix .work run compute                     # 仅重算
# ② 完成数据未齐（当月未结束等）：只写 月计划/环期/同期 3 行
node .work/render_month.js 7
```
- **月计划**行 ← 当年报表「月计划」sheet 同月：B/C/D=值、H销售毛利率=`C/B`公式、I客单价=值。
- **环期**行 ← 上月「完成」行（1 月的上月=去年 12 月，取上一年报表）；**同期**行 ← 去年同月「完成」行（取上一年报表）。环期/同期行：B/C/D/E/F/J/L 存**值**；G=`C-F`、H=`C/B`、I=`B/D`、K=`J/D` 存**公式**。
- **完成**行(compute)：B/C/D/E(佣金比例手动)/F/J 存值、L(经营品种数)手动保留；G/H/I/K 公式。
- **完成率**=`完成/月计划`(B/C/D/H/I)、**环比**=`(完成−环期)/环期`(全列)、**同比**=`(完成−同期)/同期`(全列)。
- 安全：写前自动备份到 `导出结果/_备份/`；**绝不 `stripFormulas`**（新样表含 240+ 公式，只改目标行即完整保留）；经营品种数为手动项，区块被清空后无原值可留时留空并告警；写入前须**先关闭 Excel**（否则 EBUSY）。

## 关键规则（详见 AGENTS.md §5）
- 成本=`yw_kck.jj`；美团按 店内码→货号、空则 UPC→条码；淘宝**只按 商品自定义ID→货号**匹配。**两平台一致：匹配不上成本价的行整行删除，不计入毛利率分子/分母**（美团 2026-07-03 由"记0留分母"改为删行；淘宝不用条码兜底）。
- 文档把淘宝两文件用途写反、中台SQL漏写最后一天——已按实际列结构 + 整月修正。
- 手动项(月计划、经营品种数、佣金比例0.1141)保留模板原值，不覆盖。
- 销售金额=净额(美团[商品总价+商品补贴,全部行,含取消冲减] + 淘宝[商品金额+补贴,补贴为负值直接加] + 百姓乐订单总金额)；毛利额=各平台销售金额×毛利率(仅美团+淘宝)。美团2026-07-03由"完成毛额"改为"全部行净额"(业务核算值90768.96)。

## 交付前自检（见 SOUL.md）
- 数据来源(实时/兜底+日期)已写明；4 个文件月份正确(尤其美团商品明细)。
- 「生成值 vs 模板」对账：销售金额/订单数/佣金/退单数应吻合；毛利额差异给根因。
- 手动项未被覆盖；结果落 `导出结果/`，未破坏根目录模板；全程未泄露凭据。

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

## 已知差异
若美团商品明细非目标月份(如给了6月文件算5月报)，毛利额/扣点后毛利额/销售毛利率会偏低；
需换对应月份的美团商品明细方可复现。季度/年 sheet 需多月数据聚合，单月数据只生成「月」sheet。
