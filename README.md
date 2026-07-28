<p align="center">
  <img src="web/apps/web-antd/public/vangoagent-logo.png" width="112" alt="VangoAgent Logo">
</p>

<h1 align="center">VangoAgent Community Source Edition</h1>

<p align="center">面向企业业务场景的智能体开发、运行与治理平台</p>

<p align="center">
  <a href="https://vangoagent.com">官方网站</a>
  · <a href="#最快开始">最快开始</a>
  · <a href="#完整源码构建">完整源码构建</a>
  · <a href="COMMERCIAL-USE.md">商业授权</a>
  · <a href="CONTRIBUTING.md">参与贡献</a>
</p>

<p align="center">
  <a href="https://github.com/libaoyu1981/vangoagent/actions/workflows/community-release-gate.yml">
    <img src="https://github.com/libaoyu1981/vangoagent/actions/workflows/community-release-gate.yml/badge.svg" alt="Community Release Gate">
  </a>
  <img src="https://img.shields.io/badge/version-0.0.2-5b5bd6" alt="Version 0.0.2">
  <img src="https://img.shields.io/badge/Python-3.12-3776ab?logo=python&logoColor=white" alt="Python 3.12">
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/license-Community%20Source-00a67e" alt="VangoAgent Community Source License">
  </a>
  <img src="https://img.shields.io/badge/use-non--production%20only-e67e22" alt="Non-production only">
</p>

> [!IMPORTANT]
> 本仓库是 **VangoAgent 社区源码版（source-available）**。它可免费用于学习、研究、
> 教学、开发、测试、非生产 Demo、PoC 和技术评估；**生产或商业使用须事先取得企业项目
> 授权**。完整边界以 [LICENSE](LICENSE) 和 [COMMERCIAL-USE.md](COMMERCIAL-USE.md) 为准。
> 它不是 OSI 认可的开源许可证，也不能通过导入 `.lic` 升级为企业生产版。

## VangoAgent 是什么

VangoAgent 将 Agent Runtime、模型调用、Skills、MCP、工具编排、RAG、记忆、权限审批、
审计和可观测能力组织在一个工程中。社区源码版提供 Python Agent API、Vue 管理端和
Yudao/Spring Boot 管理底座的可构建源码，适合完成本地技术验证。

社区运行时固定为非生产策略：只允许 `development`、`test` 或 `demo` 用途；默认创建一个
本地 Workspace，并启用 `crm`、`erp`、`mall` 三个示例 Agent Profile。生产角色、企业授权
导入和客户交付能力会被拒绝。

## 选择路径

先按目标选择一条路径，避免为了编译前端或 Java 源码而先配置模型服务：

| 目标 | 从这里开始 | 需要准备 | 完成标志 |
| --- | --- | --- | --- |
| 先体验 Agent API | [最快开始](#最快开始) | Python 3.12、uv、GLM 测试密钥 | `/v1/chat` 返回 `event: final` |
| 验证全部源码可构建 | [完整源码构建](#完整源码构建) | Python 3.12、uv、Node.js 24、JDK 21、Maven | Python、Web、JVM 三组构建通过 |
| 使用容器运行本地 API | [Docker 本地评估](#docker-本地评估可选) | Docker、GLM 测试密钥 | `http://127.0.0.1:18000/ready` 返回 200 |

## 最快开始

目标是在一个新克隆中启动 Python Agent API，确认健康状态、社区状态、会话和流式对话。
这条路径不需要 Docker、Web、Java 或数据库服务，但需要一个可用的 GLM API Key。
如果暂时没有模型密钥，可先完成“完整源码构建”中的 Python runtime smoke；它验证启动、
社区状态和 bootstrap 鉴权，但不会验证真实模型对话。

### 1. 前置条件和克隆

准备 Python 3.12、[uv](https://docs.astral.sh/uv/) 和 Git。默认配置使用智谱 GLM 的
OpenAI-compatible Chat Completions API 及 embedding API；如需使用其他兼容提供商，请在
完成本路径后再修改 `config.yaml`。

安装后先确认当前 PowerShell 能找到正确的 Python 和 uv：

```powershell
python --version
uv --version
```

预期第一条显示 Python `3.12.x`。若 `uv` 未找到，按上面的 uv 安装链接完成安装并重新打开
PowerShell，再继续下面的命令。

```powershell
git clone https://github.com/libaoyu1981/vangoagent.git
Set-Location vangoagent
```

先检查刚取得的公开发行物。此命令在创建虚拟环境之前运行，检查法律文件、SBOM、发布证据
和公开目录边界：

```powershell
python tools/release/verify_public_tree.py . --require-release-metadata
```

预期输出：`community public-tree gate passed`。之后由 `uv` 创建的 `.venv`、测试缓存和本地
`data/` 不属于发行物，门禁会明确排除它们；普通源码和未知文件仍会被 fail-closed 扫描。

### 2. 配置本地凭据

复制环境变量模板，生成一次仅在本机使用的 bootstrap token：

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
$bootstrapToken = python -c "import secrets; print(secrets.token_urlsafe(48))"
$bootstrapToken
notepad .env
```

将刚才输出的完整 token 填到 `.env` 的
`VANGO_COMMUNITY_BOOTSTRAP_TOKEN=` 等号后面（不要加引号），再将
`GLM_API_KEY=replace-with-your-own-local-key` 改成自己的非生产测试密钥。不要提交 `.env`、
token、模型密钥、生产数据或客户数据。

`VANGO_COMMUNITY_BOOTSTRAP_TOKEN` 是本地 mock 鉴权的 Bearer token，不是模型 API Key。
服务启动和后续 API 调用都使用同一个 token。默认 `config.yaml` 已包含 `glm-5.2` 和
`zhipu-embedding-3`，不需要为最快开始重写模型配置。

### 3. 安装依赖并启动 API

```powershell
uv sync --extra dev
uv run python -m uvicorn app.gateway.main:app --host 127.0.0.1 --port 8000
```

保留该终端运行服务。在第二个 PowerShell 窗口中执行：

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod http://127.0.0.1:8000/ready
Invoke-RestMethod http://127.0.0.1:8000/v1/license/status
```

预期：三个请求均返回 HTTP 200，最后一个响应的 `edition` 为 `community`。`/v1/license/status`
是规范端点；`/v1/edition/status` 仅作为兼容 `v0.0.1` 客户端的只读弃用别名保留。

服务运行时，可在浏览器打开 `http://127.0.0.1:8000/docs` 查看当前 Python API 的 OpenAPI
契约和请求模型。这是本地 Agent API 的接口说明，不代表 Web 管理端或 Java 服务已经启动。

### 4. 验证会话和一次流式对话

从 `.env` 读回 token，并选择默认的 CRM Profile：

```powershell
$token = ((Get-Content .env | Where-Object { $_ -match '^VANGO_COMMUNITY_BOOTSTRAP_TOKEN=' }) -replace '^VANGO_COMMUNITY_BOOTSTRAP_TOKEN=', '').Trim()
$headers = @{
  Authorization = "Bearer $token"
  'X-Vango-Project' = 'crm'
  'X-Vango-Agent-Profile' = 'crm'
}
Invoke-RestMethod 'http://127.0.0.1:8000/v1/conversations?profile_key=crm' -Headers $headers
```

预期：会话接口返回 HTTP 200 和 `data` 数组。随后发送一次真实模型对话：

```powershell
curl.exe -N -X POST 'http://127.0.0.1:8000/v1/chat' `
  -H "Authorization: Bearer $token" `
  -H 'X-Vango-Project: crm' `
  -H 'X-Vango-Agent-Profile: crm' `
  -H 'Content-Type: application/json' `
  --data '{"message":"请介绍 CRM 示例 Agent 可以做什么？","profile_key":"crm","thread_id":"quickstart-crm"}'
```

预期：响应以 Server-Sent Events 流式返回，并以 `event: final` 结束。可用同一 token 查看消息：

```powershell
Invoke-RestMethod 'http://127.0.0.1:8000/v1/conversations/quickstart-crm/messages' -Headers $headers
```

验证完成后，在运行 `uvicorn` 的终端按 `Ctrl+C` 停止本地服务。

## 完整源码构建

完整构建分别验证 Python、Web 和 JVM 源码能在本机编译。**它不等于 Web、Java、数据库和
Agent API 已作为一套全栈系统部署或互通。** 每个组件有自己的运行时配置和外部依赖。
这条路径不会调用真实模型；在未配置 `GLM_API_KEY` 时，也可以用于验证公开源码的构建与
社区 runtime smoke。若您已经完成“最快开始”，可直接复用现有的 `.env`。

### Python 社区交付测试

即使没有执行“最快开始”，也先在仓库根目录初始化 Python 环境：

```powershell
uv sync --extra dev
uv run --extra dev pytest tests/community -q
uv run --extra dev python tools/release/community_runtime_smoke.py
```

预期：pytest 全绿，smoke 输出 `community runtime smoke passed`。该 smoke 会以临时 token
启动独立进程，验证健康、状态端点和 bootstrap 鉴权，不消耗模型 API 调用。

### Web 管理端构建

准备 Node.js 24 和 Corepack：

```powershell
corepack enable
Set-Location web
corepack pnpm install --frozen-lockfile --ignore-scripts
corepack pnpm -r run --if-present stub
corepack pnpm run build:agent-web
Set-Location ..
```

预期：`build:agent-web` 成功生成前端构建产物。前端源码的用途、构建命令和归属说明见
[web/README.md](web/README.md)。

### Yudao/JVM 管理底座构建

准备 JDK 21 与 Maven：

```powershell
Set-Location yudao/ruoyi-vue-pro
mvn -DskipTests package
Set-Location ../..
```

预期：Maven 构建成功。该命令不创建数据库、不配置 Java 后端身份服务，也不自动把它接到
本地 Agent API。

### 构建完成判定

完成上面三段命令后，以以下结果作为“源码构建完成”的判定：

| 组件 | 成功信号 |
| --- | --- |
| Python | `pytest` 全绿，`community runtime smoke passed` |
| Web | `corepack pnpm run build:agent-web` 退出成功 |
| Yudao/JVM | Maven 输出 `BUILD SUCCESS` |

这证明社区发行物的三个源码组件可分别构建；它仍不等于 Web、Java、数据库和 Agent API 已组成
一套可投入使用的全栈部署。

## Docker 本地评估（可选）

Docker Compose 是 Python Agent API 的替代启动方式。它只绑定 `127.0.0.1:18000`，适用于
本地非生产评估；不要改为公网监听。此路径也需要 `.env`。如果没有走过“最快开始”，先在
仓库根目录执行以下命令，并将输出的 token 和自己的非生产 `GLM_API_KEY` 填入 `.env`：

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
$bootstrapToken = python -c "import secrets; print(secrets.token_urlsafe(48))"
$bootstrapToken
notepad .env
```

然后运行 Compose：

```powershell
docker compose --env-file .env -f deploy/community/compose.community.yml config
docker compose --env-file .env -f deploy/community/compose.community.yml up --build
```

另开终端验证：

```powershell
Invoke-RestMethod http://127.0.0.1:18000/health
Invoke-RestMethod http://127.0.0.1:18000/ready
Invoke-RestMethod http://127.0.0.1:18000/v1/license/status
```

停止服务：

```powershell
docker compose --env-file .env -f deploy/community/compose.community.yml down
```

更多 Docker 细节见 [deploy/community/README.md](deploy/community/README.md)。

## 本地集成边界

| 内容 | 本发行物提供 | 需要您自行准备 | 当前不提供 |
| --- | --- | --- | --- |
| Python Agent API | 本地启动、SQLite 状态、CRM/ERP/Mall 示例 Profile、bootstrap 鉴权 | GLM 或兼容模型的非生产凭据 | 生产部署、企业授权导入、客户交付 |
| Web 管理端 | 源码与构建命令 | 适配目标 API、前端运行配置 | 与 Java/数据库/Agent 一键全栈部署 |
| Yudao/JVM | 源码与 Maven 构建 | JDK、Maven、数据库及后端配置 | 预配置数据库和受支持的一键本地集成栈 |
| 数据与 RAG | 本地 SQLite 基础状态 | 您有权使用的测试数据、可选外部服务 | 客户数据迁移、生产数据托管或恢复流程 |

社区默认 Workspace 为 `community-local`，可选 Profile 只有 `crm`、`erp`、`mall`。请求时可在
body 使用 `profile_key`，或使用 `X-Vango-Agent-Profile`/`X-Vango-Project`；两者同时出现时
必须一致。不要传入 `X-Workspace-Id`、`X-Agent-Instance-Id` 等内部 scope header，社区运行时
会拒绝客户端伪造的 Workspace 范围。

需要自行做本地集成时，先启动 Python Agent API，再以 `http://127.0.0.1:8000/docs` 中的
OpenAPI 契约为准接入调用方。社区发行物没有预配置 Web 到 Agent API 的地址映射、Java 身份
服务、数据库 schema 或单点登录；这些连接只能由您在具备相应测试环境和授权的前提下自行配置。

## 常见问题

| 现象 | 最短处理方式 |
| --- | --- |
| 启动提示缺少或不安全的 `VANGO_COMMUNITY_BOOTSTRAP_TOKEN` | 用 `python -c "import secrets; print(secrets.token_urlsafe(48))"` 生成新 token，写入 `.env` 后重启服务。 |
| `/v1/conversations` 返回 401 | 确认 `Authorization: Bearer <token>` 使用的是 `.env` 中完整 token；修改 `.env` 后必须重启服务。 |
| `/v1/chat` 返回模型或凭据错误 | 检查 `.env` 的 `GLM_API_KEY`。若切换兼容提供商，再同步修改 `config.yaml` 中模型、embedding、base URL 和模型 ID。 |
| 暂时没有 GLM API Key | 先运行 `uv sync --extra dev` 和 `uv run --extra dev python tools/release/community_runtime_smoke.py`，可验证本地启动、状态接口和鉴权；真实 `/v1/chat` 仍需要模型密钥。 |
| 请求 Profile 失败 | 只使用 `crm`、`erp` 或 `mall`，并让 `profile_key` 与 `X-Vango-Agent-Profile` 一致。 |
| 状态查询被拒绝或找不到 | 使用 `/v1/license/status`；旧 `/v1/edition/status` 是兼容 alias，不应作为新集成的依赖。 |
| `uv` 命令未找到 | 安装 [uv](https://docs.astral.sh/uv/)，重新打开 PowerShell 后再次执行 `uv --version`。 |
| Web 或 Maven 构建失败 | 确认 Node.js 24/Corepack 或 JDK 21/Maven 已安装；这两条构建路径不要求先启动 Agent API。 |
| `8000` 或 Docker 的 `18000` 端口已被占用 | 原生启动将 `--port 8000` 改为未占用端口并同步修改 URL；Docker 在 `up` 前执行 `$env:VANGO_AGENT_HOST_PORT = '18001'`，随后使用 `http://127.0.0.1:18001`。 |
| 公开树 Gate 提示缺少 SBOM/provenance | 该目录不是已批准的正式发行物。请改用 GitHub Release/tag 对应的完整发布内容；不要把技术候选或未审阅分支当作已验证发行物。 |

## 目录与文档

```text
app/                    Python API 网关、业务能力与社区策略
vango_harness/          Agent Runtime
skills/                 Skills 与业务能力扩展
web/                    Vue/Vben 管理端源码
yudao/                  Yudao/Spring Boot 管理底座
deploy/community/       本地 Python Agent API Compose 配置
tests/community/        随公开发行物交付的 Python 行为测试
tools/release/          公开树、SBOM/provenance 与 runtime smoke 工具
sbom/                   Python、Node.js、JVM CycloneDX SBOM
```

| 主题 | 文档 |
| --- | --- |
| 示例配置 | [config.yaml](config.yaml) 与 [.env.example](.env.example) |
| 社区许可证 | [LICENSE](LICENSE) |
| 商业使用边界 | [COMMERCIAL-USE.md](COMMERCIAL-USE.md) |
| 贡献与 DCO | [CONTRIBUTING.md](CONTRIBUTING.md) |
| 安全漏洞报告 | [SECURITY.md](SECURITY.md) |
| 商标使用 | [TRADEMARKS.md](TRADEMARKS.md) |
| 第三方归属 | [NOTICE](NOTICE) 与 [THIRD-PARTY-NOTICES/](THIRD-PARTY-NOTICES/) |
| 软件物料清单 | [sbom/](sbom/) |

## 贡献与安全

欢迎提交缺陷复现、文档改进、测试用例和聚焦的 Pull Request。提交前请阅读
[CONTRIBUTING.md](CONTRIBUTING.md)：每个可合并提交都必须按 DCO v1.1 添加
`Signed-off-by`，且不得提交客户资料、生产数据、密钥、Token、企业 `.lic` 或内部交付材料。

安全漏洞不要提交公开 Issue、Discussion 或 Pull Request。请按照 [SECURITY.md](SECURITY.md)
发送经过脱敏的报告至 `license-authority@vangosoft.com`。该邮箱仅用于安全漏洞报告，不提供
一般技术支持或商业咨询。

如需生产部署、企业项目授权、私有化交付、FDE、定制开发或书面 OEM 权益，请阅读
[COMMERCIAL-USE.md](COMMERCIAL-USE.md)，并通过 [VangoAgent 官方网站](https://vangoagent.com)
联系西安凡果软件技术有限公司。

---

<p align="center">Copyright © 2026 西安凡果软件技术有限公司</p>
