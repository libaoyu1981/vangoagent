export interface AgentProfile {
  available?: boolean;
  available_extension_packages?: string[];
  available_knowledge_ids?: string[];
  available_skill_names?: string[];
  available_tool_names?: string[];
  data_domains?: string[];
  default_embedding?: string;
  default_model?: string;
  default_skill?: string;
  description?: string;
  key: string;
  knowledge_ids?: string[];
  name: string;
  permission_codes?: string[];
  permissions_are_grants?: boolean;
  project_code: string;
  source?: string;
  tool_names?: string[];
}

export interface ToolCatalogEntry {
  action?: string;
  allowed?: boolean;
  audit_level?: string;
  data_domains?: string[];
  description?: string;
  disabled_reason?: string;
  display_name?: string;
  enabled?: boolean;
  group?: string;
  health_status?: string;
  mcp_server?: string;
  mcp_tool?: string;
  mcp_transport?: string;
  project_code?: string;
  related_skills?: string[];
  required_permission?: string;
  required_permissions?: string[];
  requires_approval?: boolean;
  risk_level?: string;
  sandbox_profile?: null | string;
  side_effect?: string;
  sort?: number;
  source?: string;
  surface?: string;
  supports_audit?: boolean;
  supports_rls?: boolean;
  network_access?: string;
  network_allowlist?: string[];
  network_deny_reason?: string;
  tool_name: string;
}

export interface McpServerStatus {
  allowed_base_urls?: string[];
  auth_type?: string;
  beta_enabled?: boolean;
  beta_scope?: {
    profile_keys?: string[];
    projects?: string[];
    tenant_ids?: string[];
  };
  display_name?: string;
  enabled?: boolean;
  health?: {
    last_error?: string;
    status?: string;
    tool_count?: number;
  };
  kill_switch?: boolean;
  name: string;
  oauth_secret_included?: boolean;
  oauth_secret_ref?: null | string;
  project?: string;
  rate_limit_per_minute?: number;
  runtime?: Record<string, any>;
  transport?: string;
}

export interface ExtensionPackageEntry {
  agent_profiles?: string[];
  available?: boolean;
  disabled_reason?: string;
  display_name?: string;
  enabled?: boolean;
  id: string;
  mcp_servers?: string[];
  permission_codes?: string[];
  project?: string;
  risk_level?: string;
  sandbox_profile?: null | string;
  signature?: { status?: string };
  network_access?: string;
  network_allowlist?: string[];
  skills?: string[];
  status?: string;
  tools?: string[];
  version?: string;
}

export interface SkillCatalogEntry {
  allowed_tools?: string[];
  available?: boolean;
  context_policy?: {
    inject_body?: boolean;
    max_body_chars?: null | number;
    tool_optional?: boolean;
    trust_level?: string;
  };
  data_domains?: string[];
  disabled_reason?: string;
  display_name?: string;
  enabled?: boolean;
  name: string;
  package?: string;
  path?: string;
  permission_codes?: string[];
  project?: string;
  requires_approval?: boolean;
  risk_level?: string;
  sandbox_profile?: null | string;
  network_access?: string;
  network_allowlist?: string[];
  schema_version?: number;
  scope?: string;
  security?: { signature_status?: string };
  source?: string;
  version?: string;
}

export interface GatewayHealth {
  model?: string;
  model_registry?: unknown;
  ok?: boolean;
}

export interface GatewayReady {
  dependencies?: Record<string, unknown>;
  ok?: boolean;
}

export interface MemoryItem {
  content?: string;
  content_included?: boolean;
  created_at?: string;
  deleted_at?: string;
  expired?: boolean;
  expires_at?: string;
  id: number;
  name?: string;
  profile_key?: string;
  project?: string;
  provenance?: Record<string, any>;
  recall_avg_score?: number;
  recall_count?: number;
  recall_last_score?: number;
  last_recalled_at?: string;
  retrieval_method?: string;
  rrf_score?: number;
  score?: number;
  sensitivity?: string;
  source_run_id?: string;
  status?: string;
  tenant_id?: string;
  threat_scan?: Record<string, any>;
  type?: string;
  updated_at?: string;
  user_id?: string;
}

export interface AutomationJob {
  enabled?: boolean;
  job_id: string;
  name?: string;
  next_run_at?: string;
  profile_key?: string;
  project?: string;
  running?: boolean;
  spec?: Record<string, any>;
  status?: string;
  tenant_id?: string;
  updated_at?: string;
  version?: number;
}

export interface AutomationWebhook {
  enabled?: boolean;
  mapping_id: string;
  name?: string;
  profile_key?: string;
  project?: string;
  spec?: Record<string, any>;
  status?: string;
  tenant_id?: string;
  updated_at?: string;
  version?: number;
}

export interface AutomationRun {
  error?: string;
  finished_at?: string;
  job_id?: string;
  receipt?: Record<string, any>;
  run_id: string;
  started_at?: string;
  status?: string;
  trigger_type?: string;
}

export interface AutomationStatus {
  global_kill_switch?: boolean;
  hard_rules?: Record<string, any>;
  jobs?: AutomationJob[];
  recent_runs?: AutomationRun[];
  schema_version?: string;
  scheduler_enabled?: boolean;
  webhook_enabled?: boolean;
  webhooks?: AutomationWebhook[];
}

export interface ImChannel {
  channel_id: string;
  connection_mode?: string;
  connection_state?: string;
  enabled?: boolean;
  last_heartbeat_at?: string;
  leader_instance_id?: string;
  name?: string;
  platform?: string;
  profile_key?: string;
  project?: string;
  reconnect_count?: number;
  spec?: Record<string, any>;
  status?: string;
  tenant_id?: string;
  updated_at?: string;
  version?: number;
}

export interface ImBinding {
  binding_id: string;
  channel_id?: string;
  platform?: string;
  platform_user_id_hash?: string;
  provider_display_redacted?: string;
  source?: string;
  status?: string;
  version?: number;
  yudao_dept_id?: string;
  yudao_display_name?: string;
  yudao_user_id?: string;
}

export interface ImEvent {
  ack_status?: string;
  channel_id?: string;
  chat_type?: string;
  dispatch_status?: string;
  event_id: string;
  ingress_status?: string;
  message_type?: string;
  platform?: string;
  reject_reason?: string;
  run_id?: string;
}

export interface ImDispatch {
  attempt_count?: number;
  channel_id?: string;
  dispatch_id: string;
  event_id?: string;
  last_error?: string;
  max_attempts?: number;
  next_attempt_at?: string;
  status?: string;
}

export interface ImReceipt {
  channel_id?: string;
  error?: string;
  platform_message_id?: string;
  receipt_id: string;
  run_id?: string;
  status?: string;
}

export interface ImStatus {
  bindings?: ImBinding[];
  channels?: ImChannel[];
  content_included?: boolean;
  delivery_receipts?: ImReceipt[];
  dispatch_queue?: ImDispatch[];
  events?: ImEvent[];
  global_kill_switch?: boolean;
  hard_rules?: Record<string, any>;
  im_enabled?: boolean;
  schema_version?: string;
}

export interface RunTraceEvent {
  agent_profile?: string;
  classification?: string;
  content_included?: boolean;
  created_at?: string;
  event_id?: string;
  event_type: string;
  payload?: Record<string, any>;
  payload_digest?: string;
  payload_json?: string;
  project?: string;
  request_id?: string;
  run_id: string;
  seq: number;
  thread_id?: string;
  trace_id?: string;
  user_id?: string;
}

export interface AdminRunSummary {
  agent_profile?: string;
  event_count?: number;
  last_event_hash?: string;
  last_event_type?: string;
  project?: string;
  request_id?: string;
  run_id: string;
  started_at?: string;
  status?: string;
  tenant_id?: string;
  thread_id?: string;
  trace_id?: string;
  updated_at?: string;
  user_id?: string;
}

export interface AdminRunsResponse {
  data?: AdminRunSummary[];
  summary?: Record<string, any>;
}

export interface AdminDoctorStatus {
  findings?: Array<Record<string, any>>;
  ok?: boolean;
  profile_key?: null | string;
  project?: string;
  schema_version?: string;
  sections?: Record<string, any>;
  summary?: Record<string, any>;
  tenant_id?: string;
}

export interface UsageLedgerStatus {
  payload_included?: boolean;
  rows?: Array<Record<string, any>>;
  schema_version?: string;
  scope?: Record<string, any>;
  secret_included?: boolean;
  summary?: Record<string, any>;
}

export interface BackupStatus {
  generated_at?: string;
  integrity?: {
    checks?: Array<Record<string, any>>;
    ok?: boolean;
    schema_version?: string;
  };
  last_report?: null | Record<string, any>;
  pg?: Record<string, any>;
  schema_version?: string;
  secret_included?: boolean;
}

export interface RetentionCheckpointStatus {
  audit_delete_performed?: boolean;
  latest_checkpoint?: null | Record<string, any>;
  mode?: string;
  run_events_delete_performed?: boolean;
  schema_version?: string;
}

export interface ObservabilitySummary {
  approval_metrics?: Record<string, number>;
  budget_metrics?: Record<string, any>;
  family_counts?: Record<string, number>;
  generated_at?: string;
  memory_metrics?: Record<string, number>;
  provider_metrics?: Record<string, any>;
  rag_metrics?: Record<string, number>;
  recent_runs?: Array<Record<string, any>>;
  schema_version?: string;
  tool_metrics?: Record<string, number>;
  type_counts?: Record<string, number>;
  window?: Record<string, any>;
}

export interface RunEvidenceExport {
  audit_anchor?: Record<string, any>;
  content_access_policy?: Record<string, any>;
  event_hashes?: string[];
  events?: RunTraceEvent[];
  evidence_hash?: string;
  generated_at?: string;
  observer_contract?: Record<string, any>;
  rag_evidence_package?: Record<string, any>;
  run?: Record<string, any>;
  run_access?: Record<string, any>;
  schema_version?: string;
  summary?: ObservabilitySummary;
  window?: Record<string, any>;
}

export interface ApprovalRecord {
  approval_id: string;
  args_digest?: string;
  created_at?: string;
  classification?: string;
  checker_user_id?: string;
  content_ref_recorded?: boolean;
  current_version?: string;
  decided_at?: string;
  decided_by?: string;
  decision_reason?: string;
  draft_digest?: string;
  error?: string;
  expected_version?: string;
  idempotency_key?: string;
  legacy_quarantined?: boolean;
  maker_user_id?: string;
  operation?: string;
  /** content-free 决策回执摘要;原文 result/error 不再进入响应 */
  outcome?: {
    effect_status?: string;
    error_recorded?: boolean;
    new_version?: string;
    receipt_recorded?: boolean;
    result_recorded?: boolean;
  };
  preview?: Record<string, any>;
  project?: string;
  request_id?: string;
  resource_id?: string;
  resource_type?: string;
  result?: Record<string, any>;
  run_id?: string;
  scope?: Record<string, any>;
  side_effect_class?: string;
  status: string;
  thread_id?: string;
  tool_call_id?: string;
  tool_name: string;
  trace_id?: string;
  updated_at?: string;
  user_id?: string;
}

export interface SkillProposalRecord {
  archive_retained?: boolean;
  approved_by?: string;
  content_included?: boolean;
  created_at?: number | string;
  filename?: string;
  installed_skill?: string;
  manifest?: Record<string, any>;
  overwrite?: boolean;
  project?: string;
  proposal_id: string;
  quarantined_by?: string;
  reason?: string;
  rejected_by?: string;
  requested_by?: string;
  rolled_back_by?: string;
  scan?: Record<string, any>;
  secret_included?: boolean;
  sha256?: string;
  skill_name?: string;
  status: string;
  updated_at?: number | string;
  version?: string;
}

export interface SkillProposalDiff {
  content_included?: boolean;
  current_present?: boolean;
  diff_truncated?: boolean;
  file_changes?: Array<Record<string, any>>;
  file_hashes?: Array<Record<string, any>>;
  fields?: Array<Record<string, any>>;
  proposal_id?: string;
  proposed_sha256?: string;
  scan?: Record<string, any>;
  skill_md_unified_diff?: string;
  skill_name?: string;
}

export interface BudgetStatus {
  effective_limits?: Record<string, any>;
  events?: Record<string, string>;
  hard_gate?: boolean;
  kill_switch?: boolean;
  policy?: Record<string, any>;
  scope?: {
    profile_key?: null | string;
    project?: string;
    tenant_id?: string;
  };
}

export interface SecretStatus {
  key_path: string;
  legacy_placeholder?: boolean;
  present?: boolean;
  preview?: string;
  ref: string;
  scheme?: string;
  source?: string;
}

export interface SecretStatusResponse {
  data?: SecretStatus[];
  summary?: Record<string, number>;
}

export interface RagProviderStatus {
  allowed_endpoint_count?: number;
  api_key_present?: boolean;
  chat_completion_allowed?: boolean;
  enabled?: boolean;
  endpoint?: string;
  endpoint_allowlisted?: boolean;
  health_path?: string;
  last_error?: string;
  last_health?: null | Record<string, any>;
  name: string;
  network_deny_reason?: string;
  network_policy?: Record<string, any>;
  production_answering?: boolean;
  retrieval_path?: string;
  state?: string;
}

export interface RagKnowledgeStatus {
  acl_required?: boolean;
  dataset_count?: number;
  deep_link?: string;
  description?: string;
  display_name?: string;
  document_count?: number;
  embedding_dim?: null | number;
  embedding_model?: string;
  enabled?: boolean;
  knowledge_id: string;
  metadata_schema?: Record<string, any>;
  profiles?: string[];
  project?: string;
  provider?: string;
  status?: string;
}

export interface KnowledgeRegistryEntry {
  authorization?: {
    allowed?: boolean;
    data_scope?: string;
    final_authority?: string;
    provider_dataset_authority?: boolean;
    reasons?: string[];
    tenant_id?: string;
  };
  data_scopes?: string[];
  deep_link?: string;
  description?: string;
  disabled_reason?: string;
  display_name?: string;
  embedding_dim?: null | number;
  embedding_model?: string;
  enabled?: boolean;
  eval?: Record<string, any>;
  eval_status?: string;
  knowledge_id: string;
  lifecycle_status?: string;
  metadata_quality?: Record<string, any>;
  owner?: string;
  profile_keys?: string[];
  project?: string;
  provider?: string;
  provider_dataset_count?: number;
  provider_document_count?: number;
  provider_lifecycle?: Record<string, any>;
  requirements?: Record<string, boolean>;
  rollout?: Record<string, any>;
  rollout_status?: string;
  runtime_enabled?: boolean;
  sensitivity?: string;
  tenant_ids?: string[];
  version?: number;
}

export interface KnowledgeRegistryResponse {
  data?: KnowledgeRegistryEntry[];
  state?: Record<string, any>;
  summary?: Record<string, any>;
}

export interface ConfigMigrationStatus {
  domains?: Record<string, Record<string, any>>;
  hard_rules?: Record<string, any>;
  schema_version?: string;
  scope?: Record<string, any>;
  summary?: Record<string, any>;
}

export interface RagAdminStatus {
  config_migration?: ConfigMigrationStatus;
  eval?: Record<string, any>;
  eval_gate?: {
    data?: Array<Record<string, any>>;
    hard_gates?: Record<string, boolean>;
    required_case_types?: string[];
    summary?: Record<string, any>;
  };
  hard_gates?: Record<string, boolean>;
  knowledge?: RagKnowledgeStatus[];
  providers?: RagProviderStatus[];
  readiness?: {
    decision?: string;
    decision_reason?: string;
    failed_gates?: string[];
    gates?: Record<string, boolean>;
    knowledge?: Record<string, any>;
    live?: Record<string, any>;
    provider?: Record<string, any>;
    thresholds?: Record<string, any>;
  };
  rollout?: {
    active_scope?: {
      knowledge_ids?: string[];
      profile_keys?: string[];
      projects?: string[];
      tenant_ids?: string[];
    };
    approved_count?: number;
    enabled?: boolean;
    events?: Record<string, string>;
    global_kill_switch?: boolean;
    last_action?: string;
    last_reason?: string;
    last_request?: null | Record<string, any>;
    pending_count?: number;
    requirements?: Record<string, boolean>;
    state_file?: string;
    updated_at?: string;
  };
  knowledge_registry?: {
    state?: Record<string, any>;
    summary?: Record<string, any>;
  };
  online_metrics?: {
    eval_case_proposals?: Array<Record<string, any>>;
    hard_gates?: Record<string, boolean>;
    metrics?: Record<string, any>;
    rates?: Record<string, any>;
    window?: Record<string, any>;
  };
  online_metrics_coverage?: string;
  ops?: {
    datasets?: Array<Record<string, any>>;
    documents?: Array<Record<string, any>>;
    hard_gates?: Record<string, boolean>;
    index_jobs?: Array<Record<string, any>>;
    polling?: Record<string, any>;
    summary?: Record<string, any>;
  };
  runtime?: Record<string, any>;
  summary?: Record<string, any>;
}

export interface GovernanceStatus {
  approvals?: Record<string, number>;
  budget?: {
    effective_limits?: Record<string, any>;
    events?: Record<string, string>;
    hard_gate?: boolean;
    kill_switch?: boolean;
  };
  hard_requirements?: Record<string, boolean>;
  http_oauth_mcp_beta?: {
    beta_enabled?: boolean;
    hard_gates?: Record<string, boolean>;
    production_enabled?: boolean;
    servers?: McpServerStatus[];
    summary?: Record<string, number>;
  };
  mcp?: {
    adapter_registry?: { registered?: string[] };
    servers?: Record<string, number>;
    tools?: Record<string, number>;
  };
  p0c_ragflow_readiness?: Record<string, any>;
  observability?: {
    observer_contract?: Record<string, any>;
    summary?: ObservabilitySummary;
    trace_contract?: Record<string, any>;
  };
  ops?: {
    backup?: Record<string, any>;
    cost_contract?: Record<string, any>;
    retention?: Record<string, any>;
    usage?: Record<string, any>;
  };
  sandbox?: Record<string, any>;
  skill_supply_chain?: Record<string, any>;
  memory_governance?: Record<string, any>;
  p1_close?: Record<string, any>;
  profiles?: Record<string, number>;
  project?: string;
  rag?: {
    eval_gate?: Record<string, any>;
    hard_gates?: Record<string, boolean>;
    knowledge_registry?: Record<string, any>;
    online_metrics?: Record<string, any>;
    ops?: Record<string, any>;
    readiness?: Record<string, any>;
    rollout?: Record<string, any>;
    runtime?: Record<string, any>;
    summary?: Record<string, any>;
  };
  secrets?: Record<string, number>;
  skills?: Record<string, number>;
  tenant_id?: string;
}

export interface ApiListResponse<T> {
  authz_source?: string;
  data?: T[];
  profile_key?: null | string;
  project?: string;
}
