// Chat 领域类型：从 index.vue 抽出，单一来源（P1 架构解耦）。
export interface ToolEvent {
  args?: Record<string, any>;
  artifacts?: FileArtifact[];
  backgroundJob?: boolean;
  backgroundJobControl?: boolean;
  columns?: string[];
  coverage?: [number, number];
  cancelUrl?: string;
  deduped?: boolean;
  denialReason?: string;
  desc?: string;
  durationMs?: number;
  errorType?: string;
  eventSeq?: number;
  intent?: string;
  jobId?: string;
  jobStatus?: string;
  name: string;
  params?: any[];
  rows?: any[];
  runId?: string;
  statusUrl?: string;
  sql?: string;
  status: 'done' | 'error' | 'running';
  step?: number;
  subagent?: boolean;
  subTrace?: any[];
  toolCallId?: string;
  toolCount?: number;
  total?: number;
}

export interface FileArtifact {
  artifact_id?: string;
  download_url?: string;
  downloadUrl?: string;
  job_id?: string;
  kind?: string;
  mime_type?: string;
  mimeType?: string;
  mtime?: string;
  name: string;
  path: string;
  size?: number;
  skill?: string;
}

export type AgentFileSource = 'artifact' | 'conversation_upload' | 'file_center';

export interface AgentFileRef {
  artifact?: FileArtifact;
  artifactPath?: string;
  assetId?: string;
  createdAt?: string;
  displayPath: string;
  downloadUrl?: string;
  downloadable: boolean;
  ext?: string;
  id: string;
  mimeType?: string;
  name: string;
  previewable: boolean;
  shareable: boolean;
  size?: number;
  source: AgentFileSource;
  sourceMessageId?: string;
  sourceRunId?: string;
  sourceSkill?: string;
  status?: string;
  uploadId?: string;
  updatedAt?: string;
}

export interface FilePreviewBase {
  display_path?: string;
  ext?: string;
  kind: 'inline' | 'table' | 'text' | 'unsupported';
  mime_type?: string;
  name?: string;
  previewable?: boolean;
  size?: number;
}

export interface FilePreviewTable extends FilePreviewBase {
  active_sheet?: string;
  columns: string[];
  kind: 'table';
  limit: number;
  offset: number;
  rows: any[][];
  sheets?: string[];
  total_rows?: number;
  truncated?: boolean;
}

export interface FilePreviewText extends FilePreviewBase {
  content: string;
  encoding?: string;
  kind: 'text';
  truncated?: boolean;
}

export interface FilePreviewInline extends FilePreviewBase {
  inline_url: string;
  kind: 'inline';
}

export interface FilePreviewUnsupported extends FilePreviewBase {
  downloadable?: boolean;
  kind: 'unsupported';
  reason?: string;
}

export type FilePreviewResponse =
  | FilePreviewInline
  | FilePreviewTable
  | FilePreviewText
  | FilePreviewUnsupported;

export interface Source {
  budget?: string;
  score?: number;
  title?: string;
  url?: string;
}

export interface WeighbillDraft {
  _confirming?: boolean;
  _error?: string;
  _recognizing?: boolean;
  draft_id?: number;
  issues?: string[];
  name?: string;
  recognized?: Record<string, any>;
  status?: string;
  weighbill_id?: number;
}

export interface PlanDraft {
  _error?: string;
  _ingesting?: boolean;
  _resolving?: boolean;
  approval_id?: string;
  approval_status?: string;
  count?: number;
  plan_date?: string;
  plan_type?: string;
  rows?: Array<Record<string, any>>;
}

export interface MsgFeedback {
  categories?: string[];
  note?: string;
  rating: 'down' | 'up';
}

export interface TokenUsage {
  cost_usd: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
}

export interface ChatMsg {
  activeSkill?: string; // 本轮实际激活/使用的 skill
  attachments?: { chars: number; name: string }[]; // 附件 chip（正文已并入 message）
  content: string;
  draft?: WeighbillDraft; // kind=weighbill 时的识别草稿
  error?: string;
  feedback?: MsgFeedback; // 赞踩反馈
  finishReason?: string;
  id: string;
  kind?: 'weighbill'; // 磅单识别卡（独立卡片消息）
  plan?: PlanDraft; // 计划单（由 yc_record_plan 工具结果生成，渲染在助手消息内）
  reasoning?: string; // 思考过程（reasoning 模型）
  role: 'assistant' | 'user';
  skillPackage?: string;
  skillVersion?: string;
  sources: Source[];
  stats?: { secs: string; steps: number; tools: number }; // 本轮工具数/步数/耗时（助手消息尾徽标）
  tools: ToolEvent[];
  usage?: TokenUsage; // 本轮 token 用量与费用（从 SSE final.usage 注入）
  ts?: string; // ISO 时间戳：新消息客户端打戳，历史用后端 created_at
}

export interface Conversation {
  id: string;
  pinned?: number;
  title: string;
  updated_at?: string;
}

export interface GuideItem {
  icon: string;
  prompt: string;
  title: string;
}

export interface ProjectMeta {
  capabilities: string[];
  guide: GuideItem[];
  headline: string;
  logo?: string;
  sub: string;
  summary?: string;
  version?: string;
  welcome: string;
}

export interface AgentProfile {
  available?: boolean;
  available_extension_packages?: string[];
  available_skill_names?: string[];
  available_tool_names?: string[];
  data_domains?: string[];
  default_embedding?: string;
  default_model?: string;
  default_skill?: string;
  description?: string;
  key: string;
  name: string;
  permission_codes?: string[];
  permissions_are_grants?: boolean;
  project_code: string;
  source?: string;
  tool_names?: string[];
}

export interface RunTraceEvent {
  agent_profile?: string;
  created_at?: string;
  event_id?: string;
  event_type: string;
  payload?: Record<string, any>;
  payload_json?: string;
  project?: string;
  request_id?: string;
  run_id: string;
  seq: number;
  thread_id?: string;
  trace_id?: string;
}
