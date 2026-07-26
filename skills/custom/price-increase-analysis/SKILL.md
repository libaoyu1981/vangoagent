---
name: price-increase-analysis
description: 商品部涨价单分析自动计算。当用户要求计算或生成某月涨价分析时触发，例如"计算2026年6月涨价分析"、"涨价分析"、"生成涨价单分析表"、"算一下这个月的涨价分析"等。本技能自动读取最新导出的"采购计划明细、商品采购计划、咸阳售价、医保限价集采目录"文件，按业务规则计算现进价、涨浮、毛利率、售价、周转、商品部意见、物价科意见、医保限价、中选价、挂网价，并输出带颜色标记的涨价分析表(xlsx)。输入文件全程只读。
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
    arkclaw_agent_dir: zjdAgent
    source_zip: D:\vango\arkclawskill\zjdAgent\price-increase-analysis.zip
    runtime:
      entrypoints:
        analyze:
          type: python
          path: .work/涨价分析.py
          cwd: .
    installed_by: codex-local-supply-chain
    installed_at: 1783492795
---
# 商品部 · 涨价单分析

把系统导出的原始表，自动加工成"涨价分析表"。**输入文件只读，结果输出到单独目录。**

## 触发后的执行步骤

### 1. 确定 Python 解释器
优先使用当前环境可用的 Python（含 openpyxl/xlrd 依赖）：`python`。如果 `python` 不可用，再尝试 `py`，或使用用户指定的 Python 解释器。

### 2. 运行脚本（唯一正版在 `.work/涨价分析.py`，从 Agent 根目录运行）
用 Bash 工具执行（`PY` 换成第 1 步的解释器，`ROOT` 换成 Agent 根目录 `zjdAgent/`）。脚本按当前工作目录定位输入/输出目录，务必在根目录运行：
```bash
cd "<ROOT>" && PYTHONIOENCODING=utf-8 "<PY>" .work/涨价分析.py
```
脚本会**自动**完成：
- 在数据目录 `./分析基础数据` 里，按"大概名称"取**最新**的 4 个输入文件（文件名里的日期是动态的，不用管）；
- 从主表文件名自动识别表头日期（如 `采购计划明细-2026-06-22` → "6月22日"）；
- 计算全部字段并输出到 `./涨价分析结果/涨价分析_时间戳.xlsx`。

> 数据目录不在默认位置时，加 `--data-dir "<目录>"`；要指定输出目录加 `--out-dir "<目录>"`。

### 3. 关于用户说的"年月"
脚本以**主表文件名里的日期**为准自动生成表头。一般直接运行即可。
- 若用户明确给了日期且想覆盖，用 `--date YYYY-MM-DD`（例如 `--date 2026-06-22`）。
- 运行后核对控制台打印的"[表头日期] …"是否与用户说的月份一致；不一致就提示用户"数据目录里最新的主表是 X 月，与你说的 Y 月不符，请确认是否已放入当月导出文件"。

### 4. 向用户汇报
读取脚本控制台输出（"结果统计"段）与输出文件路径，简要汇报：
- 用了哪 4 个输入文件、表头日期；
- 共多少条商品；
- 缺零售价/缺月销条数、现进价需人工复核条数、商品部/物价科意见分布；
- 输出文件路径（可使用相对路径）。
并提醒颜色含义：**现进价大红色(FF0000)=现进价<末次进价(降价)**、**现进价橙色=需人工复核**、绿色=同意但高于挂网价、浅红(意见列)=不同意购进/需要写入零售价。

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

## 计算口径（简表）
| 字段 | 口径 |
|---|---|
| 现进价 / 现供货商 | 各供应商报价最低值及其供应商（现进价<末次进价红色标记；药师帮平台微低价/异常低价橙色标记待复核）|
| 涨浮 / 毛利率 / 售价 / 周转 | 现进价−末次进价 / (零售价−现进价)/零售价 / 零售价+涨浮 / (总部库存+门店库存)/月销 |
| 结算属性/新商品线/月销 | 商品采购计划·Sheet 页 |
| 零售价 | 咸阳售价（缺则回退商品计划）|
| 总部/门店库存 | 主表"库存"字段 `总部/门店` 拆分 |
| 医保限价/中选价/挂网价 | 医保目录的 医保限价 / 1批集采 / 挂网价 子表 |
| 商品部意见 | 现进价>挂网价且(月销≥100或毛利率≥20%)→同意购进高于挂网价；月销<100且毛利率<20%→不同意购进；其余→同意购进 |
| 物价科意见 | 涨幅<3元且毛利率>15%→售价不变；否则→需要写入零售价 |

详细说明见 `references/使用说明.md`（含可调配置、与样表的逐列验证结果）。

## 排错
- 控制台中文乱码只是终端编码问题，**不影响 Excel 结果**。
- 提示缺依赖时：`"<PY>" -m pip install openpyxl xlrd`。
- 找不到某输入文件：让用户确认该类文件（采购计划明细 / 商品采购计划 / 咸阳售价 / 医保限价集采目录）已放入 `./分析基础数据`。缺数据提示中不要写本机绝对路径。
