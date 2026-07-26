# VangoAgent 项目简报（待审）

> 评审日期：2026-07-24
> 评审范围：全仓库（`app/`、`vango_harness/`、`web/`、`tests/`、`deploy/`、`docs/`、`evals/`、`scripts/`）
> 评审方法：代码走查 + 文档审计 + 配置分析，所有结论均附文件路径证据
> 密级建议：内部

---

## 一、项目概览

**VangoAgent（凡果企业级智能体平台）** 是面向企业场景的智能体开发、运行与治理平台，覆盖 Agent Runtime、企业控制台、模型与工具编排、Skills、MCP、RAG、权限审批、审计与可观测能力。

| 维度 | 现状 |
|---|---|
| 代码规模 | Python 后端约 5.5 万行（`vango_harness/` 73 文件 + `app/` 253 文件）；前端 1372 个 `.vue`；测试 145 个文件 |
| 技术栈 | FastAPI + Pydantic v2 + Casbin + SQLite/PG 双后端；Vue 3 + Vben Admin 5.7 + antd + Pinia；Yudao（Java）身份服务 |
| 业务形态 | 7 个行业 Agent Profile：招投标(biao)、延长物流(yanchang)、佰美基因检验(jianyan)、百姓乐大药房(baixingle)、CRM、ERP、电商运营(mall) |
| 部署状态 | **内部部署完成，公网与商业交付双阻断**（`docs/status/current-state.md`） |
| 当前门禁 | 公网 `NO_GO_PUBLIC`；RAGFlow `NO_GO_FIX`（answerable accuracy 0.3333）；Control Plane v2 P31 blocked |

**一句话定位**：一个工程治理严谨、文档纪律罕见地好的 pre-GA 企业级 Agent 平台，处于"内部 demo 已部署、公网与商业交付双双未解锁"的关键阶段。

---

## 二、客观评价

### 2.1 架构设计：8.5 / 10（优秀）

**亮点**

1. **分层边界严格单向**：`app → vango_harness` 依赖方向经全仓检索验证，harness 内零处 `from app.*`。框架中立核心（消息/模型/中间件/工具/循环）与业务网关彻底解耦，`pyproject.toml` 已将两者打包为独立 wheel，为未来 SDK 化预留了路径。
2. **Agent 循环核心设计成熟（9/10）**：`vango_harness/loop.py`（419 行）具备同类自研平台中一流的停止纪律——软工具上限（`SOFT_TOOL_CAP=10`）、连续低产出强制收口、工具结果 12000 字符截断防窗口灌满、`_FINISH_NUDGE` 强制作答注入；工具去重采用 `(名称, 规范化参数)` 跨步短路且失败不占坑允许真重试；异常经 `asyncio.gather(return_exceptions=True)` 回灌结构化错误让模型自纠，不悬空。
3. **中间件洋葱模型 + 纵深防御**：`middleware/base.py` 洋葱链组装 12 个中间件，顺序讲究（Budget→Sandbox→RBAC→…→Audit）。RBAC 实现**双强制点**——`before_agent` 阶段过滤工具 schema（模型根本看不到无权工具）+ `wrap_tool_call` 调用前再校验，纵深防御到位。
4. **多项目扩展机制清晰**：`app/projects/base.py` 定义 `Project` Protocol + Registry，新增行业项目 = 实现接口 + 注册一行，组合根零改动。

**短板**

- **网关层 god object**：`app/gateway/main.py` 单文件 8917 行、140 个端点全部 `@app.get/post` 直挂、全仓 **0 个 APIRouter**。gateway 内部虽有 30+ 子模块，路由层未拆分，是全仓最大的结构性风险。
- 模型抽象层仅 OpenAICompat 一个 provider 实现，无跨模型 failover 机制。

### 2.2 代码质量：8 / 10（良好偏优）

**亮点**

- 全量 `from __future__ import annotations`，Protocol / frozen dataclass / Literal / pydantic v2 使用规范；全仓 **零裸 `except:`**、零 TODO/FIXME；中文 docstring 质量高，讲"为什么"（设计折衷、P0/P1 分期依据）而非复述代码。
- 安全细节到位：飞书 webhook 采用 AES-CBC 解密 + `timing_safe_equal` + 时间戳/体积三重校验（`platforms/feishu.py`）；审计日志 append-only + SHA256 哈希链单事务读写防并发分叉；记忆系统注入前经 `sanitize_memory_for_injection` 防记忆投毒——此类细节在同类项目中罕见。

**短板**

- 超长文件集中：`gateway/main.py` 8917 行、`pg_repo.py` 1707 行、`file_center.py` 1201 行、`im/store.py` 1116 行。
- 历史命名残留："superagent" 散布于文档与 `enterprise_rollout/contracts.py` 等 3 个 py 文件；仓根混入 `tmp-uvicorn-*.log`、`tmp/`、`skills/jianyan-analysis.zip` 等临时/二进制产物。
- `registry.py` 使用全局可变状态与配置字典魔法键，存在隐患。

### 2.3 功能完整度：7 / 10（广度足够，关键链路未收口）

**已建成能力矩阵**

| 能力域 | 成熟度 | 证据 |
|---|---|---|
| Agent 循环/工具/子 Agent | ★★★★★ | `vango_harness/loop.py`、`subagents/executor.py`（超时回收、异常五分类） |
| 安全治理（RBAC/RLS/审计/预算/审批/沙箱） | ★★★★★ | Casbin 双强制点、RLS fail-closed、预算 kill switch、Approval 三段式 |
| RAG 检索链路 | ★★★☆☆ | 向量+BM25+RRF(k=60) 融合 + rerank + 引用校验齐备，但 **live eval 准确率仅 0.3333，门禁 `NO_GO_FIX`** |
| 可观测性 | ★★★★☆ | 约 20 个模块（telemetry envelope/redaction、usage ledger、alert、incident） |
| 自动化/IM/文件中心/记忆 | ★★★★☆ | 调度器 kill switch、飞书加密 webhook、文件全生命周期、防投毒记忆 |
| 前端控制台 | ★★★★☆ | 自研 `views/superagent/` 56 页：聊天流式、control-v2 治理台、文件/技能中心 |
| 公网服务能力 | ★☆☆☆☆ | 备案/WebBlock/443/TLS/public smoke 全部未收口 |

**核心判断**：平台的"骨架与内脏"完整度很高，但两个面向客户的关键交付物——**RAG 问答质量**与**公网可达性**——尚未通过自设门禁。功能完整度的瓶颈不在"做没做"，而在"验没验过"。

### 2.4 可维护性：7.5 / 10

**正面因素**

- 测试体系 9/10：145 个测试文件按 P 系列里程碑组织，单元/金样本/契约/preflight/审计/生产资产校验六类齐备；"每个里程碑 = 审计脚本 + 契约测试 + preflight + 运维探针"四件套制度（31 个 `audit_pXX` 脚本与里程碑一一对应）。
- 文档治理成熟：355 份受控 Markdown，门户/治理规范/状态账本三级架构，"历史文档只对记录时基线有效"的纪律有效防御了"文档声称完成但代码未完成"的常见失控。
- 配置版本化走 proposed→approved→active→rolled_back 全生命周期含 diff/hash。

**负面因素**

- 8917 行网关单文件是新人 onboarding 与并发开发的最大障碍。
- 前端遗留 1300+ yudao 脚手架页面（bpm/crm/erp/iot/mes/wms 等 14 域）与自研 56 页并存，裁剪不彻底，包体与认知负担双膨胀。
- CI 定义不在仓库内（依赖外部 CodeArts），无覆盖率工具配置，新贡献者无法在本地复现完整门禁。
- `scripts/` 根目录混入 `_eval_*.json`、`chat_test_tmp.py` 等临时产物。

### 2.5 工程治理（附加维度）：9 / 10 —— 本项目的差异化优势

67 个 sprint 记录、签署包、独立评审、威胁模型、ADR 成体系；Gate 结论使用 `NO_GO_FIX` / `GO_PROD_LIMITED` / `APPROVED_RISK_EXCEPTION_NOT_PASS` 等精确语义，且明确"风险例外不是 PASS"，敢于自我否定（P31 blocked、CI 声明失效主动勘误）。生产 compose 加固极致（`cap_drop: ALL`、`no-new-privileges`、镜像 SHA pin、数据面零宿主机端口）。这套治理体系是同类 pre-GA 项目中罕见的高水平，也是未来向企业客户销售时的信任资产。

---

## 三、技术优化建议

### 3.1 架构与性能（优先级：高 → 中）

| # | 建议 | 理由与依据 | 预期收益 |
|---|---|---|---|
| A1 | **按域拆分 `gateway/main.py` 为 APIRouter 模块**（chat/rag/control/files/automation/governance 等 8-10 个路由域） | 8917 行单文件是全仓最大技术债；拆分是纯机械重构，风险低 | 降低合并冲突、提升 review 效率、为端点级中间件差异化打基础 |
| A2 | **建立模型层 failover 与多 provider 抽象** | 当前仅 GLM 单点（`openai_compat.py`），企业客户常有国产化/私有化模型要求 | 消除模型单点，支撑销售面"模型中立"叙事 |
| A3 | **RAG 质量专项攻坚** | answerable accuracy 0.3333 是阻断性缺陷；建议：①失败 case 归因分类（检索miss/重排错/生成幻觉）；②向量后端从 numpy 暴力检索迁 pgvector；③引用校验从字符串匹配升级为语义校验；④扩充 evals 金样本（当前仅 15 条 gate case） | 解锁 `NO_GO_FIX`，RAG 是企业 Agent 的核心卖点 |
| A4 | **补齐覆盖率度量**（pytest-cov + vitest coverage 阈值） | 145 个测试文件无覆盖率基线，无法识别测试盲区 | 让"必绿"门禁从定性走向定量 |
| A5 | 前端裁剪 yudao 脚手架未用模块，自研状态管理收敛至 Pinia | 1300+ 页面 vs 实际用 56 页 | 构建提速、包体减小、安全攻击面收敛 |

### 3.2 安全（优先级：高）

1. **收口数据安全例外**：当前生产基线恢复未经 PII/secret 扫描、无异地备份，均为 `APPROVED_RISK_EXCEPTION_NOT_PASS`——demo 可接受，**商业交付前必须消除**（`docs/audits/` §4.2.5）。建议建立恢复前强制扫描门禁 + 异地备份最小方案。
2. **轮换与卫生**：生产 Runbook 曾出现个人 SSH key、pgvector 明文口令残留（本轮已整改），建议将 `secret_leak_scan.py` 纳入 pre-commit 与 CI 双门禁，并建立凭据轮换 SOP。
3. **消除 RLS 危险兜底**：`_ALLOW_UNSCOPED=True` 兼容路径是已记账技术债，建议随 yudao 降级端点退役一并移除，坚持 fail-closed。
4. **CORS 收敛**：`cors.origins: ["*"]` 生产必须改为显式域名白名单（config.yaml 已注释提示，但未强制执行，建议加启动校验）。

### 3.3 可扩展性（优先级：中）

1. **持久化向 PG 收敛**：SQLite 单文件承载会话/审计/记忆/自动化等 17 个 `.db`，双写迁移框架（`dual_write.py`）已就绪，建议制定分域迁移时间表，并在迁移完成后退役 SQLite 路径以降低维护面。
2. **HA 路线补课**：当前明确单节点无 HA（`deploy/production/README.md` 自述），与企业级定位存在张力。已有 `leader_lease`、`outbox`、`effect_journal` 等 HA 原语，建议按"先 warm standby + 恢复演练、后真多活"两步走，并把 `p29_failover.py` 混沌演练常态化。
3. **CI 定义入库**：将 CodeArts pipeline 以代码形式落盘仓库（pipeline-as-code），消除"本地 PASS ≠ 持续门禁"的断层。
4. **仓库卫生**：清理根目录 tmp 产物与二进制 zip，`.gitignore` 补规则；统一 superagent→vangoagent 命名残留。

---

## 四、商业运营建议

### 4.1 市场定位（中肯判断）

当前产品处于 **pre-GA**：内部 demo 就绪，公网未通、RAG 未过门禁、许可证机制仅草案（`docs/architecture/designs/vangoagent-product-license-technical-design-2026-07-24.md`）。从 agent_profiles 可见已锁定招投标、延长物流、佰美基因、百姓乐大药房等**具体命名行业客户**，走的是"行业 Agent 定制交付"路线。

**定位建议**：
- **不要做通用 Agent 平台与大厂正面竞争**。项目的真正壁垒是"治理纵深"（RBAC/RLS/审计哈希链/预算/审批/RAG 门禁）——这恰是国央企、医疗、医药流通等强监管行业采购 AI 时的第一顾虑。建议定位语从"企业级智能体平台"锐化为 **"强监管行业可审计的智能体交付平台"**。
- 用治理资产做销售武器：把 sprint 门禁记录、审计链演示、威胁模型打包进 POC 材料，这是竞品（尤其套壳类 Agent 产品）短期内拿不出的证据链。

### 4.2 用户增长策略

1. **单点打透再复制**：当前 7 个 profile 铺开但 RAG 核心链路未过门禁，建议资源向 1-2 个已具数据基线的客户（biao 招投标 86 万行、jianyan 检验 196 万行）倾斜，先产出**可公开引用的标杆案例**（客户背书 + 量化收益，如"标讯检索工时下降 X%"），再横向复制。
2. **公网收口是增长的前置条件**：官网 `NO_GO_PUBLIC` 意味着当前连"留资获客"链路都不存在。建议将备案/443/TLS/public smoke 列为最高优先级运营事项，官网先行承载"宣传 + 受控 Demo + 留资"三功能。
3. **社区版作为漏斗顶层**：许可证设计已规划"社区源码版受限运行"，建议明确社区版边界（如单项目/单 profile/禁商业生产），用开源换取开发者心智与销售线索，但**防绕过与公钥保护必须在发布前实施**，否则商业化防线形同虚设。
4. **交付资产产品化**：67 个 sprint 沉淀的 runbook、审计脚本、恢复演练工具，可包装为"企业 AI 治理咨询"增值服务，把工程文化直接变现。

### 4.3 盈利模式优化

- **当前模式判断**：私有化 license + 交付服务（永久授权、按命名客户/项目/部署签发）是合理起步，但纯一次性 license 在 Agent 时代有两个隐患：①客户持续消耗模型 token 而厂商无持续收入；②Agent 平台价值随使用深度增长，一次性定价捕捉不到。
- **优化建议**：
  1. **License + 年度维保（ASN）分层**：永久授权保底层，年度维保（建议 license 价 18-22%）提供版本升级、门禁审计报告、RAG 金样本更新——把已建成的 eval/audit 体系变成续约理由。
  2. **按 Agent Profile 模块化计价**：治理包（审计/RLS/审批）、RAG 知识包、IM 接入包分别定价，让客户从单一场景低门槛进入、按价值扩展。
  3. **审慎探索效果分成**：对招投标"中标线索"、药店"近效期损耗降低"等可量化场景，成熟期可谈效果挂钩条款，但需在数据归因机制（现有 usage ledger 可支撑）完善后再推。
  4. **FDE（前置部署工程师）模式保持人工服务定位**（与设计草案一致），不急于产品化——现阶段每个交付项目都是打磨产品与积累行业 know-how 的机会。

### 4.4 商业化的三大前置风险（按紧迫度排序）

| 优先级 | 风险 | 不解决的后果 |
|---|---|---|
| P0 | RAG 质量 `NO_GO_FIX`（accuracy 0.3333） | 核心卖点不成立，POC 即翻车 |
| P0 | 公网/备案未收口 | 无官网、无 demo、无获客入口 |
| P1 | 许可证机制仅草案、防绕过未实施 | 社区版发布即被盗用，商业化防线失守 |

---

## 五、结论

VangoAgent 是一个**治理纵深显著优于同类、工程文化严谨、但关键交付链路尚未收口**的 pre-GA 企业级 Agent 平台。技术上，当务之急是拆网关单文件、攻 RAG 质量、补 CI/覆盖率基线；商业上，应收敛定位为"强监管行业可审计的 Agent 交付平台"，以 1-2 个标杆客户打透后复制，并用"license + 维保 + 模块化计价"建立持续收入结构。

**建议的 90 天行动清单**：

1. RAG 质量专项（准确率 0.33 → 门禁通过）——P0
2. 公网收口（备案/443/TLS/public smoke）——P0
3. `gateway/main.py` 按域拆 APIRouter ——P1
4. 数据安全例外消除（PII 扫描 + 异地备份）——P1
5. 许可证防绕过实施 + 社区版边界定义 ——P1
6. CI 入库 + 覆盖率基线 ——P2
7. 前端 yudao 脚手架裁剪 ——P2

---

*本简报基于 2026-07-24 工作树状态生成；涉及历史状态的判断以 `docs/status/current-state.md`（基线 89ab3cb6）为准。*
