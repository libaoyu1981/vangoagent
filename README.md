<p align="center">
  <img src="web/apps/web-antd/public/vangoagent-logo.png" width="112" alt="VangoAgent Logo">
</p>

<h1 align="center">VangoAgent Community Source Edition</h1>

<p align="center">
  面向企业业务场景的智能体开发、运行与治理平台
</p>

<p align="center">
  <a href="https://vangoagent.com">官方网站</a>
  · <a href="#快速开始">快速开始</a>
  · <a href="COMMERCIAL-USE.md">商业授权</a>
  · <a href="CONTRIBUTING.md">参与贡献</a>
</p>

<p align="center">
  <a href="https://github.com/libaoyu1981/vangoagent/actions/workflows/community-release-gate.yml">
    <img src="https://github.com/libaoyu1981/vangoagent/actions/workflows/community-release-gate.yml/badge.svg" alt="Community Release Gate">
  </a>
  <img src="https://img.shields.io/badge/version-0.0.1-5b5bd6" alt="Version 0.0.1">
  <img src="https://img.shields.io/badge/Python-3.12-3776ab?logo=python&logoColor=white" alt="Python 3.12">
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/license-Community%20Source-00a67e" alt="VangoAgent Community Source License">
  </a>
  <img src="https://img.shields.io/badge/use-non--production%20only-e67e22" alt="Non-production only">
</p>

> [!IMPORTANT]
> 本仓库是 **VangoAgent 社区源码版（source-available）**，按照
> [VangoAgent Community Source License v1.0](LICENSE) 提供。它可免费用于学习、研究、
> 教学、开发、测试、非生产 Demo、PoC 和技术评估；**任何生产或商业使用均须事先取得
> 企业项目授权**。本许可证不是 OSI 认可的开源许可证，具体边界以
> [LICENSE](LICENSE) 和 [商业使用说明](COMMERCIAL-USE.md) 为准。

## VangoAgent 是什么

VangoAgent 是一套面向真实企业业务场景的智能体平台。它将 Agent Runtime、模型调用、
Skills、MCP、工具编排、RAG、记忆、权限审批、审计和可观测能力组合在一个统一工程中，
并配套 Web 管理端和 Java 管理底座，方便开发者研究和验证企业智能体的完整技术链路。

社区源码版聚焦非生产学习与技术评估。运行时固定执行社区策略：仅接受
`development`、`test` 或 `demo` 用途，遇到生产角色或企业治理能力请求时会
fail-closed（拒绝启动或拒绝操作），不会通过导入 `.lic` 原地升级为企业版。

## 核心能力

| 能力 | 社区源码版提供的内容 |
| --- | --- |
| Agent Runtime | 流式对话、工具调用、停止与重试纪律、上下文压缩、子 Agent 执行 |
| Skills 与 MCP | Skill 发现、激活和脚本执行，MCP 服务注册与能力接入 |
| 业务 Agent | 标讯、CRM、ERP、电商运营四个官方示例 Profile |
| RAG 与记忆 | 文档抽取、混合检索、引用链路、会话记忆和安全注入 |
| 运行治理 | RBAC、预算、审批、沙箱、工具治理、审计与敏感信息脱敏 |
| 自动化与集成 | 计划任务、Webhook、IM 适配和业务系统工具扩展 |
| 质量与可观测 | 运行事件、用量事实、评测、告警、发布门禁和恢复验证代码 |
| 全栈工程 | Python Agent 服务、Vue 管理端、Yudao/Spring Boot 管理底座 |

## 社区版边界

| 项目 | 社区源码版 | 企业版 |
| --- | --- | --- |
| 使用场景 | 学习、开发、测试、非生产 Demo、PoC | 命名最终客户和命名项目的生产使用 |
| 官方 Agent Profile | `biao`、`crm`、`erp`、`mall`，最多同时启用 3 个 | 按企业项目授权，不限制 Agent 数量 |
| 工作空间 | 最多 1 个 | 按企业项目授权，不限制工作空间和最终用户 |
| Skills / MCP | 非生产场景可用，无数量技术配额 | 可用于授权项目的生产运行 |
| 生产能力 | 不提供；生产角色 fail-closed | 由受控企业制品和企业项目授权提供 |
| License 签发与导入 | 本仓库不包含 | 由许可方内部受控系统签发和交付 |
| 支持服务 | 社区 Issue、文档和自行验证 | 可购买部署、支持、FDE、定制开发等服务 |

> [!NOTE]
> 社区源码版的技术配额不构成生产使用许可。修改源码、移除提示或绕过限制，均不会自动
> 取得生产、商用、OEM、下游交付、商标或官方支持权利。

## 官方示例 Agent

官方社区 Profile 目录固定为以下四个，默认启用 `biao`、`crm`、`erp`，可在
[`config.yaml`](config.yaml) 中改选，但同时最多启用三个。

| Profile | 名称 | 示例用途 | 配套 Skill |
| --- | --- | --- | --- |
| `biao` | 标讯助手 | 招投标公告检索、统计、预算口径和市场简报 | `biao-assistant` |
| `crm` | 客户营销 | 线索转化、客户分层、商机合同、回款和销售跟进 | `crm-marketing-assistant` |
| `erp` | 企业资源计划 | 采购、销售、库存、供应商、客户和存货价值分析 | `erp-resource-assistant` |
| `mall` | 电商运营 | GMV、商品库存、会员增长、售后退款和流量转化 | `mall-operation-assistant` |

仓库中可能保留其他通用代码、Skill 源码和测试材料，但社区运行时只会公开并允许启用上述
四个官方 Profile。

## 快速开始

### 1. 获取源码

```bash
git clone https://github.com/libaoyu1981/vangoagent.git
cd vangoagent
```

### 2. 运行可重复的社区门禁

需要 Python 3.12 和 [uv](https://docs.astral.sh/uv/)：

```bash
uv sync --extra dev
uv run --extra dev pytest tests/test_community_edition.py -q
uv run python tools/release/verify_public_tree.py . --require-release-metadata
```

这组命令验证社区运行策略、Profile 配额、生产拒绝策略、法律文件、SBOM 和公开目录边界，
是当前最短、最可靠的源码评估入口。

### 3. 启动本地 Agent API

[`deploy/community/compose.community.yml`](deploy/community/compose.community.yml) 是
Python Agent API 的本地评估起点，默认只绑定 `127.0.0.1:18000`。它不是 Web、Java、
数据库和模型服务的一键全栈部署。

启动前必须准备：

- 一个兼容 OpenAI Chat Completions 协议的对话模型；
- 一个兼容 `/embeddings` 的向量模型；
- 所选示例 Agent 需要的本地测试数据或外部依赖；
- 若启用 `biao`，还需要测试用 PostgreSQL DSN 和本地预算数据库；
- 仅使用您有权处理的非生产测试数据。

复制环境变量模板：

```bash
# Linux / macOS / Git Bash
cp .env.example .env
```

```powershell
# Windows PowerShell
Copy-Item .env.example .env
```

将自己的测试凭据写入 `.env`，并在 `config.yaml` 中补齐模型和 Embedding。以下仅展示
配置结构，请替换模型 ID，不要把真实密钥写入或提交到 `config.yaml`：

```yaml
default_model: community-chat
default_embedding: community-embedding

models:
  - name: community-chat
    use: vango_harness.models.openai_compat:OpenAICompatModel
    base_url: https://open.bigmodel.cn/api/paas/v4
    model: replace-with-chat-model-id
    api_key: ${GLM_API_KEY}

embeddings:
  - name: community-embedding
    use: vango_harness.embeddings.zhipu:ZhipuEmbeddingModel
    base_url: https://open.bigmodel.cn/api/paas/v4
    model: replace-with-embedding-model-id
    api_key: ${GLM_API_KEY}

biao:
  pg_dsn: ${BIAO_PG_DSN}
  budget_db: data/community-budget.db
```

启动 Agent API：

```bash
docker compose --env-file .env -f deploy/community/compose.community.yml up --build -d
```

验证健康状态与社区版本状态：

```bash
curl http://127.0.0.1:18000/health
curl http://127.0.0.1:18000/ready
curl http://127.0.0.1:18000/v1/edition/status
```

停止服务：

```bash
docker compose --env-file .env -f deploy/community/compose.community.yml down
```

> [!WARNING]
> 社区 Compose 仅用于本机非生产评估。不要修改为公网监听，不要导入生产数据、客户数据、
> 企业 `.lic`、安装请求、生产日志或其他受限材料。

## 系统架构

```mermaid
flowchart LR
    User["开发者 / 评估者"] --> Web["Vue 3 管理端<br/>Vben + Ant Design Vue"]
    Web --> Java["Java 管理底座<br/>Yudao / Spring Boot"]
    Web --> Gateway["Python API<br/>FastAPI Gateway"]
    Java --> Gateway

    Gateway --> Runtime["Agent Runtime<br/>vango_harness"]
    Runtime --> Skills["Skills / MCP / Tools"]
    Runtime --> Knowledge["RAG / Memory / Files"]
    Runtime --> Models["LLM / Embedding"]
    Gateway --> Data["SQLite / PostgreSQL"]

    Policy["Community Policy<br/>非生产 · 1 Workspace · 最多 3 Profiles"]
    Policy -.->|约束| Gateway
    Policy -.->|约束| Runtime
```

### 技术栈

| 层次 | 主要技术 |
| --- | --- |
| Agent 与 API | Python 3.12、FastAPI、Pydantic v2、Casbin |
| Agent 内核 | 流式模型协议、中间件管线、Tools、Skills、MCP、Subagents |
| Web 管理端 | Vue 3、Vben Admin、Ant Design Vue、pnpm 11 |
| Java 管理底座 | Yudao、Spring Boot、Maven，源码目标 JDK 17+，CI 使用 JDK 21 |
| 数据与检索 | SQLite、PostgreSQL、BM25、向量检索和可插拔 Embedding |
| 工程质量 | pytest、GitHub Actions、CycloneDX SBOM、公开树扫描 |

## 仓库结构

```text
.
├─ app/                    # API 网关、业务能力、治理与社区策略
├─ vango_harness/          # 框架中立的 Agent Runtime
├─ skills/                 # Skills 与业务能力扩展
├─ web/                    # Vue / Vben 管理端
├─ yudao/                  # Java / Yudao 管理底座
├─ deploy/community/       # 社区版本地评估容器
├─ tests/                  # 单元、契约和社区策略测试
├─ evals/                  # Agent 与 RAG 评测材料
├─ scripts/                # 审计、验证和工程辅助脚本
├─ tools/release/          # 社区公开树与发布元数据门禁
├─ sbom/                   # Python、Node.js、JVM CycloneDX SBOM
└─ THIRD-PARTY-NOTICES/    # 第三方许可证与归属说明
```

## 开发与验证

GitHub Actions 在每次推送到 `main` 以及每个 Pull Request 上执行四组门禁：

| 门禁 | 本地等价命令 |
| --- | --- |
| 公开树与发布元数据 | `python tools/release/verify_public_tree.py . --require-release-metadata` |
| Python 社区策略 | `uv run --extra dev pytest tests/test_community_edition.py -q` |
| Web 构建 | `cd web && corepack pnpm install --frozen-lockfile --ignore-scripts && corepack pnpm -r run --if-present stub && corepack pnpm run build:agent-web` |
| JVM 构建 | `cd yudao/ruoyi-vue-pro && mvn -DskipTests package` |

推荐的开发环境：

- Python 3.12；
- Node.js `^22.18.0` 或 `^24.0.0`，pnpm `>=11`；
- JDK 21（与社区 CI 一致）和 Maven；
- Docker Engine 与 Docker Compose v2（仅本地 Agent API 评估需要）。

## 文档导航

| 主题 | 文档 |
| --- | --- |
| 社区部署起点 | [`deploy/community/README.md`](deploy/community/README.md) |
| 示例配置 | [`config.yaml`](config.yaml) 与 [`.env.example`](.env.example) |
| 社区许可证 | [`LICENSE`](LICENSE) |
| 商业使用边界 | [`COMMERCIAL-USE.md`](COMMERCIAL-USE.md) |
| 贡献与 DCO | [`CONTRIBUTING.md`](CONTRIBUTING.md) |
| 安全漏洞报告 | [`SECURITY.md`](SECURITY.md) |
| 商标使用 | [`TRADEMARKS.md`](TRADEMARKS.md) |
| 版权与归属 | [`NOTICE`](NOTICE) 与 [`THIRD-PARTY-NOTICES/`](THIRD-PARTY-NOTICES/) |
| 软件物料清单 | [`sbom/README.md`](sbom/README.md) |

## 参与贡献

欢迎提交缺陷复现、文档改进、测试用例和聚焦的 Pull Request。提交前请阅读
[`CONTRIBUTING.md`](CONTRIBUTING.md)：

- 每个可合并提交都必须按照 DCO v1.1 添加 `Signed-off-by`；
- 不得提交客户资料、生产数据、密钥、Token、企业 `.lic` 或内部交付材料；
- 功能修改应附带对应测试和必要文档；
- 请通过 [GitHub Issues](https://github.com/libaoyu1981/vangoagent/issues) 报告普通缺陷或提出功能建议。

## 安全

安全漏洞不要提交公开 Issue、Discussion 或 Pull Request。请按照
[`SECURITY.md`](SECURITY.md) 的要求，将经过脱敏的漏洞报告发送至：

```text
license-authority@vangosoft.com
```

该邮箱仅用于安全漏洞报告，不是一般技术支持或商业咨询渠道。

## 常见问题

### 这是传统意义上的开源软件吗？

不是。本仓库公开源代码，但采用带有生产和商业使用限制的自定义社区源码许可证，属于
source-available，不是 OSI 认可的开源许可证。

### 公司内部可以免费做 PoC 吗？

可以，但必须保持为非生产学习、开发、测试或技术评估，不承担真实业务流程，不对客户验收，
也不处理生产或客户数据。边界不明确时，应在上线前取得书面确认。

### 修改源码或移除配额后可以用于生产吗？

不可以。技术修改不会改变许可证授予的权利，生产或商业使用仍需企业项目授权。

### 社区仓库可以导入企业 `.lic` 后升级吗？

不可以。本仓库不包含企业 License 签发、导入、信任根和生产交付工具。企业版通过受控的
企业制品和项目授权单独交付。

## 商业授权与专业服务

如需生产部署、企业项目授权、私有化交付、FDE、定制开发或书面 OEM 权益，请阅读
[`COMMERCIAL-USE.md`](COMMERCIAL-USE.md)，并通过
[VangoAgent 官方网站](https://vangoagent.com) 联系西安凡果软件技术有限公司。

## 许可证、商标与第三方组件

- VangoAgent 自有代码适用 [`LICENSE`](LICENSE)；
- 产品名称、Logo 和相关标识适用 [`TRADEMARKS.md`](TRADEMARKS.md)；
- 版权与发行说明见 [`NOTICE`](NOTICE)；
- 第三方组件按各自许可证提供，详见
  [`THIRD-PARTY-NOTICES/`](THIRD-PARTY-NOTICES/)；
- Python、Node.js 和 JVM 的依赖清单见 [`sbom/`](sbom/)。

---

<p align="center">
  Copyright © 2026 西安凡果软件技术有限公司
</p>
