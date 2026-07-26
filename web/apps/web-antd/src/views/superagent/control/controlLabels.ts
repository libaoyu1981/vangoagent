export type ControlView =
  | 'approvals'
  | 'automation'
  | 'budget'
  | 'config'
  | 'doctor'
  | 'im'
  | 'mcp'
  | 'memory'
  | 'models'
  | 'ops'
  | 'overview'
  | 'profiles'
  | 'rag'
  | 'runs'
  | 'secrets'
  | 'skills'
  | 'tools';

export type ControlViewNav = {
  icon: string;
  key: ControlView;
  label: string;
  tip: string;
};

type ControlViewMeta = {
  desc: string;
  title: string;
};

export const CONTROL_ACTION_TEXT: Record<string, string> = {
  apply: '应用',
  approval: '审批',
  approve: '批准',
  automation: '自动化',
  backup: '备份',
  binding: '绑定',
  channel: '通道',
  cleanup: '清理',
  config: '配置',
  delete: '删除',
  diff: '查看差异',
  disable: '停用',
  due: '到期任务',
  enable: '启用',
  evidence: '证据',
  export: '导出',
  fire: '触发',
  im: '企业 IM',
  job: '任务',
  kill: '熔断',
  'kill-switch': '熔断开关',
  knowledge: '知识库',
  mcp: 'MCP',
  memory: '记忆',
  propose: '发起提案',
  proposal: '提案',
  quarantine: '隔离',
  rag: 'RAG',
  refresh: '刷新',
  registry: '注册表',
  reject: '拒绝',
  retention: '留存',
  rollback: '回滚',
  rollout: '灰度',
  run: '运行',
  runtime: '运行时',
  skill: '技能',
  webhook: 'Webhook',
};

export const CONTROL_SOURCE_TEXT: Record<string, string> = {
  builtin: '内置',
  config: '配置',
  legacy: '旧版',
  mcp: 'MCP',
  runtime: '运行时',
};

export const CONTROL_SIDE_EFFECT_TEXT: Record<string, string> = {
  none: '无副作用',
  read: '只读',
  write: '写入',
};

export const CONTROL_SURFACE_TEXT: Record<string, string> = {
  endpoint: '接口',
  tool: '模型工具',
};

export const CONTROL_KEY_TEXT: Record<string, string> = {
  active: '生效版本',
  active_count: '生效数',
  active_version: '生效版本',
  allowlisted: '已加入白名单',
  api_key: 'API Key',
  approved: '已批准',
  approved_count: '已批准数',
  archive_retained: '归档保留',
  attempts: '尝试次数',
  auth: '授权',
  auto_commit: '自动提交',
  backup: '备份',
  binding: '绑定',
  bindings: '绑定',
  blocker: '阻断项',
  blockers: '阻断项',
  budget: '预算',
  channel: '通道',
  channels: '通道',
  chat_completion: '聊天补全',
  closed: '关闭',
  community_auto_install: '社区自动安装',
  concurrency: '并发',
  config: '配置',
  configured: '已配置',
  content: '内容',
  content_included: '包含内容',
  cost: '成本',
  cost_usd: '成本（USD）',
  dataset: '数据集',
  datasets: '数据集',
  decision: '决策',
  diff: '差异',
  disabled: '已停用',
  display: '展示名',
  documents: '文档',
  enabled: '已启用',
  error: '错误',
  events: '事件',
  fallback: '兜底',
  failed: '失败',
  failed_gates: '失败门禁',
  final_auth: '最终授权',
  finished: '结束',
  findings: '发现项',
  gray_only: '仅灰度',
  hard_gate: '硬门禁',
  heartbeat: '心跳',
  health: '健康',
  hash: '哈希',
  im_enabled: 'IM 已启用',
  kill_switch: '熔断开关',
  knowledge: '知识库',
  last: '最近一次',
  last_error: '最近错误',
  latest: '最新版本',
  leader: '连接主实例',
  limited_prod: '受限生产',
  missing: '缺失',
  missing_adapter: '缺少适配器',
  missing_secrets: '缺少密钥',
  next: '下次执行',
  pending: '待处理',
  pending_approvals: '待审批',
  pending_skills: '待审技能',
  preview: '预览',
  production: '生产',
  profile: 'Agent 配置',
  project: '项目',
  proposed: '提案',
  proposed_count: '待批数',
  provider: '服务商',
  queue: '队列',
  quarantined: '已隔离',
  rate: '速率',
  reason: '原因',
  receipt: '回执',
  receipts: '回执',
  reconnects: '重连次数',
  registry: '注册表',
  request: '请求',
  requested_by: '申请人',
  requires_approval: '需要审批',
  resolved: '已解析',
  retention: '留存',
  retrieval: '检索',
  risk: '风险',
  rows: '行数',
  run: '运行',
  running: '运行中',
  sandbox: '沙箱',
  scheduler: '调度器',
  scheme: '协议',
  scope: '范围',
  secret: '密钥',
  secrets: '密钥',
  signature: '签名',
  source: '来源',
  started: '开始',
  status: '状态',
  succeeded: '成功',
  tenant: '租户',
  timeout: '超时',
  token_ref: '令牌引用',
  tokens: '令牌',
  trace: '追踪',
  updated: '更新时间',
  user: '用户',
  versions: '版本数',
  warnings: '警告',
  webhook: 'Webhook',
  webhooks: 'Webhook',
  window: '时间窗',
};

export const CONTROL_VIEWS: ControlViewNav[] = [
  { key: 'overview', label: '总览', icon: 'lucide:gauge', tip: '查看网关、依赖、Agent 配置、工具、MCP 和技能的核心状态。' },
  { key: 'profiles', label: 'Agent 配置', icon: 'lucide:user-cog', tip: '查看不同业务 Agent 的模型、技能、工具和数据域边界。' },
  { key: 'tools', label: '工具目录', icon: 'lucide:wrench', tip: '查看当前项目、Agent 配置和 RBAC 过滤后的可用工具。' },
  { key: 'mcp', label: 'MCP 服务', icon: 'lucide:plug', tip: '查看已注册 MCP 服务的连接、健康状态和工具数量。' },
  { key: 'skills', label: '技能', icon: 'lucide:blocks', tip: '查看扩展包与技能的启停、签名、风险和工具边界。' },
  { key: 'memory', label: '记忆', icon: 'lucide:brain', tip: '查看当前用户、项目和 Agent 配置下可见的记忆条目。' },
  { key: 'runs', label: '运行轨迹', icon: 'lucide:activity', tip: '按会话查看运行事件和工具执行时间线。' },
  { key: 'ops', label: '运维', icon: 'lucide:server-cog', tip: '查看可观测性、成本台账、留存检查点和备份证据。' },
  { key: 'budget', label: '预算', icon: 'lucide:wallet-cards', tip: '查看租户、项目和 Agent 配置下的预算硬限制与熔断状态。' },
  { key: 'secrets', label: '密钥引用', icon: 'lucide:key-round', tip: '仅展示 SecretRef 解析状态和脱敏预览。' },
  { key: 'automation', label: '自动化', icon: 'lucide:calendar-clock', tip: '查看受治理任务、Webhook、回执和熔断状态。' },
  { key: 'config', label: '配置迁移', icon: 'lucide:git-compare-arrows', tip: '查看版本化配置差异、审批、应用和回滚状态。' },
  { key: 'doctor', label: '自诊断', icon: 'lucide:stethoscope', tip: '聚合就绪度、密钥、PG、RAGFlow、MCP 和配置诊断。' },
  { key: 'im', label: '企业 IM', icon: 'lucide:message-square', tip: '查看受治理 IM 通道、身份绑定、连接状态、事件和回执。' },
  { key: 'approvals', label: '审批', icon: 'lucide:shield-check', tip: '说明写路径审批的当前入口和后续队列边界。' },
  { key: 'rag', label: 'Secure RAG', icon: 'lucide:database-zap', tip: '说明知识库资产进入生产 Agent 的安全边界。' },
  { key: 'models', label: 'AI 资产', icon: 'lucide:network', tip: '说明 Yudao AI 资产与 VangoAgent 运行时的接线关系。' },
];

export const CONTROL_VIEW_META: Record<ControlView, ControlViewMeta> = {
  approvals: {
    title: '审批边界',
    desc: '查看写路径审批队列、处理入口和审计状态。',
  },
  automation: {
    title: '自动化治理',
    desc: '展示受治理定时任务、Webhook 映射、回执、预算、超时、并发和熔断状态。',
  },
  budget: {
    title: '预算治理',
    desc: '展示当前租户、项目和 Agent 配置下的预算硬限制、熔断开关和阻断事件。',
  },
  config: {
    title: '配置迁移',
    desc: '展示运行时治理域的版本化配置提案、差异、审批、应用和回滚。',
  },
  doctor: {
    title: '自诊断',
    desc: '聚合就绪度、SecretRef、PG、RAGFlow、MCP 和配置差异，给出修复建议。',
  },
  im: {
    title: '企业 IM 通道',
    desc: '展示受治理 IM 入口通道、身份绑定、长连接健康、异步派发队列和投递回执。',
  },
  mcp: {
    title: 'MCP 服务',
    desc: '展示已注册 MCP 服务和健康状态；当前控制台只读，不支持在线新增服务或 OAuth 授权流。',
  },
  memory: {
    title: '记忆视图',
    desc: '展示当前用户在项目和 Agent 配置范围内可见的长期记忆。',
  },
  models: {
    title: 'AI 资产边界',
    desc: 'Yudao AI 负责通用资产管理，VangoAgent 负责受控生产执行；资产进入运行时必须经过治理层。',
  },
  ops: {
    title: '运维证据',
    desc: '展示 Prometheus、追踪契约、用量/成本台账、留存检查点和备份证据。',
  },
  overview: {
    title: '运行总览',
    desc: '用于快速判断 VangoAgent 网关、依赖、权限过滤和核心资产是否处于可用状态。',
  },
  profiles: {
    title: 'Agent 配置',
    desc: 'Agent 配置决定默认模型、技能、数据域和工具边界；真实调用仍由 RBAC、RLS 和审批拦截。',
  },
  rag: {
    title: 'Secure RAG 边界',
    desc: '说明 RAGFlow 知识资产、项目检索和上传内容进入生产 Agent 前必须经过的安全控制。',
  },
  runs: {
    title: 'RunTrace 会话回放',
    desc: '按会话读取运行事件，用于排查模型、工具、审批和最终输出。',
  },
  secrets: {
    title: 'SecretRef 状态',
    desc: '展示 SecretRef 解析状态、引用路径和脱敏预览；控制台不展示密钥明文。',
  },
  skills: {
    title: '技能与扩展包',
    desc: '查看扩展包与技能的启停、签名、风险和工具边界；技能只能收窄上下文和工具，不直接授权。',
  },
  tools: {
    title: '工具目录',
    desc: '展示当前项目和 Agent 配置下用户实际可见的工具目录，包含权限码、风险、审批、RLS 和审计标记。',
  },
};

export function formatControlActionLabel(action: string) {
  return action
    .replaceAll('_', ' ')
    .split(/\s+/)
    .filter(Boolean)
    .map((token) => CONTROL_ACTION_TEXT[token.toLowerCase()] || token)
    .join(' ');
}
