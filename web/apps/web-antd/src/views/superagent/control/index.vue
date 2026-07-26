<script setup lang="ts">
import type { ControlView, ControlViewNav } from './controlLabels';
import type {
  AdminRunSummary,
  AgentProfile,
  ApprovalRecord,
  AutomationJob,
  AutomationRun,
  AutomationWebhook,
  ExtensionPackageEntry,
  ImBinding,
  ImChannel,
  ImDispatch,
  ImEvent,
  ImReceipt,
  KnowledgeRegistryEntry,
  McpServerStatus,
  MemoryItem,
  RagKnowledgeStatus,
  RagProviderStatus,
  RunEvidenceExport,
  RunTraceEvent,
  SecretStatus,
  SkillCatalogEntry,
  SkillProposalRecord,
  ToolCatalogEntry,
} from './types';

import type { VxeTableGridOptions } from '#/adapter/vxe-table';

import { computed, nextTick, onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import { Page, useVbenDrawer, useVbenModal } from '@vben/common-ui';
import { IconifyIcon } from '@vben/icons';
import { useUserStore } from '@vben/stores';

import {
  Alert as AAlert,
  Form as AForm,
  FormItem as AFormItem,
  Tag as ATag,
  Descriptions,
  DescriptionsItem,
  Input,
  message,
  Textarea,
} from 'ant-design-vue';

import { ACTION_ICON, TableAction, useVbenVxeGrid } from '#/adapter/vxe-table';
import {
  cleanupSkillQuarantine,
  createAdminRetentionCheckpoint,
  decideAutomationJob,
  decideAutomationWebhook,
  decideConfigMigration,
  decideImBinding,
  decideImChannel,
  decideMemoryReview,
  decideRagRollout,
  decideSkillProposal,
  exportSkill,
  getAdminSkillProposalDiff,
  installSkill,
  proposeConfigMigration,
  refreshMcpRuntime,
  reloadSkills,
  requestRagRollout,
  resolveApproval,
  rollbackConfigMigration,
  rollbackKnowledgeRegistry,
  runAdminBackup,
  setAutomationKillSwitch,
  setMcpRuntimeKillSwitch,
  uninstallSkill,
  updateKnowledgeRegistry,
} from '#/api/superagent/control';
import { agentChatPath, agentControlPath } from '#/config/agent-web';

import { overviewTruthGate } from './composables/useOverviewTruthGate';
import {
  CONTROL_KEY_TEXT,
  CONTROL_SIDE_EFFECT_TEXT,
  CONTROL_SOURCE_TEXT,
  CONTROL_SURFACE_TEXT,
  CONTROL_VIEW_META,
  CONTROL_VIEWS,
  formatControlActionLabel,
} from './controlLabels';
import {
  controlListAuditsForView,
  controlListWindowText,
} from './controlListAudit';
import {
  CONTROL_SECTIONS,
  controlSectionForView,
  controlViewFromRoute,
  controlViewNavItem,
  controlViewPath,
} from './controlRoutes';
import {
  controlRiskText,
  controlStatusTagColor,
  controlStatusText,
} from './controlStatus';
import { useSuperAgentControlData } from './useSuperAgentControlData';

const router = useRouter();
const route = useRoute();
const userStore = useUserStore();

const {
  activeProfile,
  activeProfileLabel,
  adminMcpTools,
  approvalSummary,
  approvals,
  automationStatus,
  automationSummary,
  authzSource,
  availableProfiles,
  backupStatus,
  budgetLimitEntries,
  budgetStatus,
  configMigrationDiff,
  conversationId,
  deleteMemory,
  doctorStatus,
  enterpriseImStatus,
  enterpriseImSummary,
  errors,
  evidenceExport,
  exportMemory,
  extensionPackages,
  filteredMcpServers,
  governanceHardEntries,
  governanceStatus,
  health,
  knowledgeRegistry,
  knowledgeRegistrySummary,
  loading,
  memories,
  memoryExport,
  memoryReview,
  memoryReviewSummary,
  memorySearchQuery,
  mcpGateSummary,
  mcpStatusSummary,
  overviewAppliedScope,
  overviewTruthState,
  packageStatusSummary,
  profileKey,
  project,
  ready,
  ragStatus,
  retentionCheckpoint,
  refreshingScopes,
  refreshConfigMigrationDiff,
  refreshAutomation,
  refreshApprovals,
  refreshDoctor,
  refreshEnterpriseIm,
  refreshOps,
  refreshEvidence,
  refreshMemory,
  refreshMemoryReview,
  refreshOverview,
  refreshRunEvidence,
  refreshRunExplorer,
  refreshRunTraceByRun,
  refreshSkillProposals,
  refreshTrace,
  runAutomationFireDue,
  secretStatus,
  secretSummaryEntries,
  setProfileKey,
  setProject,
  skillCatalog,
  skillProposals,
  skillProposalSummary,
  skillStatusSummary,
  runSummaries,
  runSummary,
  selectedRunId,
  traceEvents,
  toolApprovalCount,
  toolCatalog,
  toolRiskSummary,
  usageLedger,
  visibleTraceEvents,
} = useSuperAgentControlData();

// ---- 运行时技能生命周期（管理员）：上传安装 / 导出 / 卸载 / 热重载 ----
const skillFileInput = ref<HTMLInputElement | null>(null);
const skillBusy = ref(false);
const adminBusy = ref('');
const approvalStatusFilter = ref('');
const automationJobStatusFilter = ref('');
const automationRunStatusFilter = ref('');
const automationSearch = ref('');
const automationWebhookStatusFilter = ref('');
const imBindingStatusFilter = ref('');
const imChannelStatusFilter = ref('');
const imEventStatusFilter = ref('');
const imQueueStatusFilter = ref('');
const imReceiptStatusFilter = ref('');
const imSearch = ref('');
const selectedApproval = ref<ApprovalRecord | null>(null);
const approvalDecision = ref<'approve' | 'reject'>('approve');
const approvalExpectedVersion = ref('');
const approvalIdempotencyKey = ref('');
const approvalReason = ref('');
const approvalTicket = ref('');
const approvalModalError = ref('');
const assetSearch = ref('');
const configSearch = ref('');
const doctorSeverityFilter = ref('');
const knowledgeSearch = ref('');
const memoryStatusFilter = ref('');
const memoryReviewStatusFilter = ref('');
const mcpSearch = ref('');
const mcpStatusFilter = ref('');
const mcpToolRiskFilter = ref('');
const mcpTransportFilter = ref('');
const opsSearch = ref('');
const packageStatusFilter = ref('');
const profileSearch = ref('');
const proposalStatusFilter = ref('');
const ragKnowledgeStatusFilter = ref('');
const ragProviderStateFilter = ref('');
const ragRegistryStatusFilter = ref('');
const runFilterRunId = ref('');
const runStatusFilter = ref('');
const runFilterUser = ref('');
const runFilterEventType = ref('');
const traceEventTypeFilter = ref('');
const secretPresentFilter = ref('');
const skillSearch = ref('');
const skillStatusFilter = ref('');
const skillProposalDiff = ref<null | Record<string, any>>(null);
const toolApprovalFilter = ref('');
const toolMcpServerFilter = ref('');
const toolRiskFilter = ref('');
const toolSourceFilter = ref('');

const formatActionLabel = formatControlActionLabel;

type GovernanceActionField = {
  label: string;
  mono?: boolean;
  status?: string;
  value: unknown;
};

type GovernanceActionRequest = {
  action: string;
  fields: GovernanceActionField[];
  impact: string;
  resolve: (value: null | string) => void;
  title: string;
};

type GovernanceDetailTab = 'audit' | 'config' | 'event' | 'evidence';

type GovernanceDetailState = {
  auditHint: string;
  fields: GovernanceActionField[];
  record: Record<string, any>;
  subtitle: string;
  title: string;
};

type ConfigDomainRow = {
  active_version?: number;
  approved_count?: number;
  bootstrap_fallback?: boolean;
  domain: string;
  file_diff_count?: number;
  latest_version?: number;
  proposed_count?: number;
  schema_version?: string;
  status: Record<string, any>;
  version_count?: number;
};

type KeyValueRow = {
  category: string;
  key: string;
  value: unknown;
};

const governanceActionRequest = ref<GovernanceActionRequest | null>(null);
const governanceActionReason = ref('');
const governanceActionError = ref('');
const selectedGovernanceDetail = ref<GovernanceDetailState | null>(null);
const governanceDetailTab = ref<GovernanceDetailTab>('config');
let governanceActionSettled = false;
const governanceDetailTabs: Array<{ key: GovernanceDetailTab; label: string }> = [
  { key: 'config', label: '配置' },
  { key: 'event', label: '事件' },
  { key: 'evidence', label: '证据' },
  { key: 'audit', label: '审计' },
];

async function runAdminAction(action: string, task: () => Promise<void>) {
  adminBusy.value = action;
  try {
    await task();
    message.success(`已提交：${formatActionLabel(action)}`);
  } catch (error) {
    message.error(error instanceof Error ? error.message : String(error));
  } finally {
    adminBusy.value = '';
  }
}

function triggerSkillUpload() {
  skillFileInput.value?.click();
}

async function doInstallSkill(file: File, overwrite: boolean) {
  const result = await installSkill(file, overwrite, project.value);
  if (result.requires_approval || result.proposal) {
    message.success(
      `已提交技能供应链审查：${result.proposal?.skill_name ?? result.skill?.name ?? file.name}`,
    );
    await refreshOverview();
    return;
  }
  message.success(
    `已安装技能 ${result.skill?.name ?? file.name}${result.available ? '' : '（当前项目/画像下不可见）'}`,
  );
  await refreshOverview();
}

async function onSkillFileChange(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = ''; // 允许再次选择同名文件
  if (!file) return;
  skillBusy.value = true;
  try {
    await doInstallSkill(file, false);
  } catch (error) {
    const msg = error instanceof Error ? error.message : String(error);
    // 同名已存在 -> 通过统一治理确认后重试覆盖安装。
    if (msg.includes('已存在')) {
      const reason = await requestGovernanceActionReason({
        action: 'skill install overwrite',
        fields: [
          governanceField('文件名', file.name),
          governanceField('后端提示', msg),
        ],
        impact: '将覆盖已存在的运行时技能；后端仍会走供应链扫描、Secret 泄露检查和审批提案路径。',
        title: '确认覆盖安装技能',
      });
      if (reason === null) return;
      try {
        await doInstallSkill(file, true);
      } catch (retryError) {
        message.error(
          retryError instanceof Error ? retryError.message : String(retryError),
        );
      }
    } else {
      message.error(msg);
    }
  } finally {
    skillBusy.value = false;
  }
}

async function onExportSkill(name: string) {
  try {
    await exportSkill(name);
    message.success(`已导出 ${name}.skill`);
  } catch (error) {
    message.error(error instanceof Error ? error.message : String(error));
  }
}

async function onUninstallSkill(name: string) {
  const reason = await requestGovernanceActionReason({
    action: `skill uninstall ${name}`,
    fields: [governanceField('技能名', name, { mono: true })],
    impact: '将卸载运行时自定义技能；此操作不会展示或返回技能内容正文，审计只保留脱敏元数据。',
    title: '确认卸载自定义技能',
  });
  if (reason === null) return;
  skillBusy.value = true;
  try {
    await uninstallSkill(name);
    message.success(`已卸载 ${name}`);
    await refreshOverview();
  } catch (error) {
    message.error(error instanceof Error ? error.message : String(error));
  } finally {
    skillBusy.value = false;
  }
}

async function onReloadSkills() {
  skillBusy.value = true;
  try {
    const result = await reloadSkills();
    message.success(`已从磁盘重载，当前 ${result.skills?.length ?? 0} 个技能`);
    await refreshOverview();
  } catch (error) {
    message.error(error instanceof Error ? error.message : String(error));
  } finally {
    skillBusy.value = false;
  }
}

function openApprovalDetail(approval: ApprovalRecord) {
  selectedApproval.value = approval;
  approvalDetailDrawerApi.setData(approval).open();
}

function openApprovalDecision(approval: ApprovalRecord, decision: 'approve' | 'reject') {
  if (!canManageApprovals.value) {
    message.warning('当前角色无权执行治理动作');
    return;
  }
  selectedApproval.value = approval;
  approvalDecision.value = decision;
  approvalExpectedVersion.value = String(approval.expected_version || approval.current_version || '');
  approvalIdempotencyKey.value = globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}`;
  approvalReason.value = formatActionLabel(`approval ${decision}`);
  approvalTicket.value = '';
  approvalModalError.value = '';
  approvalDecisionModalApi.open();
}

async function submitApprovalDecision() {
  const approval = selectedApproval.value;
  if (!approval) {
    approvalModalError.value = '未选择审批请求';
    return;
  }
  const reason = approvalReason.value.trim();
  if (!reason) {
    approvalModalError.value = '请填写审批原因';
    return;
  }
  const expectedVersion = approvalExpectedVersion.value.trim();
  if (!expectedVersion) {
    approvalModalError.value = '请确认当前版本 expected_version';
    return;
  }
  const ticket = approvalTicket.value.trim();
  if (!ticket) {
    approvalModalError.value = '请填写 ticket 或 change_id';
    return;
  }
  const action = `approval ${approvalDecision.value}`;
  adminBusy.value = action;
  approvalDecisionModalApi.lock();
  try {
    await resolveApproval(
      approval.approval_id,
      approvalDecision.value,
      reason,
      project.value,
      profileKey.value,
      {
        expectedVersion,
        idempotencyKey: approvalIdempotencyKey.value,
        ticket,
      },
    );
    message.success(`已提交：${formatActionLabel(action)}`);
    await refreshApprovals(approvalStatusFilter.value || undefined);
    await refreshOverview();
    await approvalDecisionModalApi.close();
  } catch (error) {
    message.error(error instanceof Error ? error.message : String(error));
  } finally {
    approvalDecisionModalApi.unlock();
    adminBusy.value = '';
  }
}

function approvalRowActions(approval: ApprovalRecord): any[] {
  const actions: any[] = [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openApprovalDetail.bind(null, approval),
    },
  ];
  if (canManageApprovals.value) {
    actions.push(
      {
        label: '批准',
        type: 'link',
        icon: 'lucide:check',
        disabled: !!adminBusy.value || approval.status !== 'pending',
        onClick: openApprovalDecision.bind(null, approval, 'approve'),
      },
      {
        label: '拒绝',
        type: 'link',
        danger: true,
        icon: 'lucide:x',
        disabled: !!adminBusy.value || approval.status !== 'pending',
        onClick: openApprovalDecision.bind(null, approval, 'reject'),
      },
    );
  }
  actions.push({
    label: 'RunTrace',
    type: 'link',
    icon: 'lucide:activity',
    disabled: !approval.run_id,
    onClick: () => approval.run_id && openRunTrace(approval.run_id),
  });
  return actions;
}

function governanceField(
  label: string,
  value: unknown,
  options: { mono?: boolean; status?: string } = {},
): GovernanceActionField {
  return {
    label,
    mono: options.mono,
    status: options.status,
    value: value === undefined || value === null || value === '' ? '-' : value,
  };
}

function automationJobFields(job?: AutomationJob, fallbackId = '') {
  return [
    governanceField('任务 ID', job?.job_id || fallbackId, { mono: true }),
    governanceField('任务名称', job?.name || '-'),
    governanceField('当前状态', readableStatus(job?.status), { status: job?.status }),
    governanceField('启用状态', booleanText(job?.enabled)),
    governanceField('更新时间', fmtTime(job?.updated_at) || '-'),
  ];
}

function automationWebhookFields(hook?: AutomationWebhook, fallbackId = '') {
  return [
    governanceField('映射 ID', hook?.mapping_id || fallbackId, { mono: true }),
    governanceField('映射名称', hook?.name || '-'),
    governanceField('当前状态', readableStatus(hook?.status), { status: hook?.status }),
    governanceField('启用状态', booleanText(hook?.enabled)),
    governanceField('关联任务', hook?.spec?.job_id || '-', { mono: true }),
    governanceField('更新时间', fmtTime(hook?.updated_at) || '-'),
  ];
}

function automationRunFields(run: AutomationRun) {
  return [
    governanceField('运行 ID', run.run_id, { mono: true }),
    governanceField('任务 ID', run.job_id || '-', { mono: true }),
    governanceField('当前状态', readableStatus(run.status), { status: run.status }),
    governanceField('触发类型', run.trigger_type || '-'),
    governanceField('开始时间', fmtTime(run.started_at) || '-'),
    governanceField('结束时间', fmtTime(run.finished_at) || '-'),
  ];
}

function runSummaryFields(run: AdminRunSummary) {
  return [
    governanceField('运行 ID', run.run_id, { mono: true }),
    governanceField('状态', readableStatus(run.status), { status: run.status }),
    governanceField('用户', run.user_id || '-'),
    governanceField('会话线程', run.thread_id || '-', { mono: true }),
    governanceField('Trace ID', run.trace_id || '-', { mono: true }),
    governanceField('Agent 配置', run.agent_profile || '-'),
    governanceField('最后事件', run.last_event_type || '-'),
    governanceField('事件数', run.event_count ?? 0),
    governanceField('最后事件哈希', run.last_event_hash || '-', { mono: true }),
    governanceField('更新时间', fmtTime(run.updated_at) || '-'),
  ];
}

function runTraceEventFields(event: RunTraceEvent) {
  return [
    governanceField('事件 ID', event.event_id || `${event.run_id}:${event.seq}`, { mono: true }),
    governanceField('运行 ID', event.run_id, { mono: true }),
    governanceField('序号', event.seq),
    governanceField('事件类型', event.event_type),
    governanceField('用户', event.user_id || '-'),
    governanceField('会话线程', event.thread_id || '-', { mono: true }),
    governanceField('Trace ID', event.trace_id || '-', { mono: true }),
    governanceField('Agent 配置', event.agent_profile || '-'),
    governanceField('时间', fmtTime(event.created_at) || '-'),
    governanceField('载荷正文', '仅脱敏预览'),
  ];
}

function evidenceExportFields(item: RunEvidenceExport) {
  const raw = item as Record<string, any>;
  return [
    governanceField('证据哈希', item.evidence_hash || '-', { mono: true }),
    governanceField('Schema 版本', item.schema_version || '-'),
    governanceField('生成时间', fmtTime(item.generated_at) || '-'),
    governanceField('运行 ID', item.run?.run_id || selectedRunId.value || '-', { mono: true }),
    governanceField('审计锚点', item.audit_anchor?.audit_hash || '-', { mono: true }),
    governanceField('事件哈希数', item.event_hashes?.length ?? 0),
    governanceField('包含内容', raw.content_included === true ? '是' : '否'),
    governanceField('包含密钥', raw.secret_included === true ? '是' : '否'),
  ];
}

function imChannelFields(channel?: ImChannel, fallbackId = '') {
  return [
    governanceField('通道 ID', channel?.channel_id || fallbackId, { mono: true }),
    governanceField('通道名称', channel?.name || '-'),
    governanceField('平台', channel?.platform || '-'),
    governanceField('连接模式', channel?.connection_mode || '-'),
    governanceField('当前状态', readableStatus(channel?.status), { status: channel?.status }),
    governanceField('连接状态', readableStatus(channel?.connection_state), {
      status: channel?.connection_state,
    }),
    governanceField('更新时间', fmtTime(channel?.updated_at) || '-'),
  ];
}

function imBindingFields(binding?: ImBinding, fallbackId = '') {
  return [
    governanceField('绑定 ID', binding?.binding_id || fallbackId, { mono: true }),
    governanceField('通道 ID', binding?.channel_id || '-', { mono: true }),
    governanceField('服务商用户', binding?.provider_display_redacted || binding?.platform_user_id_hash || '-'),
    governanceField('Yudao 用户', binding?.yudao_display_name || binding?.yudao_user_id || '-'),
    governanceField('当前状态', readableStatus(binding?.status), { status: binding?.status }),
  ];
}

function imEventFields(event: ImEvent) {
  return [
    governanceField('事件 ID', event.event_id, { mono: true }),
    governanceField('通道 ID', event.channel_id || '-', { mono: true }),
    governanceField('入站状态', readableStatus(event.ingress_status), {
      status: event.ingress_status,
    }),
    governanceField('派发状态', readableStatus(event.dispatch_status), {
      status: event.dispatch_status,
    }),
    governanceField('聊天类型', event.chat_type || '-'),
    governanceField('运行 ID', event.run_id || '-', { mono: true }),
  ];
}

function imDispatchFields(item: ImDispatch) {
  return [
    governanceField('派发 ID', item.dispatch_id, { mono: true }),
    governanceField('事件 ID', item.event_id || '-', { mono: true }),
    governanceField('通道 ID', item.channel_id || '-', { mono: true }),
    governanceField('当前状态', readableStatus(item.status), { status: item.status }),
    governanceField('尝试次数', `${item.attempt_count ?? 0}/${item.max_attempts ?? '-'}`),
    governanceField('下次尝试', fmtTime(item.next_attempt_at) || '-'),
  ];
}

function imReceiptFields(receipt: ImReceipt) {
  return [
    governanceField('回执 ID', receipt.receipt_id, { mono: true }),
    governanceField('通道 ID', receipt.channel_id || '-', { mono: true }),
    governanceField('运行 ID', receipt.run_id || '-', { mono: true }),
    governanceField('当前状态', readableStatus(receipt.status), { status: receipt.status }),
    governanceField('服务商消息', receipt.platform_message_id || '-', { mono: true }),
  ];
}

function profileFields(profile: AgentProfile) {
  return [
    governanceField('配置标识', profile.key, { mono: true }),
    governanceField('名称', profile.name || '-'),
    governanceField('项目', profile.project_code || project.value),
    governanceField('默认模型', profile.default_model || '-'),
    governanceField('默认技能', profile.default_skill || '-'),
    governanceField('来源', readableSource(profile.source)),
  ];
}

function toolFields(tool: ToolCatalogEntry) {
  return [
    governanceField('工具名', tool.tool_name, { mono: true }),
    governanceField('展示名', tool.display_name || '-'),
    governanceField('风险', readableRisk(tool.risk_level), { status: tool.risk_level }),
    governanceField('审批', tool.requires_approval ? '需要' : '不需要'),
    governanceField('来源', readableSource(tool.source)),
    governanceField('MCP 服务', tool.mcp_server || '-'),
  ];
}

function mcpServerFields(server: McpServerStatus) {
  return [
    governanceField('服务', server.name, { mono: true }),
    governanceField('展示名', server.display_name || '-'),
    governanceField('连接方式', server.transport || 'stdio'),
    governanceField('健康状态', readableStatus(server.health?.status), {
      status: server.health?.status,
    }),
    governanceField('启用状态', booleanText(server.enabled)),
    governanceField('运行时熔断', booleanText(server.runtime?.runtime_kill_switch)),
  ];
}

function mcpToolFields(tool: ToolCatalogEntry) {
  return [
    governanceField('工具名', tool.tool_name, { mono: true }),
    governanceField('MCP 工具', tool.mcp_tool || '-'),
    governanceField('MCP 服务', tool.mcp_server || '-'),
    governanceField('风险', readableRisk(tool.risk_level), { status: tool.risk_level }),
    governanceField('审批', tool.requires_approval ? '需要' : '不需要'),
    governanceField('健康状态', readableStatus(tool.health_status), { status: tool.health_status }),
  ];
}

function skillProposalFields(proposal: SkillProposalRecord) {
  return [
    governanceField('提案 ID', proposal.proposal_id, { mono: true }),
    governanceField('技能', proposal.skill_name || proposal.filename || '-'),
    governanceField('状态', readableStatus(proposal.status), { status: proposal.status }),
    governanceField('申请人', proposal.requested_by || '-'),
    governanceField('sha256', proposal.sha256 || '-', { mono: true }),
    governanceField('内容包含', booleanText(proposal.content_included)),
  ];
}

function packageFields(pkg: ExtensionPackageEntry) {
  return [
    governanceField('扩展包 ID', pkg.id, { mono: true }),
    governanceField('名称', pkg.display_name || '-'),
    governanceField('状态', readableStatus(pkg.status || (pkg.enabled === false ? 'disabled' : 'enabled')), {
      status: pkg.status || (pkg.enabled === false ? 'disabled' : 'enabled'),
    }),
    governanceField('版本', pkg.version || '-'),
    governanceField('风险', readableRisk(pkg.risk_level), { status: pkg.risk_level }),
    governanceField('签名', readableStatus(pkg.signature?.status || 'unsigned')),
  ];
}

function skillFields(skill: SkillCatalogEntry) {
  return [
    governanceField('技能名', skill.name, { mono: true }),
    governanceField('展示名', skill.display_name || '-'),
    governanceField('扩展包', skill.package || '旧版'),
    governanceField('状态', skill.enabled === false ? '已停用' : '已启用', {
      status: skill.enabled === false ? 'disabled' : 'enabled',
    }),
    governanceField('风险', readableRisk(skill.risk_level), { status: skill.risk_level }),
    governanceField('签名', readableStatus(skill.security?.signature_status || 'unsigned')),
  ];
}

function memoryFields(memory: MemoryItem) {
  return [
    governanceField('记忆 ID', memory.id, { mono: true }),
    governanceField('名称', memory.name || `记忆 #${memory.id}`),
    governanceField('状态', readableStatus(memory.status), { status: memory.status }),
    governanceField('用户', memory.user_id || '-'),
    governanceField('Agent 配置', memory.profile_key || '全部'),
    governanceField('敏感级别', readableStatus(memory.sensitivity || 'internal')),
  ];
}

function secretFields(secret: SecretStatus) {
  return [
    governanceField('密钥路径', secret.key_path, { mono: true }),
    governanceField('SecretRef', secret.ref, { mono: true }),
    governanceField('状态', secret.present ? '已解析' : '缺失', {
      status: secret.present ? 'resolved' : 'missing',
    }),
    governanceField('协议', secret.scheme || '-'),
    governanceField('来源', secret.source || '-'),
    governanceField('旧占位', booleanText(secret.legacy_placeholder)),
  ];
}

function ragProviderFields(provider: RagProviderStatus) {
  return [
    governanceField('服务商', provider.name, { mono: true }),
    governanceField('状态', readableStatus(provider.state), { status: provider.state }),
    governanceField('端点', provider.endpoint || '-', { mono: true }),
    governanceField('白名单', booleanText(provider.endpoint_allowlisted)),
    governanceField('API Key', provider.api_key_present ? '已解析' : '缺失'),
    governanceField('生产回答', booleanText(provider.production_answering)),
  ];
}

function ragKnowledgeFields(item: RagKnowledgeStatus) {
  return [
    governanceField('知识 ID', item.knowledge_id, { mono: true }),
    governanceField('名称', item.display_name || '-'),
    governanceField('状态', readableStatus(item.status), { status: item.status }),
    governanceField('服务商', item.provider || '-'),
    governanceField('项目', item.project || project.value),
    governanceField('ACL', booleanText(item.acl_required)),
  ];
}

function registryFields(item: KnowledgeRegistryEntry) {
  return [
    governanceField('知识 ID', item.knowledge_id, { mono: true }),
    governanceField('名称', item.display_name || '-'),
    governanceField('运行时', item.runtime_enabled ? '就绪' : '阻断', {
      status: item.runtime_enabled ? 'ready' : 'blocked',
    }),
    governanceField('生命周期', readableStatus(item.lifecycle_status), {
      status: item.lifecycle_status,
    }),
    governanceField('评测', readableStatus(item.eval_status), { status: item.eval_status }),
    governanceField('灰度', readableStatus(item.rollout_status), { status: item.rollout_status }),
  ];
}

function configDomainFields(row: ConfigDomainRow) {
  return [
    governanceField('配置域', row.domain, { mono: true }),
    governanceField('Schema 版本', row.schema_version || '-'),
    governanceField('生效版本', scalarStatus(row.active_version)),
    governanceField('最新版本', scalarStatus(row.latest_version)),
    governanceField('待批', scalarStatus(row.proposed_count)),
    governanceField('差异', scalarStatus(row.file_diff_count)),
  ];
}

function keyValueFields(row: KeyValueRow) {
  return [
    governanceField('类别', row.category),
    governanceField('键', readableKey(row.key), { mono: true }),
    governanceField('值', scalarStatus(row.value)),
  ];
}

function doctorFindingFields(finding: Record<string, any>) {
  return [
    governanceField('诊断码', finding.code || '-', { mono: true }),
    governanceField('标题', finding.title || '-'),
    governanceField('严重级别', readableStatus(finding.severity), { status: finding.severity }),
    governanceField('关联视图', finding.view || '-'),
    governanceField('项目', finding.project || project.value),
  ];
}

function openGovernanceDetail(detail: GovernanceDetailState, tab: GovernanceDetailTab = 'config') {
  selectedGovernanceDetail.value = detail;
  governanceDetailTab.value = tab;
  governanceDetailDrawerApi.open();
}

function openAutomationJobDetail(job: AutomationJob) {
  openGovernanceDetail({
    auditHint: '自动化任务治理审计',
    fields: automationJobFields(job),
    record: job as Record<string, any>,
    subtitle: job.name || job.job_id,
    title: '自动化任务详情',
  });
}

function openAutomationWebhookDetail(hook: AutomationWebhook) {
  openGovernanceDetail({
    auditHint: 'Webhook 映射治理审计',
    fields: automationWebhookFields(hook),
    record: hook as Record<string, any>,
    subtitle: hook.name || hook.mapping_id,
    title: 'Webhook 映射详情',
  });
}

function openAutomationRunDetail(run: AutomationRun) {
  openGovernanceDetail({
    auditHint: '自动化投递回执与运行证据',
    fields: automationRunFields(run),
    record: run as Record<string, any>,
    subtitle: run.run_id,
    title: '自动化运行详情',
  });
}

function openRunSummaryDetail(
  run: AdminRunSummary,
  tab: GovernanceDetailTab = 'event',
  syncRoute = true,
) {
  openGovernanceDetail({
    auditHint: 'RunTrace 运行摘要证据',
    fields: runSummaryFields(run),
    record: run as Record<string, any>,
    subtitle: run.run_id,
    title: '运行排障详情',
  }, tab);
  if (syncRoute) void syncRunDrawerRoute('run', run.run_id, tab);
}

function openRunTraceEventDetail(
  event: RunTraceEvent,
  tab: GovernanceDetailTab = 'event',
  syncRoute = true,
) {
  selectedRunId.value = event.run_id;
  openGovernanceDetail({
    auditHint: 'RunTrace 事件与脱敏载荷证据',
    fields: runTraceEventFields(event),
    record: event as Record<string, any>,
    subtitle: event.event_id || `${event.run_id}:${event.seq}`,
    title: 'RunTrace 事件详情',
  }, tab);
  if (syncRoute) void syncRunDrawerRoute('event', event.event_id || `${event.run_id}:${event.seq}`, tab);
}

function openEvidenceExportDetail(tab: GovernanceDetailTab = 'evidence', syncRoute = true) {
  if (!evidenceExport.value) return;
  openGovernanceDetail({
    auditHint: '运行证据导出与审计锚点',
    fields: evidenceExportFields(evidenceExport.value),
    record: evidenceExport.value as Record<string, any>,
    subtitle: evidenceExport.value.evidence_hash || selectedRunId.value || 'evidence',
    title: '运行证据详情',
  }, tab);
  if (syncRoute) {
    void syncRunDrawerRoute('evidence', selectedRunId.value || evidenceExport.value.run?.run_id || '', tab);
  }
}

function openImChannelDetail(channel: ImChannel) {
  openGovernanceDetail({
    auditHint: '企业 IM 通道治理审计',
    fields: imChannelFields(channel),
    record: channel as Record<string, any>,
    subtitle: channel.name || channel.channel_id,
    title: 'IM 通道详情',
  });
}

function openImBindingDetail(binding: ImBinding) {
  openGovernanceDetail({
    auditHint: '身份绑定治理审计',
    fields: imBindingFields(binding),
    record: binding as Record<string, any>,
    subtitle: binding.yudao_display_name || binding.binding_id,
    title: 'IM 身份绑定详情',
  });
}

function openImEventDetail(event: ImEvent) {
  openGovernanceDetail({
    auditHint: 'IM 入站与派发审计',
    fields: imEventFields(event),
    record: event as Record<string, any>,
    subtitle: event.event_id,
    title: 'IM 入站事件详情',
  });
}

function openImDispatchDetail(item: ImDispatch) {
  openGovernanceDetail({
    auditHint: 'IM 异步派发队列审计',
    fields: imDispatchFields(item),
    record: item as Record<string, any>,
    subtitle: item.dispatch_id,
    title: 'IM 派发详情',
  });
}

function openImReceiptDetail(receipt: ImReceipt) {
  openGovernanceDetail({
    auditHint: 'IM 投递回执审计',
    fields: imReceiptFields(receipt),
    record: receipt as Record<string, any>,
    subtitle: receipt.receipt_id,
    title: 'IM 投递回执详情',
  });
}

function openProfileDetail(profile: AgentProfile) {
  openGovernanceDetail({
    auditHint: 'Agent 配置目录与 RBAC 过滤证据',
    fields: profileFields(profile),
    record: profile as Record<string, any>,
    subtitle: profile.name || profile.key,
    title: 'Agent 配置详情',
  });
}

function openToolDetail(tool: ToolCatalogEntry) {
  openGovernanceDetail({
    auditHint: '工具目录与 RBAC 过滤证据',
    fields: toolFields(tool),
    record: tool as Record<string, any>,
    subtitle: tool.display_name || tool.tool_name,
    title: '工具详情',
  });
}

function openMcpServerDetail(server: McpServerStatus) {
  openGovernanceDetail({
    auditHint: 'MCP 服务运行时与门禁审计',
    fields: mcpServerFields(server),
    record: server as Record<string, any>,
    subtitle: server.display_name || server.name,
    title: 'MCP 服务详情',
  });
}

function openMcpToolDetail(tool: ToolCatalogEntry) {
  openGovernanceDetail({
    auditHint: 'MCP 工具门禁与审批适配证据',
    fields: mcpToolFields(tool),
    record: tool as Record<string, any>,
    subtitle: tool.display_name || tool.mcp_tool || tool.tool_name,
    title: 'MCP 工具门禁详情',
  });
}

function openSkillProposalDetail(proposal: SkillProposalRecord) {
  openGovernanceDetail({
    auditHint: '技能供应链提案审计',
    fields: skillProposalFields(proposal),
    record: proposal as Record<string, any>,
    subtitle: proposal.skill_name || proposal.filename || proposal.proposal_id,
    title: '技能提案详情',
  });
}

function openPackageDetail(pkg: ExtensionPackageEntry) {
  openGovernanceDetail({
    auditHint: '扩展包注册证据',
    fields: packageFields(pkg),
    record: pkg as Record<string, any>,
    subtitle: pkg.display_name || pkg.id,
    title: '扩展包详情',
  });
}

function openSkillDetail(skill: SkillCatalogEntry) {
  openGovernanceDetail({
    auditHint: '技能目录与上下文策略证据',
    fields: skillFields(skill),
    record: skill as Record<string, any>,
    subtitle: skill.display_name || skill.name,
    title: '技能详情',
  });
}

function openMemoryDetail(memory: MemoryItem, title = '记忆详情') {
  openGovernanceDetail({
    auditHint: '记忆治理、审查与留存证据',
    fields: memoryFields(memory),
    record: memory as Record<string, any>,
    subtitle: memory.name || `记忆 #${memory.id}`,
    title,
  });
}

function openSecretDetail(secret: SecretStatus) {
  openGovernanceDetail({
    auditHint: 'SecretRef 状态与脱敏预览',
    fields: secretFields(secret),
    record: secret as Record<string, any>,
    subtitle: secret.key_path,
    title: 'SecretRef 详情',
  });
}

function openRagProviderDetail(provider: RagProviderStatus) {
  openGovernanceDetail({
    auditHint: 'Secure RAG 服务商就绪证据',
    fields: ragProviderFields(provider),
    record: provider as Record<string, any>,
    subtitle: provider.name,
    title: 'RAG 服务商详情',
  });
}

function openRagKnowledgeDetail(item: RagKnowledgeStatus) {
  openGovernanceDetail({
    auditHint: 'RAG 知识映射证据',
    fields: ragKnowledgeFields(item),
    record: item as Record<string, any>,
    subtitle: item.display_name || item.knowledge_id,
    title: '知识映射详情',
  });
}

function openRegistryDetail(item: KnowledgeRegistryEntry) {
  openGovernanceDetail({
    auditHint: '知识注册、灰度与 ACL 证据',
    fields: registryFields(item),
    record: item as Record<string, any>,
    subtitle: item.display_name || item.knowledge_id,
    title: '知识注册表详情',
  });
}

function openConfigDomainDetail(row: ConfigDomainRow) {
  openGovernanceDetail({
    auditHint: '配置迁移域审计',
    fields: configDomainFields(row),
    record: row.status,
    subtitle: row.domain,
    title: '配置域详情',
  });
}

function openKeyValueDetail(row: KeyValueRow, title = '治理项详情') {
  openGovernanceDetail({
    auditHint: `${row.category} 证据`,
    fields: keyValueFields(row),
    record: row as Record<string, any>,
    subtitle: `${row.category}:${row.key}`,
    title,
  });
}

function openDoctorFindingDetail(finding: Record<string, any>) {
  openGovernanceDetail({
    auditHint: '自诊断发现与关联修复证据',
    fields: doctorFindingFields(finding),
    record: finding,
    subtitle: finding.title || finding.code || '诊断发现',
    title: '自诊断发现详情',
  });
}

function memoryReviewRowActions(memory: MemoryItem): any[] {
  const actions: any[] = [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openMemoryDetail.bind(null, memory, '记忆审查详情'),
    },
    {
      label: '导出',
      type: 'link',
      icon: 'lucide:file-down',
      disabled: !!adminBusy.value,
      onClick: onMemoryExport.bind(null, memory.user_id),
    },
  ];
  if (canManageGovernance.value) {
    actions.push(
      {
        label: '批准',
        type: 'link',
        icon: 'lucide:check',
        disabled: !!adminBusy.value,
        onClick: onMemoryReviewDecision.bind(null, memory.id, memory.user_id, 'approve'),
      },
      {
        label: '拒绝',
        type: 'link',
        danger: true,
        icon: 'lucide:x',
        disabled: !!adminBusy.value,
        onClick: onMemoryReviewDecision.bind(null, memory.id, memory.user_id, 'reject'),
      },
    );
  }
  return actions;
}

function memoryRowActions(memory: MemoryItem): any[] {
  const actions: any[] = [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openMemoryDetail.bind(null, memory, '记忆详情'),
    },
    {
      label: '导出',
      type: 'link',
      icon: 'lucide:file-down',
      disabled: !!adminBusy.value,
      onClick: onMemoryExport.bind(null, memory.user_id),
    },
  ];
  if (canManageGovernance.value) {
    actions.push({
      label: '删除',
      type: 'link',
      danger: true,
      icon: 'lucide:trash-2',
      disabled: !!adminBusy.value,
      onClick: onMemoryDelete.bind(null, memory.id, memory.user_id),
    });
  }
  return actions;
}

function secretRowActions(secret: SecretStatus): any[] {
  return [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openSecretDetail.bind(null, secret),
    },
  ];
}

function ragProviderRowActions(provider: RagProviderStatus): any[] {
  return [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openRagProviderDetail.bind(null, provider),
    },
  ];
}

function ragKnowledgeRowActions(item: RagKnowledgeStatus): any[] {
  return [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openRagKnowledgeDetail.bind(null, item),
    },
    {
      label: 'RunTrace',
      type: 'link',
      icon: 'lucide:activity',
      onClick: openView.bind(null, 'runs'),
    },
  ];
}

function registryRowActions(item: KnowledgeRegistryEntry): any[] {
  const actions: any[] = [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openRegistryDetail.bind(null, item),
    },
  ];
  if (item.deep_link) {
    actions.push({
      label: 'Ops',
      type: 'link',
      icon: 'lucide:external-link',
      onClick: openExternal.bind(null, item.deep_link),
    });
  }
  if (canManageGovernance.value) {
    actions.push(
      {
        label: '申请',
        type: 'link',
        icon: 'lucide:send',
        disabled: !!adminBusy.value,
        onClick: onRagRolloutRequest.bind(null, item.knowledge_id),
      },
      {
        label: '启用',
        type: 'link',
        icon: 'lucide:toggle-right',
        disabled: !!adminBusy.value || item.enabled === true,
        onClick: onKnowledgeToggle.bind(null, item.knowledge_id, true),
      },
      {
        label: '停用',
        type: 'link',
        danger: true,
        icon: 'lucide:toggle-left',
        disabled: !!adminBusy.value || item.enabled === false,
        onClick: onKnowledgeToggle.bind(null, item.knowledge_id, false),
      },
    );
  }
  return actions;
}

function configDomainRowActions(row: ConfigDomainRow): any[] {
  const actions: any[] = [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openConfigDomainDetail.bind(null, row),
    },
    {
      label: '差异',
      type: 'link',
      icon: 'lucide:git-compare-arrows',
      disabled: !!adminBusy.value,
      onClick: onConfigDiff.bind(null, row.domain, row.latest_version),
    },
  ];
  if (canManageGovernance.value) {
    actions.push(
      {
        label: '提案',
        type: 'link',
        icon: 'lucide:plus',
        disabled: !!adminBusy.value,
        onClick: onConfigPropose.bind(null, row.domain),
      },
      {
        label: '批准',
        type: 'link',
        icon: 'lucide:check',
        disabled: !!adminBusy.value || !latestConfigVersion(row.status, 'proposed'),
        onClick: onConfigDecision.bind(null, row.domain, 'approve', latestConfigVersion(row.status, 'proposed')),
      },
      {
        label: '应用',
        type: 'link',
        icon: 'lucide:upload-cloud',
        disabled: !!adminBusy.value || !latestConfigVersion(row.status, 'approved'),
        onClick: onConfigDecision.bind(null, row.domain, 'apply', latestConfigVersion(row.status, 'approved')),
      },
      {
        label: '回滚',
        type: 'link',
        danger: true,
        icon: 'lucide:undo-2',
        disabled: !!adminBusy.value || !row.active_version,
        onClick: onConfigRollback.bind(null, row.domain),
      },
    );
  }
  return actions;
}

function keyValueRowActions(row: KeyValueRow, title?: string): any[] {
  return [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openKeyValueDetail.bind(null, row, title),
    },
  ];
}

function opsIntegrityRowActions(row: Record<string, any>): any[] {
  return [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: () =>
        openGovernanceDetail({
          auditHint: 'backup integrity check evidence',
          fields: [
            governanceField('路径', row.path || '-', { mono: true }),
            governanceField('状态', row.ok ? '正常' : '失败', {
              status: row.ok ? 'ok' : 'failed',
            }),
            governanceField('检查结果', readableStatus(row.status)),
            governanceField('错误', row.error || '-'),
          ],
          record: row,
          subtitle: row.path || 'integrity-check',
          title: '运维完整性详情',
        }),
    },
  ];
}

function doctorFindingRowActions(finding: Record<string, any>): any[] {
  return [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openDoctorFindingDetail.bind(null, finding),
    },
    {
      label: '定位',
      type: 'link',
      icon: 'lucide:crosshair',
      onClick: openView.bind(null, finding.view || 'doctor'),
    },
  ];
}

function runSummaryRowActions(run: AdminRunSummary): any[] {
  return [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openRunSummaryDetail.bind(null, run, 'event'),
    },
    {
      label: '事件',
      type: 'link',
      icon: 'lucide:list-tree',
      onClick: openRunTrace.bind(null, run.run_id),
    },
    {
      label: '证据',
      type: 'link',
      icon: 'lucide:file-down',
      onClick: openRunEvidence.bind(null, run.run_id),
    },
  ];
}

function runTraceEventRowActions(event: RunTraceEvent): any[] {
  return [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openRunTraceEventDetail.bind(null, event, 'event'),
    },
    {
      label: '证据',
      type: 'link',
      icon: 'lucide:file-down',
      disabled: !event.run_id,
      onClick: openRunEvidence.bind(null, event.run_id),
    },
  ];
}

function profileRowActions(profile: AgentProfile): any[] {
  return [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openProfileDetail.bind(null, profile),
    },
    {
      label: '使用',
      type: 'link',
      icon: 'lucide:message-square',
      disabled: profile.key === profileKey.value,
      onClick: async () => {
        setProfileKey(profile.key);
        await syncFilterRoute();
        await refreshOverview();
      },
    },
  ];
}

function toolRowActions(tool: ToolCatalogEntry): any[] {
  const actions: any[] = [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openToolDetail.bind(null, tool),
    },
  ];
  if (tool.related_skills?.length) {
    actions.push({
      label: 'Skills',
      type: 'link',
      icon: 'lucide:blocks',
      onClick: () => {
        skillSearch.value = tool.related_skills?.[0] || '';
        void openView('skills');
      },
    });
  }
  if (tool.mcp_server) {
    actions.push({
      label: 'MCP',
      type: 'link',
      icon: 'lucide:server',
      onClick: () => {
        mcpSearch.value = String(tool.mcp_server || '');
        void openView('mcp');
      },
    });
  }
  return actions;
}

function mcpServerRowActions(server: McpServerStatus): any[] {
  const actions: any[] = [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openMcpServerDetail.bind(null, server),
    },
    {
      label: '工具',
      type: 'link',
      icon: 'lucide:wrench',
      onClick: () => {
        mcpSearch.value = server.name;
      },
    },
  ];
  if (canManageGovernance.value && server.transport === 'http') {
    actions.push(
      {
        label: '熔断',
        type: 'link',
        danger: true,
        icon: 'lucide:octagon-x',
        disabled: !!adminBusy.value || !!server.runtime?.runtime_kill_switch,
        onClick: onMcpRuntimeKillSwitch.bind(null, server.name, true),
      },
      {
        label: '启用',
        type: 'link',
        icon: 'lucide:power',
        disabled: !!adminBusy.value || !server.runtime?.runtime_kill_switch,
        onClick: onMcpRuntimeKillSwitch.bind(null, server.name, false),
      },
    );
  }
  return actions;
}

function mcpToolRowActions(tool: ToolCatalogEntry): any[] {
  return [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openMcpToolDetail.bind(null, tool),
    },
    {
      label: '目录',
      type: 'link',
      icon: 'lucide:list',
      onClick: () => {
        assetSearch.value = tool.tool_name;
        void openView('tools');
      },
    },
  ];
}

function skillProposalRowActions(proposal: SkillProposalRecord): any[] {
  const actions: any[] = [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openSkillProposalDetail.bind(null, proposal),
    },
    {
      label: '差异',
      type: 'link',
      icon: 'lucide:file-search',
      disabled: !!adminBusy.value,
      onClick: onSkillProposalDiff.bind(null, proposal.proposal_id),
    },
  ];
  if (canManageGovernance.value) {
    actions.push(
      {
        label: '批准',
        type: 'link',
        icon: 'lucide:check',
        disabled: !!adminBusy.value || proposal.status !== 'pending_review',
        onClick: onSkillProposalDecision.bind(null, proposal.proposal_id, 'approve'),
      },
      {
        label: '拒绝',
        type: 'link',
        icon: 'lucide:x',
        disabled: !!adminBusy.value || proposal.status === 'installed',
        onClick: onSkillProposalDecision.bind(null, proposal.proposal_id, 'reject'),
      },
      {
        label: '隔离',
        type: 'link',
        icon: 'lucide:shield-alert',
        disabled: !!adminBusy.value,
        onClick: onSkillProposalDecision.bind(null, proposal.proposal_id, 'quarantine'),
      },
      {
        label: '回滚',
        type: 'link',
        danger: true,
        icon: 'lucide:undo-2',
        disabled: !!adminBusy.value || proposal.status !== 'installed',
        onClick: onSkillProposalDecision.bind(null, proposal.proposal_id, 'rollback'),
      },
    );
  }
  return actions;
}

function packageRowActions(pkg: ExtensionPackageEntry): any[] {
  return [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openPackageDetail.bind(null, pkg),
    },
    {
      label: '工具',
      type: 'link',
      icon: 'lucide:wrench',
      disabled: !pkg.tools?.length,
      onClick: () => {
        assetSearch.value = pkg.tools?.[0] || '';
        void openView('tools');
      },
    },
  ];
}

function skillRowActions(skill: SkillCatalogEntry): any[] {
  const actions: any[] = [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openSkillDetail.bind(null, skill),
    },
    {
      label: '导出',
      type: 'link',
      icon: 'lucide:download',
      disabled: skillBusy.value,
      onClick: onExportSkill.bind(null, skill.name),
    },
  ];
  if (skill.source === 'custom' && canManageGovernance.value) {
    actions.push({
      label: '卸载',
      type: 'link',
      danger: true,
      icon: 'lucide:trash-2',
      disabled: skillBusy.value,
      onClick: onUninstallSkill.bind(null, skill.name),
    });
  }
  return actions;
}

function automationJobRowActions(job: AutomationJob): any[] {
  const actions: any[] = [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openAutomationJobDetail.bind(null, job),
    },
    {
      label: '运行记录',
      type: 'link',
      icon: 'lucide:activity',
      onClick: () => {
        automationSearch.value = job.job_id;
      },
    },
  ];
  if (canManageGovernance.value) {
    actions.push(
      {
        label: '批准',
        type: 'link',
        icon: 'lucide:check',
        disabled: !!adminBusy.value || job.status !== 'proposed',
        onClick: onAutomationJobAction.bind(null, job.job_id, 'approve'),
      },
      {
        label: '启用',
        type: 'link',
        icon: 'lucide:toggle-right',
        disabled: !!adminBusy.value || job.status === 'enabled' || job.status === 'running',
        onClick: onAutomationJobAction.bind(null, job.job_id, 'enable'),
      },
      {
        label: '运行',
        type: 'link',
        icon: 'lucide:play',
        disabled: !!adminBusy.value || !job.enabled,
        onClick: onAutomationJobAction.bind(null, job.job_id, 'run'),
      },
      {
        label: '停用',
        type: 'link',
        icon: 'lucide:pause',
        disabled: !!adminBusy.value || !job.enabled,
        onClick: onAutomationJobAction.bind(null, job.job_id, 'disable'),
      },
      {
        label: '回滚',
        type: 'link',
        danger: true,
        icon: 'lucide:undo-2',
        disabled: !!adminBusy.value,
        onClick: onAutomationJobAction.bind(null, job.job_id, 'rollback'),
      },
    );
  }
  return actions;
}

function automationWebhookRowActions(hook: AutomationWebhook): any[] {
  const actions: any[] = [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openAutomationWebhookDetail.bind(null, hook),
    },
    {
      label: '定位任务',
      type: 'link',
      icon: 'lucide:crosshair',
      disabled: !hook.spec?.job_id,
      onClick: () => {
        automationSearch.value = String(hook.spec?.job_id || '');
      },
    },
  ];
  if (canManageGovernance.value) {
    actions.push(
      {
        label: '批准',
        type: 'link',
        icon: 'lucide:check',
        disabled: !!adminBusy.value || hook.status !== 'proposed',
        onClick: onAutomationWebhookAction.bind(null, hook.mapping_id, 'approve'),
      },
      {
        label: '启用',
        type: 'link',
        icon: 'lucide:toggle-right',
        disabled: !!adminBusy.value || hook.status === 'enabled',
        onClick: onAutomationWebhookAction.bind(null, hook.mapping_id, 'enable'),
      },
      {
        label: '停用',
        type: 'link',
        danger: true,
        icon: 'lucide:pause',
        disabled: !!adminBusy.value || !hook.enabled,
        onClick: onAutomationWebhookAction.bind(null, hook.mapping_id, 'disable'),
      },
    );
  }
  return actions;
}

function automationRunRowActions(run: AutomationRun): any[] {
  return [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openAutomationRunDetail.bind(null, run),
    },
    {
      label: 'RunTrace',
      type: 'link',
      icon: 'lucide:activity',
      disabled: !run.run_id,
      onClick: () => {
        if (run.run_id) void openRunTrace(run.run_id);
      },
    },
    {
      label: '定位任务',
      type: 'link',
      icon: 'lucide:crosshair',
      disabled: !run.job_id,
      onClick: () => {
        automationSearch.value = String(run.job_id || '');
      },
    },
  ];
}

function imChannelRowActions(channel: ImChannel): any[] {
  const actions: any[] = [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openImChannelDetail.bind(null, channel),
    },
    {
      label: '绑定',
      type: 'link',
      icon: 'lucide:link',
      onClick: () => {
        imSearch.value = channel.channel_id;
      },
    },
  ];
  if (canManageGovernance.value) {
    actions.push(
      {
        label: '批准',
        type: 'link',
        icon: 'lucide:check',
        disabled: !!adminBusy.value || channel.status !== 'proposed',
        onClick: onImChannelAction.bind(null, channel.channel_id, 'approve'),
      },
      {
        label: '启用',
        type: 'link',
        icon: 'lucide:toggle-right',
        disabled: !!adminBusy.value || channel.status === 'enabled',
        onClick: onImChannelAction.bind(null, channel.channel_id, 'enable'),
      },
      {
        label: '停用',
        type: 'link',
        icon: 'lucide:pause',
        disabled: !!adminBusy.value || !channel.enabled,
        onClick: onImChannelAction.bind(null, channel.channel_id, 'disable'),
      },
      {
        label: '回滚',
        type: 'link',
        danger: true,
        icon: 'lucide:undo-2',
        disabled: !!adminBusy.value,
        onClick: onImChannelAction.bind(null, channel.channel_id, 'rollback'),
      },
    );
  }
  return actions;
}

function imBindingRowActions(binding: ImBinding): any[] {
  const actions: any[] = [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openImBindingDetail.bind(null, binding),
    },
    {
      label: '通道',
      type: 'link',
      icon: 'lucide:crosshair',
      disabled: !binding.channel_id,
      onClick: () => {
        imSearch.value = String(binding.channel_id || '');
      },
    },
  ];
  if (canManageGovernance.value) {
    actions.push(
      {
        label: '批准',
        type: 'link',
        icon: 'lucide:check',
        disabled: !!adminBusy.value || binding.status !== 'proposed',
        onClick: onImBindingAction.bind(null, binding.binding_id, 'approve'),
      },
      {
        label: '停用',
        type: 'link',
        danger: true,
        icon: 'lucide:pause',
        disabled: !!adminBusy.value || binding.status === 'disabled',
        onClick: onImBindingAction.bind(null, binding.binding_id, 'disable'),
      },
    );
  }
  return actions;
}

function imEventRowActions(event: ImEvent): any[] {
  return [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openImEventDetail.bind(null, event),
    },
    {
      label: '队列',
      type: 'link',
      icon: 'lucide:list-tree',
      onClick: () => {
        imSearch.value = event.event_id;
      },
    },
    {
      label: 'RunTrace',
      type: 'link',
      icon: 'lucide:activity',
      disabled: !event.run_id,
      onClick: () => {
        if (event.run_id) void openRunTrace(event.run_id);
      },
    },
  ];
}

function imDispatchRowActions(item: ImDispatch): any[] {
  return [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openImDispatchDetail.bind(null, item),
    },
    {
      label: '事件',
      type: 'link',
      icon: 'lucide:crosshair',
      disabled: !item.event_id,
      onClick: () => {
        imSearch.value = String(item.event_id || '');
      },
    },
  ];
}

function imReceiptRowActions(receipt: ImReceipt): any[] {
  return [
    {
      label: '详情',
      type: 'link',
      icon: ACTION_ICON.VIEW,
      onClick: openImReceiptDetail.bind(null, receipt),
    },
    {
      label: 'RunTrace',
      type: 'link',
      icon: 'lucide:activity',
      disabled: !receipt.run_id,
      onClick: () => {
        if (receipt.run_id) void openRunTrace(receipt.run_id);
      },
    },
    {
      label: '通道',
      type: 'link',
      icon: 'lucide:crosshair',
      disabled: !receipt.channel_id,
      onClick: () => {
        imSearch.value = String(receipt.channel_id || '');
      },
    },
  ];
}

async function onRefreshApprovals() {
  await refreshApprovals(approvalStatusFilter.value || undefined);
}

async function onSkillProposalDiff(proposalId: string) {
  await runAdminAction('技能提案差异', async () => {
    const result = await getAdminSkillProposalDiff(proposalId, project.value, profileKey.value);
    skillProposalDiff.value = result.data || null;
  });
}

async function onSkillProposalDecision(
  proposalId: string,
  action: 'approve' | 'quarantine' | 'reject' | 'rollback',
) {
  if (!ensureGovernanceManageAccess()) return;
  const proposal = skillProposals.value.find((item) => item.proposal_id === proposalId);
  const reason = await requestGovernanceActionReason({
    action: `skill proposal ${action}`,
    fields: proposal
      ? skillProposalFields(proposal)
      : [governanceField('提案 ID', proposalId, { mono: true })],
    impact: '将修改技能供应链提案状态；差异和扫描结果只展示脱敏摘要，不展示完整技能正文或密钥。',
    title: '确认技能提案操作',
  });
  if (reason === null) return;
  await runAdminAction(`技能提案 ${action}`, async () => {
    await decideSkillProposal(proposalId, action, reason, project.value, profileKey.value);
    await refreshSkillProposals();
    await refreshOverview();
  });
}

async function onSkillQuarantineCleanup() {
  if (!ensureGovernanceManageAccess()) return;
  const reason = await requestGovernanceActionReason({
    action: '清理技能隔离区',
    fields: [
      governanceField('提案数量', skillProposals.value.length),
      governanceField('当前项目', project.value),
      governanceField('Agent 配置', profileKey.value || '项目默认'),
    ],
    impact: '将清理技能供应链隔离区；动作会通过后端审计记录原因。',
    title: '确认清理技能隔离区',
  });
  if (reason === null) return;
  await runAdminAction('清理技能隔离区', async () => {
    await cleanupSkillQuarantine(reason, project.value, profileKey.value);
    await refreshSkillProposals();
    await refreshOverview();
  });
}

async function onMcpRuntimeRefresh() {
  await runAdminAction('刷新 MCP 运行时', async () => {
    await refreshMcpRuntime(project.value, profileKey.value);
    await refreshOverview();
  });
}

async function onMcpRuntimeKillSwitch(serverName: string, enabled: boolean) {
  if (!ensureGovernanceManageAccess()) return;
  const server = filteredMcpServers.value.find((item) => item.name === serverName);
  const reason = await requestGovernanceActionReason({
    action: `MCP 运行时熔断 ${serverName} ${enabled ? '开启' : '解除'}`,
    fields: server
      ? mcpServerFields(server)
      : [governanceField('服务', serverName, { mono: true })],
    impact: enabled
      ? '将开启 MCP 运行时熔断，阻止该 HTTP MCP 服务继续被运行时调用。'
      : '将解除 MCP 运行时熔断；后端熔断开关和健康检查仍是最终裁决。',
    title: '确认 MCP 运行时熔断操作',
  });
  if (reason === null) return;
  await runAdminAction('MCP 运行时熔断', async () => {
    await setMcpRuntimeKillSwitch(serverName, enabled, reason, project.value, profileKey.value);
    await refreshOverview();
  });
}

async function onMemoryReviewDecision(memoryId: number, userId: string | undefined, action: 'approve' | 'reject') {
  if (!userId) {
    message.error('记忆用户 ID 缺失');
    return;
  }
  if (!ensureGovernanceManageAccess()) return;
  const memory = memoryReview.value.find((item) => item.id === memoryId);
  const reason = await requestGovernanceActionReason({
    action: `memory ${action}`,
    fields: memory
      ? memoryFields(memory)
      : [governanceField('记忆 ID', memoryId, { mono: true }), governanceField('用户', userId)],
    impact: '将修改记忆审查队列状态；控制台不展示完整不可信内容，动作会进入后端审计。',
    title: '确认记忆审查操作',
  });
  if (reason === null) return;
  await runAdminAction(`记忆 ${action}`, async () => {
    await decideMemoryReview(memoryId, userId, action, reason, project.value, profileKey.value);
    await refreshMemoryReview();
    await refreshMemory();
    await refreshOverview();
  });
}

async function onMemoryDelete(memoryId: number, userId: string | undefined) {
  if (!userId) {
    message.error('记忆用户 ID 缺失');
    return;
  }
  if (!ensureGovernanceManageAccess()) return;
  const memory = memories.value.find((item) => item.id === memoryId);
  const reason = await requestGovernanceActionReason({
    action: 'memory delete',
    fields: memory
      ? memoryFields(memory)
      : [governanceField('记忆 ID', memoryId, { mono: true }), governanceField('用户', userId)],
    impact: '将软删除记忆条目并保留审计；导出和详情只展示治理元数据与脱敏预览。',
    title: '确认删除记忆',
  });
  if (reason === null) return;
  await runAdminAction('删除记忆', async () => {
    await deleteMemory(memoryId, userId);
    await refreshOverview();
  });
}

async function onMemoryExport(userId: string | undefined) {
  if (!userId) {
    message.error('记忆用户 ID 缺失');
    return;
  }
  await runAdminAction('导出记忆', async () => {
    await exportMemory(userId);
  });
}

async function loadRunExplorer() {
  await refreshRunExplorer({
    eventType: runFilterEventType.value.trim() || undefined,
    runId: runFilterRunId.value.trim() || undefined,
    threadId: conversationId.value.trim() || undefined,
    user: runFilterUser.value.trim() || undefined,
  });
}

async function openRunTrace(runId: string) {
  if (!runId) return;
  selectedRunId.value = runId;
  runFilterRunId.value = runId;
  await syncRunDrawerRoute('run', runId, 'event');
  if (runSummaries.value.length === 0) await loadRunExplorer();
  await refreshRunTraceByRun(runId);
  const run = runSummaries.value.find((item) => item.run_id === runId);
  if (run) openRunSummaryDetail(run, 'event', false);
  await reloadRunGrids();
}

async function openRunEvidence(runId: string) {
  if (!runId) return;
  selectedRunId.value = runId;
  runFilterRunId.value = runId;
  await syncRunDrawerRoute('evidence', runId, 'evidence');
  if (runSummaries.value.length === 0) await loadRunExplorer();
  await refreshRunTraceByRun(runId);
  await refreshRunEvidence(runId);
  openEvidenceExportDetail('evidence', false);
  await reloadRunGrids();
}

async function loadRunEvidence() {
  if (!selectedRunId.value) return;
  await refreshRunEvidence(selectedRunId.value);
  if (evidenceExport.value?.evidence_hash) {
    message.success(`证据已导出：${shortId(evidenceExport.value.evidence_hash)}`);
    openEvidenceExportDetail('evidence');
  }
}

function latestConfigVersion(status: Record<string, any>, wanted: string) {
  const versions = Array.isArray(status.versions) ? status.versions : [];
  const matched = [...versions].reverse().find((item) => item?.status === wanted);
  return matched?.version as number | undefined;
}

async function onConfigDiff(domain: string, version?: number) {
  await refreshConfigMigrationDiff(domain, version);
  if (configMigrationDiff.value) {
    openGovernanceDetail({
      auditHint: '配置迁移差异与载荷哈希证据',
      fields: [
        governanceField('配置域', configMigrationDiff.value.domain || domain, { mono: true }),
        governanceField('版本', configMigrationDiff.value.version || 'bootstrap'),
        governanceField('状态', readableStatus(configMigrationDiff.value.status), {
          status: configMigrationDiff.value.status,
        }),
        governanceField('载荷哈希', shortId(configMigrationDiff.value.payload_hash), { mono: true }),
      ],
      record: configMigrationDiff.value,
      subtitle: `${configMigrationDiff.value.domain || domain} v${configMigrationDiff.value.version || 'bootstrap'}`,
      title: '配置差异详情',
    });
  }
}

async function onConfigPropose(domain: string) {
  if (!ensureGovernanceManageAccess()) return;
  const row = configDomainRows.value.find((item) => item.domain === domain);
  const reason = await requestGovernanceActionReason({
    action: `config propose ${domain}`,
    fields: row ? configDomainFields(row) : [governanceField('配置域', domain, { mono: true })],
    impact: '将基于当前配置域生成版本化提案；载荷不在控制台展示，后端保留哈希证据。',
    title: '确认配置提案',
  });
  if (reason === null) return;
  await runAdminAction('config propose', async () => {
    await proposeConfigMigration(domain, reason, project.value, profileKey.value);
    await refreshOverview();
  });
}

async function onConfigDecision(domain: string, action: 'apply' | 'approve', version?: number) {
  if (!version) {
    message.error(`no ${action === 'approve' ? 'proposed' : 'approved'} version`);
    return;
  }
  if (!ensureGovernanceManageAccess()) return;
  const row = configDomainRows.value.find((item) => item.domain === domain);
  const reason = await requestGovernanceActionReason({
    action: `config ${action} ${domain} v${version}`,
    fields: [
      ...(row ? configDomainFields(row) : [governanceField('配置域', domain, { mono: true })]),
      governanceField('目标版本', version),
    ],
    impact: action === 'approve'
      ? '将批准该配置版本；运行时仍需 apply 后生效。'
      : '将应用已批准配置版本并影响治理运行时。',
    title: action === 'approve' ? '确认批准配置版本' : '确认应用配置版本',
  });
  if (reason === null) return;
  await runAdminAction(`config ${action}`, async () => {
    await decideConfigMigration(action, domain, version, reason, project.value, profileKey.value);
    await refreshOverview();
  });
}

async function onConfigRollback(domain: string) {
  if (!ensureGovernanceManageAccess()) return;
  const row = configDomainRows.value.find((item) => item.domain === domain);
  const reason = await requestGovernanceActionReason({
    action: `config rollback ${domain}`,
    fields: row ? configDomainFields(row) : [governanceField('配置域', domain, { mono: true })],
    impact: '将回滚配置域到后端允许的上一安全版本；载荷不在控制台展示。',
    title: '确认配置回滚',
  });
  if (reason === null) return;
  await runAdminAction('config rollback', async () => {
    await rollbackConfigMigration(domain, reason, project.value, profileKey.value);
    await refreshOverview();
  });
}

const lastRolloutRequestId = computed(() =>
  String(ragStatus.value?.rollout?.last_request?.request_id || ''),
);

async function onRagRolloutRequest(knowledgeId?: string) {
  const tenantId = governanceStatus.value?.tenant_id;
  if (!tenantId) {
    message.error('租户 ID 缺失');
    return;
  }
  const selectedKnowledge = knowledgeId
    ? [knowledgeId]
    : knowledgeRegistry.value.map((item) => item.knowledge_id).filter(Boolean);
  if (selectedKnowledge.length === 0) {
    message.error('知识 ID 缺失');
    return;
  }
  if (!ensureGovernanceManageAccess()) return;
  const reason = await requestGovernanceActionReason({
    action: `rag rollout request ${selectedKnowledge.join(',')}`,
    fields: [
      governanceField('知识资产', selectedKnowledge.join(', '), { mono: true }),
      governanceField('租户', tenantId, { mono: true }),
      governanceField('项目', project.value),
      governanceField('Agent 配置', profileKey.value || '项目默认'),
    ],
    impact: '将提交 Secure RAG 灰度申请；生产回答仍受白名单、ACL、no_answer 和熔断门禁限制。',
    title: '确认 RAG 灰度申请',
  });
  if (reason === null) return;
  await runAdminAction('rag rollout request', async () => {
    await requestRagRollout(
      {
        knowledge_ids: selectedKnowledge,
        profile_keys: profileKey.value ? [profileKey.value] : [],
        projects: [project.value],
        reason,
        tenant_ids: [tenantId],
        ticket: 'P1H-1-console',
      },
      project.value,
      profileKey.value,
    );
    await refreshOverview();
  });
}

async function onRagRolloutDecision(action: 'approve' | 'disable' | 'enable' | 'reject' | 'rollback') {
  const requestId = lastRolloutRequestId.value;
  if (['approve', 'enable', 'reject'].includes(action) && !requestId) {
    message.error('rollout request_id missing');
    return;
  }
  if (!ensureGovernanceManageAccess()) return;
  const reason = await requestGovernanceActionReason({
    action: `rag rollout ${action}`,
    fields: [
      governanceField('申请 ID', requestId || '-', { mono: true }),
      governanceField('当前启用', booleanText(ragStatus.value?.rollout?.enabled)),
      governanceField('全局熔断', booleanText(ragStatus.value?.rollout?.global_kill_switch)),
      governanceField('待处理', ragStatus.value?.rollout?.pending_count ?? 0),
    ],
    impact: '将修改 Secure RAG 灰度状态；运行时仍保持 ACL、no_answer、预算和审计门禁。',
    title: '确认 RAG 灰度操作',
  });
  if (reason === null) return;
  await runAdminAction(`rag rollout ${action}`, async () => {
    const payload =
      action === 'disable'
        ? { global_kill_switch: true, reason }
        : (action === 'rollback'
          ? { reason }
          : { request_id: requestId, reason });
    await decideRagRollout(action, payload, project.value, profileKey.value);
    await refreshOverview();
  });
}

async function onKnowledgeToggle(knowledgeId: string, enabled: boolean) {
  if (!ensureGovernanceManageAccess()) return;
  const item = knowledgeRegistryEntries.value.find((entry) => entry.knowledge_id === knowledgeId);
  const reason = await requestGovernanceActionReason({
    action: `knowledge ${enabled ? 'enable' : 'disable'} ${knowledgeId}`,
    fields: item ? registryFields(item) : [governanceField('知识 ID', knowledgeId, { mono: true })],
    impact: enabled
      ? '将启用知识注册表项；实际召回仍受 ACL、项目、Agent 配置和运行时门禁限制。'
      : '将停用知识注册表项，生产 Agent 不应继续使用该知识资产。',
    title: enabled ? '确认启用知识资产' : '确认停用知识资产',
  });
  if (reason === null) return;
  await runAdminAction('knowledge registry update', async () => {
    await updateKnowledgeRegistry(knowledgeId, { enabled }, reason, project.value, profileKey.value);
    await refreshOverview();
  });
}

async function onKnowledgeRollback() {
  if (!ensureGovernanceManageAccess()) return;
  const reason = await requestGovernanceActionReason({
    action: 'knowledge registry rollback',
    fields: [
      governanceField('注册表条目', knowledgeRegistryEntries.value.length),
      governanceField('项目', project.value),
      governanceField('Agent 配置', profileKey.value || '项目默认'),
    ],
    impact: '将回滚知识注册表到后端允许的上一版本；不会在控制台展示知识正文。',
    title: '确认知识注册表回滚',
  });
  if (reason === null) return;
  await runAdminAction('knowledge registry rollback', async () => {
    await rollbackKnowledgeRegistry(reason, project.value, profileKey.value);
    await refreshOverview();
  });
}

async function onBackupRun() {
  if (!ensureGovernanceManageAccess()) return;
  const reason = await requestGovernanceActionReason({
    action: 'backup evidence',
    fields: [
      governanceField('当前项目', project.value),
      governanceField('Agent 配置', profileKey.value || '项目默认'),
      governanceField('密钥包含', booleanText(backupStatus.value?.secret_included)),
    ],
    impact: '将触发运维备份证据生成；密钥和载荷明文不得进入导出结果。',
    title: '确认生成备份证据',
  });
  if (reason === null) return;
  await runAdminAction('backup evidence', async () => {
    await runAdminBackup(reason, project.value, profileKey.value);
    await refreshOps();
    await refreshOverview();
  });
}

async function onRetentionCheckpoint() {
  await runAdminAction('retention checkpoint', async () => {
    await createAdminRetentionCheckpoint(project.value, profileKey.value);
    await refreshOps();
    await refreshOverview();
  });
}

function ensureGovernanceManageAccess() {
  if (canManageGovernance.value) return true;
  message.warning('当前角色只读：无权执行治理动作');
  return false;
}

function settleGovernanceAction(value: null | string) {
  if (governanceActionSettled) return;
  governanceActionSettled = true;
  governanceActionRequest.value?.resolve(value);
}

function resetGovernanceAction() {
  governanceActionRequest.value = null;
  governanceActionReason.value = '';
  governanceActionError.value = '';
}

async function requestGovernanceActionReason(
  input: Omit<GovernanceActionRequest, 'resolve'>,
) {
  return new Promise<null | string>((resolve) => {
    governanceActionSettled = false;
    governanceActionRequest.value = { ...input, resolve };
    governanceActionReason.value = formatActionLabel(input.action);
    governanceActionError.value = '';
    governanceActionModalApi.open();
  });
}

async function submitGovernanceActionReason() {
  const reason = governanceActionReason.value.trim();
  if (!reason) {
    governanceActionError.value = '请填写本次治理动作的原因';
    return;
  }
  governanceActionModalApi.lock();
  try {
    settleGovernanceAction(reason);
    await governanceActionModalApi.close();
  } finally {
    governanceActionModalApi.unlock();
  }
}

async function onAutomationJobAction(
  jobId: string,
  action: 'approve' | 'disable' | 'enable' | 'rollback' | 'run',
) {
  if (!ensureGovernanceManageAccess()) return;
  const job = automationJobs.value.find((item) => item.job_id === jobId);
  const reason = await requestGovernanceActionReason({
    action: `自动化任务 ${formatControlActionLabel(action)}`,
    fields: automationJobFields(job, jobId),
    impact: '将通过受治理自动化管理接口修改任务状态，并写入后端审计链路。',
    title: '确认自动化任务操作',
  });
  if (reason === null) return;
  await runAdminAction(`自动化任务 ${action}`, async () => {
    await decideAutomationJob(jobId, action, reason, project.value, profileKey.value, {
      expectedVersion: Number(job?.version || 0) || undefined,
    });
    await refreshAutomation();
    await refreshOverview();
  });
}

async function onAutomationWebhookAction(
  mappingId: string,
  action: 'approve' | 'disable' | 'enable',
) {
  if (!ensureGovernanceManageAccess()) return;
  const hook = automationWebhooks.value.find((item) => item.mapping_id === mappingId);
  const reason = await requestGovernanceActionReason({
    action: `Webhook 映射 ${formatControlActionLabel(action)}`,
    fields: automationWebhookFields(hook, mappingId),
    impact: '将修改 Webhook 映射治理状态；SecretRef 只展示引用和脱敏预览，不读取明文。',
    title: '确认 Webhook 映射操作',
  });
  if (reason === null) return;
  await runAdminAction(`Webhook 映射 ${action}`, async () => {
    await decideAutomationWebhook(mappingId, action, reason, project.value, profileKey.value, {
      expectedVersion: Number(hook?.version || 0) || undefined,
    });
    await refreshAutomation();
    await refreshOverview();
  });
}

async function onImChannelAction(
  channelId: string,
  action: 'approve' | 'disable' | 'enable' | 'rollback',
) {
  if (!ensureGovernanceManageAccess()) return;
  const channel = imChannels.value.find((item) => item.channel_id === channelId);
  const reason = await requestGovernanceActionReason({
    action: `IM 通道 ${formatControlActionLabel(action)}`,
    fields: imChannelFields(channel, channelId),
    impact: '将修改企业 IM 通道治理状态；默认保持 fail-close、SecretRef 和熔断约束。',
    title: '确认 IM 通道操作',
  });
  if (reason === null) return;
  await runAdminAction(`IM 通道 ${action}`, async () => {
    await decideImChannel(channelId, action, reason, project.value, profileKey.value, {
      expectedVersion: Number(channel?.version || 0) || undefined,
    });
    await refreshEnterpriseIm();
    await refreshOverview();
  });
}

async function onImBindingAction(
  bindingId: string,
  action: 'approve' | 'disable',
) {
  if (!ensureGovernanceManageAccess()) return;
  const binding = imBindings.value.find((item) => item.binding_id === bindingId);
  const reason = await requestGovernanceActionReason({
    action: `IM 身份绑定 ${formatControlActionLabel(action)}`,
    fields: imBindingFields(binding, bindingId),
    impact: '将修改 IM 身份绑定状态；审批界面只显示服务商脱敏预览、哈希和 Yudao 身份摘要。',
    title: '确认 IM 身份绑定操作',
  });
  if (reason === null) return;
  await runAdminAction(`IM 绑定 ${action}`, async () => {
    await decideImBinding(bindingId, action, reason, project.value, profileKey.value, {
      expectedVersion: Number(binding?.version || 0) || undefined,
    });
    await refreshEnterpriseIm();
    await refreshOverview();
  });
}

async function onAutomationKillSwitch(enabled: boolean) {
  if (!ensureGovernanceManageAccess()) return;
  const reason = await requestGovernanceActionReason({
    action: `自动化熔断 ${enabled ? '开启' : '解除'}`,
    fields: [
      governanceField('当前熔断', booleanText(automationStatus.value?.global_kill_switch)),
      governanceField('目标熔断', enabled ? '开启全部熔断' : '解除全部熔断'),
      governanceField('调度器', booleanText(automationStatus.value?.scheduler_enabled)),
      governanceField('Webhook', booleanText(automationStatus.value?.webhook_enabled)),
    ],
    impact: enabled
      ? '将阻断受治理自动化入口，不再触发新的任务执行。'
      : '将解除全局熔断，已启用的受治理任务和映射可继续工作。',
    title: '确认自动化熔断操作',
  });
  if (reason === null) return;
  await runAdminAction('自动化熔断', async () => {
    await setAutomationKillSwitch(enabled, reason, project.value, profileKey.value);
    await refreshAutomation();
    await refreshOverview();
  });
}

async function onAutomationFireDue() {
  if (!ensureGovernanceManageAccess()) return;
  const reason = await requestGovernanceActionReason({
    action: '触发到期任务',
    fields: [
      governanceField('任务数量', automationJobs.value.length),
      governanceField('调度器', booleanText(automationStatus.value?.scheduler_enabled)),
      governanceField('熔断开关', booleanText(automationStatus.value?.global_kill_switch)),
    ],
    impact: '将请求调度器扫描到期任务；HTTP 回调内不会运行 Agent turn，执行仍走异步队列。',
    title: '确认触发到期任务',
  });
  if (reason === null) return;
  await runAdminAction('触发到期任务', async () => {
    await runAutomationFireDue(reason);
    await refreshOverview();
  });
}

const views = CONTROL_VIEWS;
const viewSections = CONTROL_SECTIONS;
const validViews = new Set(views.map((item) => item.key));
const activeView = ref<ControlView>('overview');
const viewMeta = CONTROL_VIEW_META;

const errorEntries = computed(() => Object.entries(errors.value));
const activeViewMeta = computed(() => viewMeta[activeView.value]);
const activeSection = computed(() => controlSectionForView(activeView.value));
const navigationSections = computed(() =>
  viewSections.map((section) => ({
    ...section,
    items: section.views
      .map((view) => controlViewNavItem(view))
      .filter((item): item is ControlViewNav => !!item),
  })),
);
const activeListAudits = computed(() => controlListAuditsForView(activeView.value));
const activeListAuditTexts = computed(() =>
  activeListAudits.value.map((item) => ({
    id: item.id,
    label: item.label,
    text: controlListWindowText(item.id),
  })),
);
function refreshScopesForView(view: ControlView) {
  if (view === 'approvals') return ['approvals'];
  if (view === 'automation') return ['automation'];
  if (view === 'im') return ['enterpriseIm'];
  if (view === 'memory') return ['memory', 'memoryReview'];
  if (view === 'runs') return ['runExplorer', 'runTrace', 'runEvidence', 'conversationTrace', 'conversationEvidence'];
  if (view === 'skills') return ['skillProposals'];
  return [view];
}

const activeViewRefreshing = computed(() =>
  refreshScopesForView(activeView.value).some((scope) => refreshingScopes.value[scope]),
);
const lastRefreshedAt = ref('');
const lastRefreshedText = computed(() =>
  lastRefreshedAt.value ? fmtTime(lastRefreshedAt.value) : '尚未刷新',
);
const projectQueryText = computed(() => `project=${project.value}`);
const visibleApprovals = computed(() =>
  approvalStatusFilter.value
    ? approvals.value.filter((item) => item.status === approvalStatusFilter.value)
    : approvals.value,
);
const currentUserRoles = computed(() => userStore.userRoles || []);
const canManageApprovals = computed(() =>
  currentUserRoles.value.some((role) => ['admin', 'super_admin'].includes(String(role).toLowerCase())),
);
const canManageGovernance = canManageApprovals;
const approvalRoleSourceConclusion = computed(() => {
  const roles = currentUserRoles.value.length > 0 ? currentUserRoles.value.join(', ') : '未返回角色';
  return `Yudao access token -> 前端 userRoles: ${roles}`;
});
const approvalDecisionTitle = computed(() =>
  approvalDecision.value === 'approve' ? '批准审批请求' : '拒绝审批请求',
);
const readyDependencies = computed(() =>
  Object.entries(ready.value?.dependencies ?? {}),
);
const toolRiskEntries = computed(() => Object.entries(toolRiskSummary.value));
const mcpStatusEntries = computed(() => Object.entries(mcpStatusSummary.value));
const packageStatusEntries = computed(() =>
  Object.entries(packageStatusSummary.value),
);
const skillStatusEntries = computed(() =>
  Object.entries(skillStatusSummary.value),
);
const ragProviderEntries = computed(() => ragStatus.value?.providers ?? []);
const ragKnowledgeEntries = computed(() => ragStatus.value?.knowledge ?? []);
const knowledgeRegistryEntries = computed(() => knowledgeRegistry.value ?? []);
const knowledgeRegistrySummaryEntries = computed(() =>
  Object.entries(knowledgeRegistrySummary.value ?? {}),
);
const ragRuntimeEntries = computed(() =>
  Object.entries(ragStatus.value?.runtime ?? {}),
);
const ragHardGateEntries = computed(() =>
  Object.entries(ragStatus.value?.hard_gates ?? {}),
);
const ragEvalGateSummaryEntries = computed(() =>
  Object.entries(ragStatus.value?.eval_gate?.summary ?? {}),
);
const ragEvalGateMetricEntries = computed(() =>
  Object.entries(ragStatus.value?.eval_gate?.data?.[0]?.metrics ?? {}),
);
const ragEvalGateFailedEntries = computed(
  () => ragStatus.value?.eval_gate?.data?.[0]?.failed_gates ?? [],
);
const ragOnlineMetricEntries = computed(() =>
  Object.entries(ragStatus.value?.online_metrics?.metrics ?? {}),
);
const ragOnlineRateEntries = computed(() =>
  Object.entries(ragStatus.value?.online_metrics?.rates ?? {}),
);
const ragEvalCaseProposalEntries = computed(
  () => ragStatus.value?.online_metrics?.eval_case_proposals ?? [],
);
const ragOpsSummaryEntries = computed(() =>
  Object.entries(ragStatus.value?.ops?.summary ?? {}),
);
const ragOpsDatasetEntries = computed(
  () => ragStatus.value?.ops?.datasets ?? [],
);
const ragOpsIndexJobEntries = computed(
  () => ragStatus.value?.ops?.index_jobs ?? [],
);
const ragRolloutScopeEntries = computed(() =>
  Object.entries(ragStatus.value?.rollout?.active_scope ?? {}),
);
const ragRolloutRequirementEntries = computed(() =>
  Object.entries(ragStatus.value?.rollout?.requirements ?? {}),
);
const configMigrationSummaryEntries = computed<Array<[string, any]>>(() =>
  Object.entries(ragStatus.value?.config_migration?.summary ?? {}),
);
const configMigrationDomainEntries = computed<Array<[string, Record<string, any>]>>(() =>
  Object.entries(ragStatus.value?.config_migration?.domains ?? {}) as Array<[string, Record<string, any>]>,
);
const configDomainRows = computed<ConfigDomainRow[]>(() =>
  configMigrationDomainEntries.value.map(([domain, status]) => ({
    active_version: status.active_version,
    approved_count: status.approved_count,
    bootstrap_fallback: status.bootstrap_fallback,
    domain,
    file_diff_count: status.file_vs_active_diff?.count,
    latest_version: status.latest_version,
    proposed_count: status.proposed_count,
    schema_version: status.schema_version,
    status,
    version_count: status.version_count,
  })),
);
const observabilitySummary = computed<Record<string, any>>(
  () => governanceStatus.value?.observability?.summary ?? {},
);
const observabilityFamilyEntries = computed(() =>
  Object.entries(observabilitySummary.value.family_counts ?? {}),
);
const observabilityRagEntries = computed(() =>
  Object.entries(observabilitySummary.value.rag_metrics ?? {}),
);
const sandboxSummary = computed<Record<string, any>>(
  () => governanceStatus.value?.sandbox ?? {},
);
const sandboxToolEntries = computed(() =>
  Object.entries(sandboxSummary.value.tools ?? {}),
);
const sandboxNetworkEntries = computed(() =>
  Object.entries(sandboxSummary.value.network ?? {}),
);
const httpOauthMcpBeta = computed<Record<string, any>>(
  () => governanceStatus.value?.http_oauth_mcp_beta ?? {},
);
const httpOauthMcpBetaSummaryEntries = computed(() =>
  Object.entries(httpOauthMcpBeta.value.summary ?? {}),
);
const skillSupplyChainSummary = computed<Record<string, any>>(
  () => governanceStatus.value?.skill_supply_chain ?? {},
);
const skillSupplyChainEntries = computed(() =>
  Object.entries(skillSupplyChainSummary.value).filter(
    ([, value]) => typeof value !== 'object',
  ),
);
const skillProposalSummaryEntries = computed(() =>
  Object.entries(skillProposalSummary.value ?? {}),
);
const memoryGovernance = computed<Record<string, any>>(
  () => governanceStatus.value?.memory_governance ?? {},
);
const memoryGovernanceSummary = computed<Record<string, any>>(
  () => memoryGovernance.value.summary ?? {},
);
const memoryPolicy = computed<Record<string, any>>(
  () => memoryGovernance.value.policy ?? {},
);
const p1CloseReadiness = computed<Record<string, any>>(
  () => governanceStatus.value?.p1_close ?? {},
);
const p1CloseGateEntries = computed(() =>
  Object.entries(p1CloseReadiness.value.gates ?? {}).slice(0, 8),
);
const p1CloseFailedGates = computed<string[]>(
  () => p1CloseReadiness.value.failed_gates ?? [],
);
const evidenceFamilyEntries = computed(() =>
  Object.entries(evidenceExport.value?.summary?.family_counts ?? {}),
);
const memoryReviewSummaryEntries = computed(() =>
  Object.entries(memoryReviewSummary.value ?? {}),
);
const runSummaryEntries = computed(() =>
  Object.entries(runSummary.value ?? {}),
);
const doctorSummaryEntries = computed(() =>
  Object.entries(doctorStatus.value?.summary ?? {}),
);
const doctorFindings = computed(() => doctorStatus.value?.findings ?? []);
const usageSummaryEntries = computed(() =>
  Object.entries(usageLedger.value?.summary ?? {}),
);
const backupIntegrityChecks = computed(
  () => backupStatus.value?.integrity?.checks ?? [],
);
const retentionLatest = computed(
  () => retentionCheckpoint.value?.latest_checkpoint ?? null,
);
const budgetEventRows = computed<KeyValueRow[]>(() =>
  Object.entries(budgetStatus.value?.events ?? {}).map(([key, value]) => ({
    category: 'budget_event',
    key,
    value,
  })),
);
const budgetLimitRows = computed<KeyValueRow[]>(() =>
  budgetLimitEntries.value.map(([key, value]) => ({
    category: 'budget_limit',
    key,
    value,
  })),
);
const opsIntegrityRows = computed<Record<string, any>[]>(() =>
  backupIntegrityChecks.value.map((item) => ({
    ...item,
    category: 'backup_integrity',
  })),
);
const configDiffEntries = computed(() =>
  Object.entries(configMigrationDiff.value?.diff ?? {}),
);
const automationJobs = computed(() => automationStatus.value?.jobs ?? []);
const automationWebhooks = computed(() => automationStatus.value?.webhooks ?? []);
const automationRuns = computed(() => automationStatus.value?.recent_runs ?? []);
function matchesQuery(item: unknown, query: string) {
  const normalizedQuery = query.trim().toLowerCase();
  if (!normalizedQuery) return true;
  try {
    return JSON.stringify(item).toLowerCase().includes(normalizedQuery);
  } catch {
    return String(item).toLowerCase().includes(normalizedQuery);
  }
}

function matchesStatus(status: unknown, filter: string) {
  return !filter || String(status || '').toLowerCase() === filter;
}

const visibleAutomationJobs = computed(() =>
  automationJobs.value.filter(
    (job) =>
      matchesStatus(job.status, automationJobStatusFilter.value) &&
      matchesQuery(job, automationSearch.value),
  ),
);
const visibleAutomationWebhooks = computed(() =>
  automationWebhooks.value.filter(
    (hook) =>
      matchesStatus(hook.status, automationWebhookStatusFilter.value) &&
      matchesQuery(hook, automationSearch.value),
  ),
);
const visibleAutomationRuns = computed(() =>
  automationRuns.value.filter(
    (run) =>
      matchesStatus(run.status, automationRunStatusFilter.value) &&
      matchesQuery(run, automationSearch.value),
  ),
);
const automationJobStatusEntries = computed(() =>
  Object.entries(automationSummary.value?.job_statuses ?? {}),
);
const automationWebhookStatusEntries = computed(() =>
  Object.entries(automationSummary.value?.webhook_statuses ?? {}),
);
const automationHardRuleEntries = computed(() =>
  Object.entries(automationStatus.value?.hard_rules ?? {}),
);
const imChannels = computed(() => enterpriseImStatus.value?.channels ?? []);
const imBindings = computed(() => enterpriseImStatus.value?.bindings ?? []);
const imEvents = computed(() => enterpriseImStatus.value?.events ?? []);
const imDispatchQueue = computed(() => enterpriseImStatus.value?.dispatch_queue ?? []);
const imReceipts = computed(() => enterpriseImStatus.value?.delivery_receipts ?? []);
const visibleImChannels = computed(() =>
  imChannels.value.filter(
    (channel) =>
      matchesStatus(channel.status, imChannelStatusFilter.value) &&
      matchesQuery(channel, imSearch.value),
  ),
);
const visibleImBindings = computed(() =>
  imBindings.value.filter(
    (binding) =>
      matchesStatus(binding.status, imBindingStatusFilter.value) &&
      matchesQuery(binding, imSearch.value),
  ),
);
const visibleImEvents = computed(() =>
  imEvents.value.filter(
    (event) =>
      (!imEventStatusFilter.value ||
        [event.ingress_status, event.dispatch_status].some((status) =>
          matchesStatus(status, imEventStatusFilter.value),
        )) &&
      matchesQuery(event, imSearch.value),
  ),
);
const visibleImDispatchQueue = computed(() =>
  imDispatchQueue.value.filter(
    (item) =>
      matchesStatus(item.status, imQueueStatusFilter.value) &&
      matchesQuery(item, imSearch.value),
  ),
);
const visibleImReceipts = computed(() =>
  imReceipts.value.filter(
    (receipt) =>
      matchesStatus(receipt.status, imReceiptStatusFilter.value) &&
      matchesQuery(receipt, imSearch.value),
  ),
);
const imHardRuleEntries = computed(() =>
  Object.entries(enterpriseImStatus.value?.hard_rules ?? {}),
);
const imChannelStatusEntries = computed(() =>
  Object.entries(enterpriseImSummary.value?.channel_statuses ?? {}),
);
const imBindingStatusEntries = computed(() =>
  Object.entries(enterpriseImSummary.value?.binding_statuses ?? {}),
);
const visibleProfiles = computed(() =>
  availableProfiles.value.filter((item) =>
    matchesQuery(item, profileSearch.value),
  ),
);
const toolMcpServerOptions = computed(() =>
  [...new Set(toolCatalog.value.map((item) => item.mcp_server).filter(Boolean))].sort(),
);
const toolSourceOptions = computed(() =>
  [...new Set(toolCatalog.value.map((item) => item.source).filter(Boolean))].sort(),
);
const visibleTools = computed(() =>
  toolCatalog.value.filter(
    (tool) =>
      matchesQuery(tool, assetSearch.value) &&
      matchesStatus(tool.risk_level, toolRiskFilter.value) &&
      matchesStatus(tool.source, toolSourceFilter.value) &&
      (!toolApprovalFilter.value ||
        (toolApprovalFilter.value === 'required'
          ? tool.requires_approval === true
          : tool.requires_approval !== true)) &&
      (!toolMcpServerFilter.value || tool.mcp_server === toolMcpServerFilter.value),
  ),
);
const visibleMcpServers = computed(() =>
  filteredMcpServers.value.filter(
    (server) =>
      matchesQuery(server, mcpSearch.value) &&
      matchesStatus(server.transport || 'stdio', mcpTransportFilter.value) &&
      matchesStatus(server.health?.status, mcpStatusFilter.value),
  ),
);
const visibleMcpTools = computed(() =>
  adminMcpTools.value.filter(
    (tool) =>
      matchesQuery(tool, mcpSearch.value) &&
      matchesStatus(tool.risk_level, mcpToolRiskFilter.value),
  ),
);
const visibleSkillProposals = computed(() =>
  skillProposals.value.filter(
    (proposal) =>
      matchesStatus(proposal.status, proposalStatusFilter.value) &&
      matchesQuery(proposal, skillSearch.value),
  ),
);
const visibleExtensionPackages = computed(() =>
  extensionPackages.value.filter(
    (pkg) =>
      matchesStatus(pkg.status || (pkg.enabled === false ? 'disabled' : 'enabled'), packageStatusFilter.value) &&
      matchesQuery(pkg, skillSearch.value),
  ),
);
const visibleSkills = computed(() =>
  skillCatalog.value.filter(
    (skill) =>
      matchesStatus(skill.enabled === false ? 'disabled' : 'enabled', skillStatusFilter.value) &&
      matchesQuery(skill, skillSearch.value),
  ),
);
const visibleMemoryReview = computed(() =>
  memoryReview.value.filter(
    (memory) =>
      matchesStatus(memory.status || 'pending_review', memoryReviewStatusFilter.value) &&
      matchesQuery(memory, memorySearchQuery.value),
  ),
);
const visibleMemories = computed(() =>
  memories.value.filter(
    (memory) =>
      matchesStatus(memory.status || 'approved', memoryStatusFilter.value) &&
      matchesQuery(memory, memorySearchQuery.value),
  ),
);
const visibleSecrets = computed(() =>
  secretStatus.value.filter(
    (secret) =>
      (!secretPresentFilter.value ||
        (secretPresentFilter.value === 'present' ? secret.present === true : secret.present !== true)) &&
      matchesQuery(secret, knowledgeSearch.value),
  ),
);
const visibleRagProviders = computed(() =>
  ragProviderEntries.value.filter(
    (provider) =>
      matchesStatus(provider.state, ragProviderStateFilter.value) &&
      matchesQuery(provider, knowledgeSearch.value),
  ),
);
const visibleKnowledgeRegistry = computed(() =>
  knowledgeRegistryEntries.value.filter(
    (item) =>
      matchesStatus(item.rollout_status || item.lifecycle_status, ragRegistryStatusFilter.value) &&
      matchesQuery(item, knowledgeSearch.value),
  ),
);
const visibleRagKnowledge = computed(() =>
  ragKnowledgeEntries.value.filter(
    (item) =>
      matchesStatus(item.status, ragKnowledgeStatusFilter.value) &&
      matchesQuery(item, knowledgeSearch.value),
  ),
);
const visibleConfigDomains = computed(() =>
  configDomainRows.value.filter((row) => matchesQuery(row, configSearch.value)),
);
const visibleOpsIntegrityRows = computed(() =>
  opsIntegrityRows.value.filter((row) => matchesQuery(row, opsSearch.value)),
);
const visibleDoctorFindings = computed(() =>
  doctorFindings.value.filter(
    (finding) =>
      matchesStatus(finding.severity, doctorSeverityFilter.value) &&
      matchesQuery(finding, opsSearch.value),
  ),
);
const visibleRunSummaries = computed(() =>
  runSummaries.value.filter(
    (run) =>
      matchesStatus(run.status, runStatusFilter.value) &&
      matchesQuery(run, runFilterRunId.value) &&
      matchesQuery(run, runFilterUser.value) &&
      matchesQuery(run, runFilterEventType.value),
  ),
);
const traceEventTypeOptions = computed(() =>
  [...new Set(traceEvents.value.map((event) => event.event_type).filter(Boolean))].sort(),
);
const visibleRunTraceEvents = computed(() =>
  visibleTraceEvents.value.filter(
    (event) =>
      matchesStatus(event.event_type, traceEventTypeFilter.value) &&
      matchesQuery(event, runFilterEventType.value),
  ),
);
const cockpitPendingApprovalCount = computed(() =>
  recordCount(approvalSummary.value, ['pending', 'pending_review']) ||
  approvals.value.filter((item) => item.status === 'pending').length,
);
const cockpitFailedRunCount = computed(() =>
  recordCount(runSummary.value, ['error', 'failed']) ||
  runSummaries.value.filter((item) =>
    ['error', 'failed'].includes(String((item as { status?: string }).status || '').toLowerCase()),
  ).length,
);
const cockpitSecretMissingCount = computed(() =>
  entriesCount(secretSummaryEntries.value, ['missing', 'unresolved']),
);
const cockpitImQueueCount = computed(() =>
  Number(enterpriseImSummary.value?.dispatch_queue ?? imDispatchQueue.value.length ?? 0),
);
const cockpitAutomationRunCount = computed(() =>
  Number(automationSummary.value?.runs ?? automationRuns.value.length ?? 0),
);
const overviewGate = computed(() => overviewTruthGate(overviewTruthState.value));
const cockpitTodoItems = computed(() => {
  const items = [
    {
      label: '待审批',
      value: cockpitPendingApprovalCount.value as number | string,
      view: 'approvals' as ControlView,
      tone: cockpitPendingApprovalCount.value > 0 ? 'warning' : 'ok',
    },
    {
      label: '技能提案',
      value: (recordCount(skillProposalSummary.value, ['pending', 'proposed']) || skillProposals.value.length) as number | string,
      view: 'skills' as ControlView,
      tone: skillProposals.value.length > 0 ? 'warning' : 'ok',
    },
    {
      label: '记忆审查',
      value: (recordCount(memoryReviewSummary.value, ['pending', 'proposed']) || memoryReview.value.length) as number | string,
      view: 'memory' as ControlView,
      tone: memoryReview.value.length > 0 ? 'warning' : 'ok',
    },
    {
      label: 'IM 绑定',
      value: recordCount(enterpriseImSummary.value?.binding_statuses, ['pending', 'proposed']) as number | string,
      view: 'im' as ControlView,
      tone: recordCount(enterpriseImSummary.value?.binding_statuses, ['pending', 'proposed']) > 0 ? 'warning' : 'ok',
    },
  ];
  // truth state 未就绪时,计数不可信:显示占位并降级为 unknown 色调
  if (!overviewGate.value.blocked) return items;
  return items.map((item) => ({ ...item, tone: 'unknown', value: '—' }));
});
const cockpitRiskItems = computed(() => {
  const items: Array<{ detail: string; label: string; tone: string; view: ControlView }> = [];
  if (health.value?.ok === false) {
    items.push({ label: '网关异常', detail: 'VangoAgent 后端健康检查未通过', tone: 'bad', view: 'doctor' });
  }
  if (ready.value?.ok === false) {
    items.push({ label: '上线就绪阻断', detail: '依赖就绪检查未通过', tone: 'bad', view: 'doctor' });
  }
  if (cockpitSecretMissingCount.value > 0) {
    items.push({ label: 'SecretRef 缺失', detail: `${cockpitSecretMissingCount.value} 个密钥引用未解析`, tone: 'bad', view: 'secrets' });
  }
  if (cockpitFailedRunCount.value > 0) {
    items.push({ label: '运行异常', detail: `${cockpitFailedRunCount.value} 条运行失败或异常`, tone: 'bad', view: 'runs' });
  }
  if (cockpitPendingApprovalCount.value > 0) {
    items.push({ label: '审批待办', detail: `${cockpitPendingApprovalCount.value} 个高风险写路径待处理`, tone: 'warning', view: 'approvals' });
  }
  if (recordCount(enterpriseImSummary.value?.channel_statuses, ['disabled', 'failed']) > 0) {
    items.push({ label: 'IM 通道未就绪', detail: '企业 IM 通道存在停用或失败状态', tone: 'warning', view: 'im' });
  }
  if (overviewGate.value.blocked) {
    // 数据未就绪时不得给出"无风险"绿色结论;已发现的风险仍如实保留
    items.push({
      label: overviewGate.value.label,
      detail: overviewGate.value.detail,
      tone: overviewGate.value.tone,
      view: 'overview',
    });
    return items;
  }
  return items.length > 0
    ? items
    : [{ label: '未发现阻断风险', detail: '当前摘要未返回高优先级异常', tone: 'ok', view: 'overview' as ControlView }];
});
const cockpitKpis = computed(() => {
  const gate = overviewGate.value;
  return [
    {
      label: '最高风险',
      value: cockpitRiskItems.value[0]?.label ?? '未知',
      detail: cockpitRiskItems.value[0]?.detail ?? '-',
      icon: 'lucide:triangle-alert',
      tone: cockpitRiskItems.value[0]?.tone ?? 'unknown',
      view: cockpitRiskItems.value[0]?.view ?? 'overview',
    },
    {
      label: '待办数',
      value: gate.blocked
        ? '—'
        : cockpitTodoItems.value.reduce((total, item) => total + Number(item.value || 0), 0),
      detail: gate.blocked ? gate.detail : '审批、技能、记忆和 IM 绑定',
      icon: 'lucide:list-checks',
      tone: gate.blocked
        ? 'unknown'
        : (cockpitTodoItems.value.some((item) => Number(item.value || 0) > 0)
          ? 'warning'
          : 'ok'),
      view: 'approvals' as ControlView,
    },
    {
      label: '运行异常',
      value: gate.blocked ? '—' : cockpitFailedRunCount.value,
      detail: gate.blocked ? gate.detail : '来自 RunTrace 最近摘要',
      icon: 'lucide:activity',
      tone: gate.blocked ? 'unknown' : (cockpitFailedRunCount.value > 0 ? 'bad' : 'ok'),
      view: 'runs' as ControlView,
    },
    {
      label: 'IM 队列',
      value: gate.blocked ? '—' : cockpitImQueueCount.value,
      detail: gate.blocked ? gate.detail : '异步 dispatch 当前摘要',
      icon: 'lucide:message-square',
      tone: gate.blocked ? 'unknown' : (cockpitImQueueCount.value > 0 ? 'info' : 'ok'),
      view: 'im' as ControlView,
    },
  ];
});
const cockpitAnomalyItems = computed(() => [
  {
    label: '失败运行',
    value: cockpitFailedRunCount.value,
    detail: '需要进入 RunTrace 查看事件和证据',
    view: 'runs' as ControlView,
  },
  {
    label: '自动化运行',
    value: cockpitAutomationRunCount.value,
    detail: '最近任务运行与回执摘要',
    view: 'automation' as ControlView,
  },
  {
    label: '自诊断发现',
    value: doctorFindings.value.length,
    detail: '自诊断发现项',
    view: 'doctor' as ControlView,
  },
]);
const cockpitAssetHealth = computed(() => [
  { label: 'MCP', value: filteredMcpServers.value.length, status: mcpStatusEntries.value.length > 0 ? '已返回' : '未知', view: 'mcp' as ControlView },
  { label: '技能', value: skillCatalog.value.length + extensionPackages.value.length, status: skillStatusEntries.value.length > 0 ? '已返回' : '未知', view: 'skills' as ControlView },
  { label: 'Secure RAG', value: ragKnowledgeEntries.value.length || knowledgeRegistryEntries.value.length, status: String(ragStatus.value?.runtime?.status || '未知'), view: 'rag' as ControlView },
  { label: '记忆', value: memories.value.length, status: memoryReview.value.length > 0 ? '待审查' : '可见', view: 'memory' as ControlView },
  { label: '企业 IM', value: imChannels.value.length, status: imChannelStatusEntries.value.length > 0 ? '已返回' : '未知', view: 'im' as ControlView },
  { label: '自动化', value: automationJobs.value.length, status: automationJobStatusEntries.value.length > 0 ? '已返回' : '未知', view: 'automation' as ControlView },
]);

const modelRegistryLabel = computed(() => {
  const registry = health.value?.model_registry;
  if (!registry) return '未返回';
  if (typeof registry === 'object') {
    const keys = Object.keys(registry as Record<string, unknown>);
    return keys.length > 0 ? keys.join(', ') : '已配置';
  }
  return String(registry);
});

const approvalGridColumns: VxeTableGridOptions<ApprovalRecord>['columns'] = [
  {
    field: 'tool_name',
    title: '工具',
    minWidth: 180,
  },
  {
    field: 'status',
    title: '状态',
    width: 110,
    slots: { default: 'approvalStatus' },
  },
  {
    field: 'approval_id',
    title: '审批 ID',
    minWidth: 170,
    formatter: ({ row }) => shortId(row.approval_id),
  },
  {
    field: 'maker_user_id',
    title: '请求人',
    minWidth: 140,
    formatter: ({ row }) => row.maker_user_id || row.user_id || '-',
  },
  {
    field: 'run_id',
    title: '运行',
    width: 120,
    formatter: ({ cellValue }) => shortId(cellValue),
  },
  {
    field: 'updated_at',
    title: '更新时间',
    minWidth: 170,
    formatter: ({ cellValue }) => fmtTime(cellValue),
  },
  {
    field: 'preview',
    title: '预览',
    minWidth: 260,
    slots: { default: 'approvalPreview' },
  },
  {
    title: '操作',
    width: 250,
    fixed: 'right',
    slots: { default: 'actions' },
  },
];

const profileGridColumns: VxeTableGridOptions<AgentProfile>['columns'] = [
  { field: 'name', title: 'Agent 配置', minWidth: 180, sortable: true },
  { field: 'key', title: '配置标识', minWidth: 130, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'project_code', title: '项目', width: 110, sortable: true },
  { field: 'default_model', title: '默认模型', minWidth: 150, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'default_skill', title: '默认技能', minWidth: 150, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'available_tool_names', title: '工具 / 技能', minWidth: 150, slots: { default: 'profileScope' } },
  { field: 'source', title: '来源', width: 110, formatter: ({ cellValue }) => readableSource(cellValue) },
  { title: '操作', width: 180, fixed: 'right', slots: { default: 'actions' } },
];

const toolGridColumns: VxeTableGridOptions<ToolCatalogEntry>['columns'] = [
  { field: 'display_name', title: '工具', minWidth: 190, sortable: true, formatter: ({ row }) => row.display_name || row.tool_name },
  { field: 'risk_level', title: '风险', width: 110, sortable: true, slots: { default: 'risk' } },
  { field: 'requires_approval', title: '审批', width: 100, sortable: true, slots: { default: 'approval' } },
  { field: 'source', title: '来源', width: 110, sortable: true, formatter: ({ cellValue }) => readableSource(cellValue) },
  { field: 'surface', title: '入口', width: 110, sortable: true, formatter: ({ cellValue }) => readableSurface(cellValue) },
  { field: 'mcp_server', title: 'MCP 服务', minWidth: 140, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'required_permission', title: '权限码', minWidth: 220, formatter: ({ row }) => toolPermissionText(row) },
  { field: 'sandbox_profile', title: '沙箱 / 网络', minWidth: 190, slots: { default: 'sandbox' } },
  { title: '操作', width: 210, fixed: 'right', slots: { default: 'actions' } },
];

const mcpServerGridColumns: VxeTableGridOptions<McpServerStatus>['columns'] = [
  { field: 'name', title: 'MCP 服务', minWidth: 180, sortable: true, formatter: ({ row }) => row.display_name || row.name },
  { field: 'health.status', title: '健康', width: 110, sortable: true, slots: { default: 'status' } },
  { field: 'transport', title: '连接方式', width: 120, sortable: true, formatter: ({ cellValue }) => cellValue || 'stdio' },
  { field: 'enabled', title: '启用', width: 90, sortable: true, formatter: ({ cellValue }) => booleanText(cellValue) },
  { field: 'beta_enabled', title: '灰度', width: 90, sortable: true, formatter: ({ cellValue }) => booleanText(cellValue) },
  { field: 'runtime', title: '运行时', minWidth: 220, slots: { default: 'runtime' } },
  { field: 'health.tool_count', title: '工具数', width: 90, formatter: ({ row }) => scalarStatus(row.health?.tool_count) },
  { title: '操作', width: 260, fixed: 'right', slots: { default: 'actions' } },
];

const mcpToolGridColumns: VxeTableGridOptions<ToolCatalogEntry>['columns'] = [
  { field: 'display_name', title: 'MCP 工具', minWidth: 190, formatter: ({ row }) => row.display_name || row.mcp_tool || row.tool_name },
  { field: 'enabled', title: '状态', width: 100, sortable: true, slots: { default: 'status' } },
  { field: 'risk_level', title: '风险', width: 110, sortable: true, slots: { default: 'risk' } },
  { field: 'mcp_server', title: '服务', minWidth: 140, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'requires_approval', title: '审批', width: 100, sortable: true, slots: { default: 'approval' } },
  { field: 'side_effect', title: '副作用', minWidth: 120, formatter: ({ cellValue }) => readableSideEffect(cellValue) },
  { field: 'sandbox_profile', title: '沙箱 / 网络', minWidth: 190, slots: { default: 'sandbox' } },
  { title: '操作', width: 170, fixed: 'right', slots: { default: 'actions' } },
];

const skillProposalGridColumns: VxeTableGridOptions<SkillProposalRecord>['columns'] = [
  { field: 'skill_name', title: '技能提案', minWidth: 190, formatter: ({ row }) => row.skill_name || row.filename || row.proposal_id },
  { field: 'status', title: '状态', width: 120, sortable: true, slots: { default: 'status' } },
  { field: 'proposal_id', title: '提案 ID', minWidth: 150, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'sha256', title: 'sha256', minWidth: 120, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'requested_by', title: '申请人', minWidth: 130, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'scan', title: '扫描摘要', minWidth: 220, slots: { default: 'scan' } },
  { title: '操作', width: 320, fixed: 'right', slots: { default: 'actions' } },
];

const packageGridColumns: VxeTableGridOptions<ExtensionPackageEntry>['columns'] = [
  { field: 'display_name', title: '扩展包', minWidth: 190, sortable: true, formatter: ({ row }) => row.display_name || row.id },
  { field: 'status', title: '状态', width: 110, sortable: true, slots: { default: 'status' } },
  { field: 'version', title: '版本', width: 110, formatter: ({ cellValue }) => cellValue || '0.1.0' },
  { field: 'risk_level', title: '风险', width: 110, sortable: true, slots: { default: 'risk' } },
  { field: 'signature', title: '签名', minWidth: 120, formatter: ({ row }) => readableStatus(row.signature?.status || 'unsigned') },
  { field: 'skills', title: '技能 / 工具', minWidth: 140, slots: { default: 'packageScope' } },
  { title: '操作', width: 160, fixed: 'right', slots: { default: 'actions' } },
];

const skillGridColumns: VxeTableGridOptions<SkillCatalogEntry>['columns'] = [
  { field: 'display_name', title: '技能', minWidth: 190, sortable: true, formatter: ({ row }) => row.display_name || row.name },
  { field: 'enabled', title: '状态', width: 110, sortable: true, slots: { default: 'status' } },
  { field: 'risk_level', title: '风险', width: 110, sortable: true, slots: { default: 'risk' } },
  { field: 'package', title: '扩展包', minWidth: 140, formatter: ({ cellValue }) => cellValue || '旧版' },
  { field: 'allowed_tools', title: '允许工具', minWidth: 160, formatter: ({ row }) => row.allowed_tools?.length ?? 0 },
  { field: 'security', title: '签名', minWidth: 120, formatter: ({ row }) => readableStatus(row.security?.signature_status || 'unsigned') },
  { title: '操作', width: 230, fixed: 'right', slots: { default: 'actions' } },
];

const memoryReviewGridColumns: VxeTableGridOptions<MemoryItem>['columns'] = [
  { field: 'name', title: '待审记忆', minWidth: 180, formatter: ({ row }) => row.name || `记忆 #${row.id}` },
  { field: 'status', title: '状态', width: 120, sortable: true, slots: { default: 'status' } },
  { field: 'id', title: 'ID', width: 90, sortable: true },
  { field: 'user_id', title: '用户', minWidth: 130, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'profile_key', title: 'Agent 配置', width: 120, formatter: ({ cellValue }) => cellValue || '全部' },
  { field: 'sensitivity', title: '敏感级别', width: 120, formatter: ({ cellValue }) => readableStatus(cellValue || 'internal') },
  { field: 'source_run_id', title: '来源运行', minWidth: 130, formatter: ({ cellValue }) => shortId(cellValue) },
  { title: '操作', width: 260, fixed: 'right', slots: { default: 'actions' } },
];

const memoryGridColumns: VxeTableGridOptions<MemoryItem>['columns'] = [
  { field: 'name', title: '记忆', minWidth: 180, formatter: ({ row }) => row.name || `记忆 #${row.id}` },
  { field: 'status', title: '状态', width: 120, sortable: true, slots: { default: 'status' } },
  { field: 'id', title: 'ID', width: 90, sortable: true },
  { field: 'type', title: '类型', width: 110, formatter: ({ cellValue }) => cellValue || 'user' },
  { field: 'profile_key', title: 'Agent 配置', width: 120, formatter: ({ cellValue }) => cellValue || '全部' },
  { field: 'updated_at', title: '更新时间', minWidth: 170, sortable: true, formatter: ({ cellValue }) => fmtTime(cellValue) || '-' },
  { field: 'expires_at', title: '过期时间', minWidth: 170, formatter: ({ cellValue }) => fmtTime(cellValue) || '无' },
  { field: 'recall_count', title: '召回', width: 90, formatter: ({ cellValue }) => scalarStatus(cellValue) },
  { title: '操作', width: 230, fixed: 'right', slots: { default: 'actions' } },
];

const secretGridColumns: VxeTableGridOptions<SecretStatus>['columns'] = [
  { field: 'key_path', title: '密钥路径', minWidth: 220, sortable: true },
  { field: 'present', title: '状态', width: 110, sortable: true, slots: { default: 'status' } },
  { field: 'ref', title: 'SecretRef', minWidth: 220, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'scheme', title: '协议', width: 110, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'source', title: '来源', width: 120, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'preview', title: '脱敏预览', minWidth: 160, formatter: ({ cellValue }) => cellValue || '-' },
  { title: '操作', width: 120, fixed: 'right', slots: { default: 'actions' } },
];

const keyValueGridColumns: VxeTableGridOptions<KeyValueRow>['columns'] = [
  { field: 'category', title: '类别', minWidth: 120, sortable: true },
  { field: 'key', title: '键', minWidth: 180, formatter: ({ cellValue }) => readableKey(cellValue) },
  { field: 'value', title: '值', minWidth: 220, formatter: ({ cellValue }) => scalarStatus(cellValue) },
  { title: '操作', width: 120, fixed: 'right', slots: { default: 'actions' } },
];

const ragProviderGridColumns: VxeTableGridOptions<RagProviderStatus>['columns'] = [
  { field: 'name', title: '服务商', minWidth: 150, sortable: true },
  { field: 'state', title: '状态', width: 110, sortable: true, slots: { default: 'status' } },
  { field: 'endpoint', title: '端点', minWidth: 220, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'endpoint_allowlisted', title: '白名单', width: 100, formatter: ({ cellValue }) => booleanText(cellValue) },
  { field: 'api_key_present', title: 'API Key', width: 100, formatter: ({ cellValue }) => cellValue ? '已解析' : '缺失' },
  { field: 'production_answering', title: '生产回答', width: 110, formatter: ({ cellValue }) => booleanText(cellValue) },
  { field: 'last_error', title: '最近错误', minWidth: 180, formatter: ({ cellValue }) => cellValue || '-' },
  { title: '操作', width: 120, fixed: 'right', slots: { default: 'actions' } },
];

const registryGridColumns: VxeTableGridOptions<KnowledgeRegistryEntry>['columns'] = [
  { field: 'display_name', title: '知识资产', minWidth: 190, formatter: ({ row }) => row.display_name || row.knowledge_id },
  { field: 'runtime_enabled', title: '运行时', width: 110, sortable: true, slots: { default: 'runtime' } },
  { field: 'knowledge_id', title: '知识 ID', minWidth: 150, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'provider', title: '服务商', width: 120, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'lifecycle_status', title: '生命周期', width: 120, slots: { default: 'lifecycle' } },
  { field: 'eval_status', title: '评测', width: 110, formatter: ({ cellValue }) => readableStatus(cellValue) },
  { field: 'rollout_status', title: '灰度', width: 110, formatter: ({ cellValue }) => readableStatus(cellValue) },
  { title: '操作', width: 270, fixed: 'right', slots: { default: 'actions' } },
];

const ragKnowledgeGridColumns: VxeTableGridOptions<RagKnowledgeStatus>['columns'] = [
  { field: 'display_name', title: '知识映射', minWidth: 190, formatter: ({ row }) => row.display_name || row.knowledge_id },
  { field: 'enabled', title: '启用', width: 90, slots: { default: 'enabled' } },
  { field: 'status', title: '状态', width: 110, sortable: true, slots: { default: 'status' } },
  { field: 'provider', title: '服务商', width: 120, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'dataset_count', title: '数据集', width: 90, formatter: ({ cellValue }) => scalarStatus(cellValue) },
  { field: 'document_count', title: '文档', width: 90, formatter: ({ cellValue }) => scalarStatus(cellValue) },
  { field: 'acl_required', title: 'ACL', width: 90, formatter: ({ cellValue }) => booleanText(cellValue) },
  { title: '操作', width: 170, fixed: 'right', slots: { default: 'actions' } },
];

const configDomainGridColumns: VxeTableGridOptions<ConfigDomainRow>['columns'] = [
  { field: 'domain', title: '配置域', minWidth: 180, sortable: true },
  { field: 'active_version', title: '生效版本', width: 110, sortable: true, formatter: ({ cellValue }) => scalarStatus(cellValue) },
  { field: 'latest_version', title: '最新版本', width: 110, formatter: ({ cellValue }) => scalarStatus(cellValue) },
  { field: 'proposed_count', title: '待批', width: 90, formatter: ({ cellValue }) => scalarStatus(cellValue) },
  { field: 'approved_count', title: '已批准', width: 90, formatter: ({ cellValue }) => scalarStatus(cellValue) },
  { field: 'file_diff_count', title: '差异', width: 90, formatter: ({ cellValue }) => scalarStatus(cellValue) },
  { field: 'bootstrap_fallback', title: '兜底', width: 90, formatter: ({ cellValue }) => booleanText(cellValue) },
  { title: '操作', width: 340, fixed: 'right', slots: { default: 'actions' } },
];

const opsIntegrityGridColumns: VxeTableGridOptions<Record<string, any>>['columns'] = [
  { field: 'path', title: '路径', minWidth: 260, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'ok', title: '状态', width: 110, slots: { default: 'status' } },
  { field: 'status', title: '检查结果', minWidth: 140, formatter: ({ cellValue }) => readableStatus(cellValue) },
  { field: 'error', title: '错误', minWidth: 220, formatter: ({ cellValue }) => cellValue || '-' },
  { title: '操作', width: 120, fixed: 'right', slots: { default: 'actions' } },
];

const doctorFindingGridColumns: VxeTableGridOptions<Record<string, any>>['columns'] = [
  { field: 'title', title: '发现项', minWidth: 200, formatter: ({ row }) => row.title || row.code || '-' },
  { field: 'severity', title: '严重级别', width: 120, sortable: true, slots: { default: 'severity' } },
  { field: 'code', title: 'Code', minWidth: 150, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'detail', title: '详情', minWidth: 260, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'action', title: '建议动作', minWidth: 220, formatter: ({ cellValue }) => cellValue || '-' },
  { title: '操作', width: 170, fixed: 'right', slots: { default: 'actions' } },
];

const runSummaryGridColumns: VxeTableGridOptions<AdminRunSummary>['columns'] = [
  { field: 'run_id', title: '运行 ID', minWidth: 160, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'status', title: '状态', width: 110, sortable: true, slots: { default: 'status' } },
  { field: 'user_id', title: '用户', minWidth: 130, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'event_count', title: '事件数', width: 90, sortable: true, formatter: ({ cellValue }) => scalarStatus(cellValue) },
  { field: 'last_event_type', title: '最后事件', minWidth: 170, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'thread_id', title: '会话线程', minWidth: 150, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'trace_id', title: 'Trace ID', minWidth: 150, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'updated_at', title: '更新时间', minWidth: 170, sortable: true, formatter: ({ cellValue }) => fmtTime(cellValue) || '-' },
  { title: '操作', width: 230, fixed: 'right', slots: { default: 'actions' } },
];

const runEventGridColumns: VxeTableGridOptions<RunTraceEvent>['columns'] = [
  { field: 'seq', title: '#', width: 70, sortable: true },
  { field: 'event_type', title: '事件类型', minWidth: 190, sortable: true },
  { field: 'run_id', title: '运行 ID', minWidth: 150, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'user_id', title: '用户', minWidth: 130, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'thread_id', title: '会话线程', minWidth: 150, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'trace_id', title: 'Trace ID', minWidth: 150, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'created_at', title: '时间', minWidth: 170, sortable: true, formatter: ({ cellValue }) => fmtTime(cellValue) || '-' },
  { title: '操作', width: 170, fixed: 'right', slots: { default: 'actions' } },
];

const automationJobGridColumns: VxeTableGridOptions<AutomationJob>['columns'] = [
  { field: 'name', title: '任务', minWidth: 180, sortable: true },
  { field: 'status', title: '状态', width: 110, sortable: true, slots: { default: 'status' } },
  { field: 'job_id', title: '任务 ID', minWidth: 150, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'project', title: '项目', width: 110, sortable: true, formatter: ({ cellValue }) => cellValue || project.value },
  { field: 'profile_key', title: 'Agent 配置', width: 120, formatter: ({ cellValue }) => cellValue || '默认' },
  { field: 'next_run_at', title: '下次执行', minWidth: 170, sortable: true, formatter: ({ cellValue }) => fmtTime(cellValue) || '-' },
  { field: 'updated_at', title: '更新时间', minWidth: 170, sortable: true, formatter: ({ cellValue }) => fmtTime(cellValue) || '-' },
  { field: 'spec', title: '治理预算', minWidth: 260, slots: { default: 'spec' } },
  { title: '操作', width: 300, fixed: 'right', slots: { default: 'actions' } },
];

const automationWebhookGridColumns: VxeTableGridOptions<AutomationWebhook>['columns'] = [
  { field: 'name', title: 'Webhook', minWidth: 180, sortable: true },
  { field: 'status', title: '状态', width: 110, sortable: true, slots: { default: 'status' } },
  { field: 'mapping_id', title: '映射 ID', minWidth: 150, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'project', title: '项目', width: 110, sortable: true, formatter: ({ cellValue }) => cellValue || project.value },
  { field: 'profile_key', title: 'Agent 配置', width: 120, formatter: ({ cellValue }) => cellValue || '默认' },
  { field: 'updated_at', title: '更新时间', minWidth: 170, sortable: true, formatter: ({ cellValue }) => fmtTime(cellValue) || '-' },
  { field: 'spec', title: 'SecretRef / 重放防护', minWidth: 300, slots: { default: 'webhookSpec' } },
  { title: '操作', width: 260, fixed: 'right', slots: { default: 'actions' } },
];

const automationRunGridColumns: VxeTableGridOptions<AutomationRun>['columns'] = [
  { field: 'run_id', title: '运行 ID', minWidth: 150, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'status', title: '状态', width: 110, sortable: true, slots: { default: 'status' } },
  { field: 'job_id', title: '任务', minWidth: 140, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'trigger_type', title: '触发', width: 110, sortable: true, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'started_at', title: '开始', minWidth: 170, sortable: true, formatter: ({ cellValue }) => fmtTime(cellValue) || '-' },
  { field: 'finished_at', title: '结束', minWidth: 170, sortable: true, formatter: ({ cellValue }) => fmtTime(cellValue) || '-' },
  { field: 'receipt', title: '回执', minWidth: 260, slots: { default: 'receipt' } },
  { title: '操作', width: 230, fixed: 'right', slots: { default: 'actions' } },
];

const imChannelGridColumns: VxeTableGridOptions<ImChannel>['columns'] = [
  { field: 'name', title: '通道', minWidth: 170, sortable: true },
  { field: 'status', title: '状态', width: 110, sortable: true, slots: { default: 'status' } },
  { field: 'platform', title: '平台', width: 100, sortable: true, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'connection_mode', title: '连接模式', width: 120, sortable: true, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'connection_state', title: '连接状态', width: 120, sortable: true, slots: { default: 'connection' } },
  { field: 'channel_id', title: '通道 ID', minWidth: 150, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'last_heartbeat_at', title: '心跳', minWidth: 170, sortable: true, formatter: ({ cellValue }) => fmtTime(cellValue) || '-' },
  { field: 'spec', title: 'SecretRef', minWidth: 260, slots: { default: 'spec' } },
  { title: '操作', width: 290, fixed: 'right', slots: { default: 'actions' } },
];

const imBindingGridColumns: VxeTableGridOptions<ImBinding>['columns'] = [
  { field: 'yudao_display_name', title: 'Yudao 用户', minWidth: 150, sortable: true, formatter: ({ row }) => row.yudao_display_name || row.yudao_user_id || '-' },
  { field: 'status', title: '状态', width: 110, sortable: true, slots: { default: 'status' } },
  { field: 'binding_id', title: '绑定 ID', minWidth: 150, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'channel_id', title: '通道', minWidth: 140, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'platform_user_id_hash', title: '服务商哈希', minWidth: 160, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'provider_display_redacted', title: '脱敏展示名', minWidth: 150, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'source', title: '来源', width: 110, sortable: true, formatter: ({ cellValue }) => cellValue || '-' },
  { title: '操作', width: 230, fixed: 'right', slots: { default: 'actions' } },
];

const imEventGridColumns: VxeTableGridOptions<ImEvent>['columns'] = [
  { field: 'event_id', title: '事件 ID', minWidth: 150, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'ingress_status', title: '入站 / 派发', minWidth: 170, sortable: true, slots: { default: 'status' } },
  { field: 'channel_id', title: '通道', minWidth: 140, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'chat_type', title: '会话', width: 100, sortable: true, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'message_type', title: '消息', width: 100, sortable: true, formatter: ({ cellValue }) => cellValue || '-' },
  { field: 'run_id', title: '运行', minWidth: 140, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'reject_reason', title: '拒绝原因', minWidth: 160, formatter: ({ cellValue }) => cellValue || '-' },
  { title: '操作', width: 230, fixed: 'right', slots: { default: 'actions' } },
];

const imDispatchGridColumns: VxeTableGridOptions<ImDispatch>['columns'] = [
  { field: 'dispatch_id', title: '派发 ID', minWidth: 150, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'status', title: '状态', width: 110, sortable: true, slots: { default: 'status' } },
  { field: 'event_id', title: '事件', minWidth: 140, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'attempt_count', title: '尝试', width: 90, sortable: true, formatter: ({ row }) => `${scalarStatus(row.attempt_count)}/${scalarStatus(row.max_attempts)}` },
  { field: 'next_attempt_at', title: '下次重试', minWidth: 170, sortable: true, formatter: ({ cellValue }) => fmtTime(cellValue) || '-' },
  { field: 'last_error', title: '错误', minWidth: 220, formatter: ({ cellValue }) => cellValue || '-' },
  { title: '操作', width: 200, fixed: 'right', slots: { default: 'actions' } },
];

const imReceiptGridColumns: VxeTableGridOptions<ImReceipt>['columns'] = [
  { field: 'receipt_id', title: '回执 ID', minWidth: 150, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'status', title: '状态', width: 110, sortable: true, slots: { default: 'status' } },
  { field: 'channel_id', title: '通道', minWidth: 140, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'run_id', title: '运行', minWidth: 140, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'platform_message_id', title: '服务商消息', minWidth: 170, formatter: ({ cellValue }) => shortId(cellValue) },
  { field: 'error', title: '错误', minWidth: 220, formatter: ({ cellValue }) => cellValue || '-' },
  { title: '操作', width: 230, fixed: 'right', slots: { default: 'actions' } },
];

const [ApprovalDetailDrawer, approvalDetailDrawerApi] = useVbenDrawer({
  footer: false,
  destroyOnClose: false,
});

const [ApprovalDecisionModal, approvalDecisionModalApi] = useVbenModal({
  async onConfirm() {
    await submitApprovalDecision();
  },
  onOpenChange(isOpen) {
    if (!isOpen) {
      approvalModalError.value = '';
      approvalReason.value = '';
    }
  },
});

const [GovernanceActionModal, governanceActionModalApi] = useVbenModal({
  async onConfirm() {
    await submitGovernanceActionReason();
  },
  onOpenChange(isOpen) {
    if (isOpen) return;
    settleGovernanceAction(null);
    resetGovernanceAction();
  },
});

const [GovernanceDetailDrawer, governanceDetailDrawerApi] = useVbenDrawer({
  footer: false,
  destroyOnClose: false,
});

const [ApprovalGrid, approvalGridApi] = useVbenVxeGrid<ApprovalRecord>({
  gridOptions: {
    columns: approvalGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: {
      keyField: 'approval_id',
      isHover: true,
    },
  } as VxeTableGridOptions<ApprovalRecord>,
});

const [ProfileGrid, profileGridApi] = useVbenVxeGrid<AgentProfile>({
  gridOptions: {
    columns: profileGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'key', isHover: true },
  } as VxeTableGridOptions<AgentProfile>,
});

const [ToolGrid, toolGridApi] = useVbenVxeGrid<ToolCatalogEntry>({
  gridOptions: {
    columns: toolGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'tool_name', isHover: true },
  } as VxeTableGridOptions<ToolCatalogEntry>,
});

const [McpServerGrid, mcpServerGridApi] = useVbenVxeGrid<McpServerStatus>({
  gridOptions: {
    columns: mcpServerGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'name', isHover: true },
  } as VxeTableGridOptions<McpServerStatus>,
});

const [McpToolGrid, mcpToolGridApi] = useVbenVxeGrid<ToolCatalogEntry>({
  gridOptions: {
    columns: mcpToolGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'tool_name', isHover: true },
  } as VxeTableGridOptions<ToolCatalogEntry>,
});

const [SkillProposalGrid, skillProposalGridApi] = useVbenVxeGrid<SkillProposalRecord>({
  gridOptions: {
    columns: skillProposalGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'proposal_id', isHover: true },
  } as VxeTableGridOptions<SkillProposalRecord>,
});

const [PackageGrid, packageGridApi] = useVbenVxeGrid<ExtensionPackageEntry>({
  gridOptions: {
    columns: packageGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'id', isHover: true },
  } as VxeTableGridOptions<ExtensionPackageEntry>,
});

const [SkillGrid, skillGridApi] = useVbenVxeGrid<SkillCatalogEntry>({
  gridOptions: {
    columns: skillGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'name', isHover: true },
  } as VxeTableGridOptions<SkillCatalogEntry>,
});

const [MemoryReviewGrid, memoryReviewGridApi] = useVbenVxeGrid<MemoryItem>({
  gridOptions: {
    columns: memoryReviewGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'id', isHover: true },
  } as VxeTableGridOptions<MemoryItem>,
});

const [MemoryGrid, memoryGridApi] = useVbenVxeGrid<MemoryItem>({
  gridOptions: {
    columns: memoryGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'id', isHover: true },
  } as VxeTableGridOptions<MemoryItem>,
});

const [SecretGrid, secretGridApi] = useVbenVxeGrid<SecretStatus>({
  gridOptions: {
    columns: secretGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'key_path', isHover: true },
  } as VxeTableGridOptions<SecretStatus>,
});

const [BudgetLimitGrid, budgetLimitGridApi] = useVbenVxeGrid<KeyValueRow>({
  gridOptions: {
    columns: keyValueGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'key', isHover: true },
  } as VxeTableGridOptions<KeyValueRow>,
});

const [BudgetEventGrid, budgetEventGridApi] = useVbenVxeGrid<KeyValueRow>({
  gridOptions: {
    columns: keyValueGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'key', isHover: true },
  } as VxeTableGridOptions<KeyValueRow>,
});

const [RagProviderGrid, ragProviderGridApi] = useVbenVxeGrid<RagProviderStatus>({
  gridOptions: {
    columns: ragProviderGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'name', isHover: true },
  } as VxeTableGridOptions<RagProviderStatus>,
});

const [RegistryGrid, registryGridApi] = useVbenVxeGrid<KnowledgeRegistryEntry>({
  gridOptions: {
    columns: registryGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'knowledge_id', isHover: true },
  } as VxeTableGridOptions<KnowledgeRegistryEntry>,
});

const [RagKnowledgeGrid, ragKnowledgeGridApi] = useVbenVxeGrid<RagKnowledgeStatus>({
  gridOptions: {
    columns: ragKnowledgeGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'knowledge_id', isHover: true },
  } as VxeTableGridOptions<RagKnowledgeStatus>,
});

const [ConfigDomainGrid, configDomainGridApi] = useVbenVxeGrid<ConfigDomainRow>({
  gridOptions: {
    columns: configDomainGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'domain', isHover: true },
  } as VxeTableGridOptions<ConfigDomainRow>,
});

const [OpsIntegrityGrid, opsIntegrityGridApi] = useVbenVxeGrid<Record<string, any>>({
  gridOptions: {
    columns: opsIntegrityGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'path', isHover: true },
  } as VxeTableGridOptions<Record<string, any>>,
});

const [DoctorFindingGrid, doctorFindingGridApi] = useVbenVxeGrid<Record<string, any>>({
  gridOptions: {
    columns: doctorFindingGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'code', isHover: true },
  } as VxeTableGridOptions<Record<string, any>>,
});

const [RunSummaryGrid, runSummaryGridApi] = useVbenVxeGrid<AdminRunSummary>({
  gridOptions: {
    columns: runSummaryGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'run_id', isHover: true },
  } as VxeTableGridOptions<AdminRunSummary>,
});

const [RunEventGrid, runEventGridApi] = useVbenVxeGrid<RunTraceEvent>({
  gridOptions: {
    columns: runEventGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'event_id', isHover: true },
  } as VxeTableGridOptions<RunTraceEvent>,
});

const [AutomationJobGrid, automationJobGridApi] = useVbenVxeGrid<AutomationJob>({
  gridOptions: {
    columns: automationJobGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'job_id', isHover: true },
  } as VxeTableGridOptions<AutomationJob>,
});

const [AutomationWebhookGrid, automationWebhookGridApi] = useVbenVxeGrid<AutomationWebhook>({
  gridOptions: {
    columns: automationWebhookGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'mapping_id', isHover: true },
  } as VxeTableGridOptions<AutomationWebhook>,
});

const [AutomationRunGrid, automationRunGridApi] = useVbenVxeGrid<AutomationRun>({
  gridOptions: {
    columns: automationRunGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'run_id', isHover: true },
  } as VxeTableGridOptions<AutomationRun>,
});

const [ImChannelGrid, imChannelGridApi] = useVbenVxeGrid<ImChannel>({
  gridOptions: {
    columns: imChannelGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'channel_id', isHover: true },
  } as VxeTableGridOptions<ImChannel>,
});

const [ImBindingGrid, imBindingGridApi] = useVbenVxeGrid<ImBinding>({
  gridOptions: {
    columns: imBindingGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'binding_id', isHover: true },
  } as VxeTableGridOptions<ImBinding>,
});

const [ImEventGrid, imEventGridApi] = useVbenVxeGrid<ImEvent>({
  gridOptions: {
    columns: imEventGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'event_id', isHover: true },
  } as VxeTableGridOptions<ImEvent>,
});

const [ImDispatchGrid, imDispatchGridApi] = useVbenVxeGrid<ImDispatch>({
  gridOptions: {
    columns: imDispatchGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'dispatch_id', isHover: true },
  } as VxeTableGridOptions<ImDispatch>,
});

const [ImReceiptGrid, imReceiptGridApi] = useVbenVxeGrid<ImReceipt>({
  gridOptions: {
    columns: imReceiptGridColumns,
    data: [],
    height: 'auto',
    keepSource: true,
    pagerConfig: { enabled: false },
    rowConfig: { keyField: 'receipt_id', isHover: true },
  } as VxeTableGridOptions<ImReceipt>,
});

const yudaoAssetLinks = [
  {
    path: '/ai/model/model',
    title: '模型配置',
    desc: 'Yudao AI 的模型资产；进入 VangoAgent 运行时仍需经过 VangoAgent 模型注册表。',
  },
  {
    path: '/ai/model/api-key',
    title: 'API Key',
    desc: 'Yudao AI 的密钥管理入口；本控制台不读取或展示密钥。',
  },
  {
    path: '/ai/workflow',
    title: '工作流',
    desc: '可作为工作流设计资产；执行必须由 VangoAgent 受控运行器完成。',
  },
];

const ragBoundaries = [
  ['RLS', '检索候选必须按租户、项目和 Agent 配置过滤，不能跨租户召回。'],
  ['no_answer', '低置信、无候选或 ACL 后候选不足时返回结构化 no_answer。'],
  ['不可信内容', '外部文档、RAG 片段和上传内容必须作为不可信内容注入。'],
  ['审计', '生产 Agent 的 RAG 使用应进入 RunTrace 和审计链路。'],
];

function currentFilterQuery(extra: Record<string, string> = {}) {
  const runDrawerQuery = activeView.value === 'runs'
    ? Object.fromEntries(
        ['drawer', 'id', 'run_id', 'tab']
          .map((key) => [key, routeString(route.query[key])])
          .filter(([, value]) => !!value),
      )
    : {};
  return {
    project: project.value,
    ...(profileKey.value ? { profile_key: profileKey.value } : {}),
    ...(conversationId.value ? { conversationId: conversationId.value } : {}),
    ...runDrawerQuery,
    ...extra,
  };
}

function applyRouteFilters() {
  const queryProject = route.query.project;
  const queryProfile = route.query.profile_key;
  const queryView = route.query.view;
  const queryConversation = route.query.conversationId;
  const metaView = route.meta.controlView;
  const routeView = controlViewFromRoute(route.params.section, route.params.view);
  if (typeof queryProject === 'string') setProject(queryProject);
  if (typeof queryProfile === 'string') setProfileKey(queryProfile);
  if (typeof metaView === 'string' && validViews.has(metaView as ControlView)) {
    activeView.value = metaView as ControlView;
  } else if (routeView) {
    activeView.value = routeView;
  } else if (typeof queryView === 'string' && validViews.has(queryView as ControlView)) {
    activeView.value = queryView as ControlView;
  }
  if (typeof queryConversation === 'string') conversationId.value = queryConversation;
}

async function syncFilterRoute(extra: Record<string, string> = {}, mode: 'push' | 'replace' = 'replace') {
  const target = {
    path: controlViewPath(agentControlPath, activeView.value),
    query: currentFilterQuery(extra),
  };
  if (mode === 'push') {
    await router.push(target);
    return;
  }
  await router.replace(target);
}

function routeString(value: unknown) {
  if (Array.isArray(value)) return value[0];
  return typeof value === 'string' ? value : '';
}

function routeDetailTab(value: unknown): GovernanceDetailTab {
  const tab = routeString(value);
  return ['audit', 'config', 'event', 'evidence'].includes(tab)
    ? tab as GovernanceDetailTab
    : 'event';
}

async function syncRunDrawerRoute(
  drawer: 'event' | 'evidence' | 'run',
  id: string,
  tab: GovernanceDetailTab = 'event',
) {
  if (!id) return;
  const wasRuns = activeView.value === 'runs';
  activeView.value = 'runs';
  await syncFilterRoute({
    drawer,
    id,
    tab,
    ...(selectedRunId.value ? { run_id: selectedRunId.value } : {}),
  }, wasRuns ? 'replace' : 'push');
}

async function restoreRunDrawerFromRoute() {
  if (activeView.value !== 'runs') return;
  const drawer = routeString(route.query.drawer);
  const id = routeString(route.query.id);
  if (!drawer || !id) return;
  const tab = routeDetailTab(route.query.tab);
  if (drawer === 'run') {
    const run = runSummaries.value.find((item) => item.run_id === id);
    if (run) {
      openRunSummaryDetail(run, tab, false);
    } else {
      await openRunTrace(id);
    }
    return;
  }
  if (drawer === 'event') {
    const runId = routeString(route.query.run_id);
    if (runId && traceEvents.value.length === 0) await refreshRunTraceByRun(runId);
    const event = traceEvents.value.find(
      (item) => (item.event_id || `${item.run_id}:${item.seq}`) === id,
    );
    if (event) openRunTraceEventDetail(event, tab, false);
    return;
  }
  if (drawer === 'evidence') {
    await refreshRunEvidence(id);
    openEvidenceExportDetail(tab, false);
  }
}

async function refreshActiveView() {
  if (activeView.value === 'approvals') await refreshApprovals(approvalStatusFilter.value || undefined);
  if (activeView.value === 'automation') await refreshAutomation();
  if (activeView.value === 'im') await refreshEnterpriseIm();
  if (activeView.value === 'skills') await refreshSkillProposals();
  if (activeView.value === 'memory') await Promise.all([refreshMemory(), refreshMemoryReview()]);
  if (activeView.value === 'runs') {
    await loadRunExplorer();
    if (conversationId.value) await refreshTrace();
    await restoreRunDrawerFromRoute();
  }
  if (activeView.value === 'ops') await refreshOps();
  if (activeView.value === 'config' || activeView.value === 'rag') await refreshOverview();
  if (activeView.value === 'doctor') await refreshDoctor();
}

let profileChangeGeneration = 0;

async function onProfileChange(event: Event) {
  const generation = ++profileChangeGeneration;
  setProfileKey((event.target as HTMLSelectElement).value);
  await nextTick();
  if (generation !== profileChangeGeneration) return;
  await syncFilterRoute();
  if (generation !== profileChangeGeneration) return;
  await refreshOverview();
  if (generation !== profileChangeGeneration) return;
  await refreshActiveView();
}

async function onViewChange(view: ControlView) {
  activeView.value = view;
  await syncFilterRoute({}, 'push');
  await refreshActiveView();
  markRefreshed();
}

async function onRefresh() {
  await refreshOverview();
  await refreshActiveView();
  markRefreshed();
}

async function loadTrace() {
  await syncFilterRoute();
  await refreshTrace();
}

async function loadEvidence() {
  await syncFilterRoute();
  await refreshEvidence();
  if (evidenceExport.value?.evidence_hash) {
    message.success(`Evidence exported: ${shortId(evidenceExport.value.evidence_hash)}`);
    openEvidenceExportDetail('evidence');
  }
}

function openChat() {
  // Phase 0 脱壳后 chat 是全屏裸路由（/superagent/chat 会 redirect 到 /agent/x），
  // router.push 会把当前管理壳 Tab 整页替换成裸页 —— 改为新开 Tab（与 chat 页跳控制台对称）。
  // 经 router.resolve 生成 href，兼容生产 hash 路由。
  globalThis.open(
    router.resolve({
      path: agentChatPath,
      query: {
        project: project.value,
        ...(profileKey.value ? { profile_key: profileKey.value } : {}),
      },
    }).href,
    '_blank',
  );
}

function openInternal(path: string) {
  router.push(path).catch((error) => {
    console.error('Navigation failed:', error);
  });
}

function openExternal(url: string) {
  globalThis.open(url, '_blank', 'noopener,noreferrer');
}

function openView(view: ControlView) {
  void onViewChange(view);
}

function labelFromMap(value: unknown, map: Record<string, string>) {
  const key = String(value || '').toLowerCase();
  return map[key] || String(value || '未知');
}

function entriesCount(entries: Array<[string, unknown]>, keys: string[]) {
  const wanted = new Set(keys.map((key) => key.toLowerCase()));
  return entries.reduce((total, [key, value]) => {
    if (!wanted.has(key.toLowerCase())) return total;
    return total + numericCount(value);
  }, 0);
}

function recordCount(source: unknown, keys: string[]): number {
  if (!isRecord(source)) return 0;
  const wanted = new Set(keys.map((key) => key.toLowerCase()));
  return Object.entries(source).reduce((total, [key, value]) => {
    const nextTotal = wanted.has(key.toLowerCase())
      ? total + numericCount(value)
      : total;
    return nextTotal + (isRecord(value) ? recordCount(value, keys) : 0);
  }, 0);
}

function numericCount(value: unknown) {
  const count = typeof value === 'number' ? value : Number(value || 0);
  return Number.isFinite(count) ? count : 0;
}

function readableRisk(value?: string) {
  return controlRiskText(value);
}

function readableStatus(value?: string) {
  return controlStatusText(value);
}

function readableSource(value?: string) {
  return labelFromMap(value || 'runtime', CONTROL_SOURCE_TEXT);
}

function readableSideEffect(value?: string) {
  return labelFromMap(value || 'none', CONTROL_SIDE_EFFECT_TEXT);
}

function readableSurface(value?: string) {
  return labelFromMap(value || 'tool', CONTROL_SURFACE_TEXT);
}

function readableKey(value: unknown) {
  const raw = String(value || '');
  const key = raw.toLowerCase();
  return CONTROL_KEY_TEXT[key] || raw;
}

function booleanText(value?: unknown) {
  if (value === true) return '是';
  if (value === false) return '否';
  return '未知';
}

function toolPermissionText(tool: { required_permission?: string; required_permissions?: string[] }) {
  if (tool.required_permissions?.length) return tool.required_permissions.join(', ');
  return tool.required_permission || '未声明权限码';
}

function statusText(ok?: boolean) {
  if (ok === true) return '正常';
  if (ok === false) return '异常';
  return '未知';
}

function statusTone(ok?: boolean) {
  if (ok === true) return 'ok';
  if (ok === false) return 'bad';
  return 'unknown';
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value);
}

function scalarStatus(value: unknown) {
  if (typeof value === 'boolean') return value ? '是' : '否';
  if (value === undefined || value === null || value === '') return '未知';
  return String(value);
}

function detailStatus(key: string, value: unknown) {
  if (key === 'ok' && typeof value === 'boolean') return statusText(value);
  return scalarStatus(value);
}

function dependencyHasFailedCheck(record: Record<string, unknown>): boolean {
  return Object.values(record).some((item) => {
    if (!isRecord(item)) return false;
    return item.ok === false || dependencyHasFailedCheck(item);
  });
}

function dependencyHasOkCheck(record: Record<string, unknown>): boolean {
  return Object.values(record).some((item) => {
    if (!isRecord(item)) return false;
    return item.ok === true || dependencyHasOkCheck(item);
  });
}

function dependencyStatus(value: unknown) {
  if (isRecord(value)) {
    const record = value;
    if (typeof record.ok === 'boolean') return statusText(record.ok);
    if (typeof record.status === 'string') return record.status;
    if (dependencyHasFailedCheck(record)) return '异常';
    if (dependencyHasOkCheck(record)) return '正常';
    return '已返回';
  }
  return scalarStatus(value);
}

function dependencyTone(value: unknown) {
  if (isRecord(value)) {
    const record = value;
    if (typeof record.ok === 'boolean') return statusTone(record.ok);
    if (dependencyHasFailedCheck(record)) return 'bad';
    if (dependencyHasOkCheck(record)) return 'ok';
    if (String(record.status || '').toLowerCase().includes('error')) return 'bad';
  }
  return 'unknown';
}

function shouldShowDependencyStatus(value: unknown) {
  return dependencyStatus(value) !== '正常';
}

function dependencyDetails(value: unknown) {
  if (!isRecord(value)) return [];
  const details: string[] = [];
  for (const [key, item] of Object.entries(value)) {
    if (key === 'ok' || key === 'status') continue;
    if (isRecord(item)) {
      for (const [childKey, childValue] of Object.entries(item)) {
        details.push(`${key}.${childKey}: ${detailStatus(childKey, childValue)}`);
      }
      continue;
    }
    details.push(`${key}: ${detailStatus(key, item)}`);
  }
  return details;
}

function fmtTime(ts?: string) {
  if (!ts) return '';
  const d = new Date(ts);
  return Number.isNaN(d.getTime())
    ? ''
    : d.toLocaleString('zh-CN', { hour12: false });
}

function markRefreshed() {
  lastRefreshedAt.value = new Date().toISOString();
}

function shortId(value?: string) {
  return value ? value.slice(0, 8) : '-';
}

function jsonPreview(value: unknown) {
  if (value === undefined || value === null || value === '') return '-';
  if (typeof value === 'string') return value;
  try {
    const text = JSON.stringify(value);
    return text.length > 180 ? `${text.slice(0, 180)}...` : text;
  } catch {
    return String(value);
  }
}

function redactSensitive(value: unknown): unknown {
  if (Array.isArray(value)) return value.map((item) => redactSensitive(item));
  if (!isRecord(value)) return value;
  return Object.fromEntries(
    Object.entries(value).map(([key, item]) => {
      if (/credential|encrypt|password|secret|signature|token/i.test(key)) {
        return [key, '[redacted]'];
      }
      return [key, redactSensitive(item)];
    }),
  );
}

function jsonBlock(value: unknown) {
  if (value === undefined || value === null || value === '') return '-';
  try {
    return JSON.stringify(redactSensitive(value), null, 2);
  } catch {
    return String(value);
  }
}

const governanceDetailPreview = computed(() => {
  const detail = selectedGovernanceDetail.value;
  if (!detail) return '-';
  if (governanceDetailTab.value === 'config') {
    return jsonBlock(detail.record.spec ?? detail.record);
  }
  if (governanceDetailTab.value === 'event') {
    return jsonBlock({
      fields: Object.fromEntries(detail.fields.map((field) => [field.label, field.value])),
      status: detail.record.status,
      timestamps: {
        created_at: detail.record.created_at,
        finished_at: detail.record.finished_at,
        last_heartbeat_at: detail.record.last_heartbeat_at,
        next_attempt_at: detail.record.next_attempt_at,
        started_at: detail.record.started_at,
        updated_at: detail.record.updated_at,
      },
    });
  }
  if (governanceDetailTab.value === 'evidence') {
    if (detail.record.evidence_hash) {
      return jsonBlock({
        audit_anchor: detail.record.audit_anchor ?? null,
        content_included: detail.record.content_included ?? false,
        event_hashes: detail.record.event_hashes ?? [],
        evidence_hash: detail.record.evidence_hash,
        rag_evidence_package: detail.record.rag_evidence_package ?? null,
        secret_included: detail.record.secret_included ?? false,
      });
    }
    return jsonBlock({
      content_included: false,
      error: detail.record.error || detail.record.last_error || detail.record.reject_reason || null,
      provider_payload: '仅脱敏预览',
      receipt: detail.record.receipt ?? null,
    });
  }
  return jsonBlock({
    action_api: detail.auditHint,
    project: detail.record.project || project.value,
    profile_key: detail.record.profile_key || profileKey.value,
    tenant_id: detail.record.tenant_id || '-',
    updated_at: detail.record.updated_at || '-',
  });
});

type ControlGridApi<T extends Record<string, any>> = {
  grid?: {
    loadData?: (rows: T[]) => Promise<unknown> | unknown;
    reloadData?: (rows: T[]) => Promise<unknown> | unknown;
  };
  setGridOptions: (options: Partial<VxeTableGridOptions<T>>) => void;
};

async function reloadGridData<T extends Record<string, any>>(
  api: ControlGridApi<T>,
  rows: T[],
) {
  const data = [...rows];
  api.setGridOptions({ data } as Partial<VxeTableGridOptions<T>>);
  if (typeof api.grid?.loadData === 'function') {
    await api.grid.loadData(data);
    return;
  }
  if (typeof api.grid?.reloadData === 'function') {
    await api.grid.reloadData(data);
  }
}

async function reloadApprovalGrid() {
  await nextTick();
  await reloadGridData(approvalGridApi, visibleApprovals.value);
}

async function reloadAutomationGrids() {
  await nextTick();
  await Promise.all([
    reloadGridData(automationJobGridApi, visibleAutomationJobs.value),
    reloadGridData(automationWebhookGridApi, visibleAutomationWebhooks.value),
    reloadGridData(automationRunGridApi, visibleAutomationRuns.value),
  ]);
}

async function reloadImGrids() {
  await nextTick();
  await Promise.all([
    reloadGridData(imChannelGridApi, visibleImChannels.value),
    reloadGridData(imBindingGridApi, visibleImBindings.value),
    reloadGridData(imEventGridApi, visibleImEvents.value),
    reloadGridData(imDispatchGridApi, visibleImDispatchQueue.value),
    reloadGridData(imReceiptGridApi, visibleImReceipts.value),
  ]);
}

async function reloadAssetGrids() {
  await nextTick();
  if (activeView.value === 'profiles') {
    await reloadGridData(profileGridApi, visibleProfiles.value);
  }
  if (activeView.value === 'tools') {
    await reloadGridData(toolGridApi, visibleTools.value);
  }
  if (activeView.value === 'mcp') {
    await Promise.all([
      reloadGridData(mcpServerGridApi, visibleMcpServers.value),
      reloadGridData(mcpToolGridApi, visibleMcpTools.value),
    ]);
  }
  if (activeView.value === 'skills') {
    await Promise.all([
      reloadGridData(skillProposalGridApi, visibleSkillProposals.value),
      reloadGridData(packageGridApi, visibleExtensionPackages.value),
      reloadGridData(skillGridApi, visibleSkills.value),
    ]);
  }
}

async function reloadKnowledgeOpsGrids() {
  await nextTick();
  if (activeView.value === 'memory') {
    await Promise.all([
      reloadGridData(memoryReviewGridApi, visibleMemoryReview.value),
      reloadGridData(memoryGridApi, visibleMemories.value),
    ]);
  }
  if (activeView.value === 'budget') {
    await Promise.all([
      reloadGridData(budgetLimitGridApi, budgetLimitRows.value),
      reloadGridData(budgetEventGridApi, budgetEventRows.value),
    ]);
  }
  if (activeView.value === 'secrets') {
    await reloadGridData(secretGridApi, visibleSecrets.value);
  }
  if (activeView.value === 'rag') {
    await Promise.all([
      reloadGridData(ragProviderGridApi, visibleRagProviders.value),
      reloadGridData(registryGridApi, visibleKnowledgeRegistry.value),
      reloadGridData(ragKnowledgeGridApi, visibleRagKnowledge.value),
    ]);
  }
  if (activeView.value === 'config') {
    await reloadGridData(configDomainGridApi, visibleConfigDomains.value);
  }
  if (activeView.value === 'ops') {
    await reloadGridData(opsIntegrityGridApi, visibleOpsIntegrityRows.value);
  }
  if (activeView.value === 'doctor') {
    await reloadGridData(doctorFindingGridApi, visibleDoctorFindings.value);
  }
}

async function reloadRunGrids() {
  await nextTick();
  await Promise.all([
    reloadGridData(runSummaryGridApi, visibleRunSummaries.value),
    reloadGridData(runEventGridApi, visibleRunTraceEvents.value),
  ]);
}

onMounted(async () => {
  applyRouteFilters();
  await syncFilterRoute();
  await refreshOverview();
  await refreshActiveView();
  await reloadApprovalGrid();
  await reloadAssetGrids();
  await reloadKnowledgeOpsGrids();
  await reloadRunGrids();
  await reloadAutomationGrids();
  await reloadImGrids();
  markRefreshed();
});

watch(
  visibleApprovals,
  () => {
    void reloadApprovalGrid();
  },
  { immediate: true },
);

watch(
  [
    visibleAutomationJobs,
    visibleAutomationWebhooks,
    visibleAutomationRuns,
  ],
  () => {
    void reloadAutomationGrids();
  },
  { immediate: true },
);

watch(
  [
    visibleImChannels,
    visibleImBindings,
    visibleImEvents,
    visibleImDispatchQueue,
    visibleImReceipts,
  ],
  () => {
    void reloadImGrids();
  },
  { immediate: true },
);

watch(
  [
    visibleProfiles,
    visibleTools,
    visibleMcpServers,
    visibleMcpTools,
    visibleSkillProposals,
    visibleExtensionPackages,
    visibleSkills,
  ],
  () => {
    void reloadAssetGrids();
  },
  { immediate: true },
);

watch(
  [
    visibleMemoryReview,
    visibleMemories,
    visibleSecrets,
    budgetLimitRows,
    budgetEventRows,
    visibleRagProviders,
    visibleKnowledgeRegistry,
    visibleRagKnowledge,
    visibleConfigDomains,
    visibleOpsIntegrityRows,
    visibleDoctorFindings,
  ],
  () => {
    void reloadKnowledgeOpsGrids();
  },
  { immediate: true },
);

watch(
  [
    visibleRunSummaries,
    visibleRunTraceEvents,
  ],
  () => {
    void reloadRunGrids();
  },
  { immediate: true },
);

watch(
  () => [route.path, route.query.view, route.query.drawer, route.query.id, route.query.tab],
  async () => {
    const previousView = activeView.value;
    applyRouteFilters();
    if (activeView.value !== previousView) {
      await refreshActiveView();
      await reloadApprovalGrid();
      await reloadAssetGrids();
      await reloadKnowledgeOpsGrids();
      await reloadRunGrids();
      await reloadAutomationGrids();
      await reloadImGrids();
      markRefreshed();
    } else if (activeView.value === 'runs') {
      await restoreRunDrawerFromRoute();
      await reloadRunGrids();
    }
  },
);

watch(
  () => route.query.project,
  async (queryProject) => {
    if (typeof queryProject !== 'string') return;
    const nextProject = queryProject.trim();
    if (!nextProject || nextProject === project.value) return;
    setProject(nextProject);
    await syncFilterRoute();
    await refreshOverview();
    await refreshActiveView();
    await reloadAssetGrids();
    await reloadKnowledgeOpsGrids();
    await reloadRunGrids();
    markRefreshed();
  },
);
</script>

<template>
  <Page auto-content-height content-class="!p-0">
    <ApprovalDecisionModal :title="approvalDecisionTitle" class="w-[560px]">
      <div class="sa-approval-modal">
        <AAlert
          v-if="approvalModalError"
          type="error"
          show-icon
          :message="approvalModalError"
        />
        <Descriptions
          v-if="selectedApproval"
          bordered
          size="small"
          :column="1"
        >
          <DescriptionsItem label="审批 ID">
            <code>{{ selectedApproval.approval_id }}</code>
          </DescriptionsItem>
          <DescriptionsItem label="工具">
            {{ selectedApproval.tool_name }}
          </DescriptionsItem>
          <DescriptionsItem label="当前状态">
            <ATag :color="controlStatusTagColor(selectedApproval.status)">
              {{ readableStatus(selectedApproval.status) }}
            </ATag>
          </DescriptionsItem>
          <DescriptionsItem label="请求人">
            {{ selectedApproval.maker_user_id || selectedApproval.user_id || '-' }}
          </DescriptionsItem>
          <DescriptionsItem label="更新时间">
            {{ fmtTime(selectedApproval.updated_at) || '-' }}
          </DescriptionsItem>
          <DescriptionsItem label="角色来源">
            {{ approvalRoleSourceConclusion }}
          </DescriptionsItem>
        </Descriptions>
        <AAlert
          v-if="selectedApproval?.legacy_quarantined"
          type="warning"
          show-icon
          message="历史审批已被隔离为只读:缺少 P04 元数据,补齐前不可决策。"
        />
        <AForm layout="vertical" class="sa-approval-modal__form">
          <AFormItem label="作用域 / 影响面">
            <div class="sa-approval-modal__scope">
              <code>{{ selectedApproval?.project || project }}</code>
              <span>{{ selectedApproval?.operation || selectedApproval?.tool_name }}</span>
              <span>{{ selectedApproval?.resource_type || '-' }} / {{ selectedApproval?.resource_id || '-' }}</span>
              <span>{{ selectedApproval?.side_effect_class || 'external_write' }}</span>
              <span>{{ selectedApproval?.content_ref_recorded ? '正文引用已记录' : '缺少正文引用' }}</span>
            </div>
          </AFormItem>
          <AFormItem label="期望版本(expected_version)" required>
            <Input
              v-model:value="approvalExpectedVersion"
              aria-label="期望资源版本"
              placeholder="当前资源版本号"
            />
          </AFormItem>
          <AFormItem label="变更单号(ticket / change_id)" required>
            <Input
              v-model:value="approvalTicket"
              aria-label="变更单号"
              placeholder="关联的变更单或工单号"
            />
          </AFormItem>
          <AFormItem label="审批原因" required>
            <Textarea
              v-model:value="approvalReason"
              :rows="4"
              allow-clear
              placeholder="请填写本次审批或拒绝的原因"
            />
          </AFormItem>
        </AForm>
      </div>
    </ApprovalDecisionModal>

    <GovernanceActionModal :title="governanceActionRequest?.title || '确认治理动作'" class="w-[620px]">
      <div class="sa-governance-action" data-testid="governance-action-modal">
        <AAlert
          type="warning"
          show-icon
          message="高风险治理动作"
          :description="governanceActionRequest?.impact"
        />
        <AAlert
          v-if="governanceActionError"
          type="error"
          show-icon
          :message="governanceActionError"
        />
        <Descriptions
          v-if="governanceActionRequest"
          bordered
          size="small"
          :column="1"
        >
          <DescriptionsItem label="动作">
            {{ formatActionLabel(governanceActionRequest.action) }}
          </DescriptionsItem>
          <DescriptionsItem
            v-for="field in governanceActionRequest.fields"
            :key="`governance-action:${field.label}`"
            :label="field.label"
          >
            <ATag v-if="field.status" :color="controlStatusTagColor(field.status)">
              {{ field.value }}
            </ATag>
            <code v-else-if="field.mono">{{ field.value }}</code>
            <span v-else>{{ field.value }}</span>
          </DescriptionsItem>
          <DescriptionsItem label="角色来源">
            {{ approvalRoleSourceConclusion }}
          </DescriptionsItem>
        </Descriptions>
        <AForm layout="vertical" class="sa-approval-modal__form">
          <AFormItem label="治理原因" required>
            <Textarea
              v-model:value="governanceActionReason"
              aria-label="治理原因"
              data-testid="governance-action-reason"
              :rows="4"
              allow-clear
              placeholder="请填写本次治理动作的原因"
            />
          </AFormItem>
        </AForm>
      </div>
    </GovernanceActionModal>

    <ApprovalDetailDrawer title="审批详情" class="w-[680px]">
      <div v-if="selectedApproval" class="sa-approval-drawer">
        <Descriptions bordered size="small" :column="1">
          <DescriptionsItem label="审批 ID">
            <code>{{ selectedApproval.approval_id }}</code>
          </DescriptionsItem>
          <DescriptionsItem label="工具">
            {{ selectedApproval.tool_name }}
          </DescriptionsItem>
          <DescriptionsItem label="状态">
            <ATag :color="controlStatusTagColor(selectedApproval.status)">
              {{ readableStatus(selectedApproval.status) }}
            </ATag>
          </DescriptionsItem>
          <DescriptionsItem label="项目">
            {{ selectedApproval.project || project }}
          </DescriptionsItem>
          <DescriptionsItem label="请求人">
            {{ selectedApproval.maker_user_id || selectedApproval.user_id || '-' }}
          </DescriptionsItem>
          <DescriptionsItem label="运行 ID">
            <code>{{ selectedApproval.run_id || '-' }}</code>
          </DescriptionsItem>
          <DescriptionsItem label="请求 ID">
            <code>{{ selectedApproval.request_id || '-' }}</code>
          </DescriptionsItem>
          <DescriptionsItem label="会话线程">
            <code>{{ selectedApproval.thread_id || '-' }}</code>
          </DescriptionsItem>
          <DescriptionsItem label="创建时间">
            {{ fmtTime(selectedApproval.created_at) || '-' }}
          </DescriptionsItem>
          <DescriptionsItem label="更新时间">
            {{ fmtTime(selectedApproval.updated_at) || '-' }}
          </DescriptionsItem>
          <DescriptionsItem label="处理人">
            {{ selectedApproval.checker_user_id || selectedApproval.decided_by || '-' }}
          </DescriptionsItem>
        </Descriptions>
        <section class="sa-approval-drawer__section">
          <h4>预览</h4>
          <pre>{{ jsonPreview(selectedApproval.preview) }}</pre>
        </section>
        <section v-if="selectedApproval.outcome" class="sa-approval-drawer__section">
          <h4>决策回执(content-free)</h4>
          <Descriptions bordered size="small" :column="1">
            <DescriptionsItem label="结果">
              {{ selectedApproval.outcome.result_recorded ? '已记录(原文按策略脱敏,不在响应中)' : '未记录' }}
            </DescriptionsItem>
            <DescriptionsItem label="错误">
              {{ selectedApproval.outcome.error_recorded ? '已记录(原文按策略脱敏,不在响应中)' : '无' }}
            </DescriptionsItem>
            <DescriptionsItem label="副作用状态">
              {{ selectedApproval.outcome.effect_status || '-' }}
            </DescriptionsItem>
            <DescriptionsItem label="新版本">
              {{ selectedApproval.outcome.new_version || '-' }}
            </DescriptionsItem>
          </Descriptions>
        </section>
        <div class="sa-action-row">
          <button
            class="sa-mini-btn"
            type="button"
            :disabled="!selectedApproval.run_id"
            @click="selectedApproval.run_id && openRunTrace(selectedApproval.run_id)"
          >
            <IconifyIcon icon="lucide:activity" />
            RunTrace
          </button>
        </div>
      </div>
    </ApprovalDetailDrawer>

    <GovernanceDetailDrawer :title="selectedGovernanceDetail?.title || '治理详情'" class="w-[760px]">
      <div v-if="selectedGovernanceDetail" class="sa-governance-detail" data-testid="governance-detail-drawer">
        <div class="sa-governance-detail__heading">
          <div>
            <b>{{ selectedGovernanceDetail.subtitle }}</b>
            <span>配置、事件、证据和审计预览均已做敏感字段脱敏。</span>
          </div>
        </div>
        <Descriptions bordered size="small" :column="1">
          <DescriptionsItem
            v-for="field in selectedGovernanceDetail.fields"
            :key="`governance-detail:${field.label}`"
            :label="field.label"
          >
            <ATag v-if="field.status" :color="controlStatusTagColor(field.status)">
              {{ field.value }}
            </ATag>
            <code v-else-if="field.mono">{{ field.value }}</code>
            <span v-else>{{ field.value }}</span>
          </DescriptionsItem>
          <DescriptionsItem label="审计入口">
            {{ selectedGovernanceDetail.auditHint }}
          </DescriptionsItem>
        </Descriptions>
        <div class="sa-governance-tabs" role="tablist" aria-label="治理详情页签">
          <button
            v-for="tab in governanceDetailTabs"
            :key="tab.key"
            type="button"
            :class="{ 'is-active': governanceDetailTab === tab.key }"
            role="tab"
            :aria-selected="governanceDetailTab === tab.key"
            @click="governanceDetailTab = tab.key"
          >
            {{ tab.label }}
          </button>
        </div>
        <pre class="sa-governance-detail__preview">{{ governanceDetailPreview }}</pre>
      </div>
    </GovernanceDetailDrawer>

    <section class="sa-control">
      <header class="sa-control__header">
        <div class="sa-control__header-main">
          <div class="sa-control__title">
            <span class="sa-control__brand-icon" aria-hidden="true">
              <IconifyIcon icon="lucide:bot" />
            </span>
            <div>
              <h1>VangoAgent 控制台</h1>
              <p>生产 Agent 的控制面，用于核对运行状态、能力边界和跨系统资产接线。</p>
            </div>
          </div>
          <div class="sa-control__actions">
            <span class="sa-control__last-refresh" data-testid="control-last-refresh">
              最近刷新：{{ lastRefreshedText }}
            </span>
            <button
              aria-label="刷新 VangoAgent 控制台"
              class="sa-control__icon-btn"
              type="button"
              title="刷新"
              @click="onRefresh"
            >
              <IconifyIcon icon="lucide:refresh-cw" />
            </button>
            <button class="sa-control__link-btn" type="button" @click="openChat">
              <IconifyIcon icon="lucide:message-square" />
              <span>返回对话</span>
            </button>
          </div>
        </div>
        <div class="sa-control__scope-bar" aria-label="当前项目和 Agent 配置">
          <div
            class="sa-control__project-context"
            title="如需查看其他项目，请从对应项目入口进入，或使用带 project 参数的控制台 URL。"
          >
            <IconifyIcon icon="lucide:folder-kanban" />
            <div>
              <span class="sa-control__field-heading">
                <span>当前项目域</span>
                <em title="项目域由 URL QueryString 中的 project 参数决定，控制台只加载该项目下的配置、工具、技能、记忆和运行轨迹。">项目参数</em>
              </span>
              <b>{{ project }}</b>
              <span>由 URL 参数 {{ projectQueryText }} 指定，仅展示此项目相关资产</span>
            </div>
          </div>
          <label class="sa-control__profile">
            <span>
              Agent 配置
              <em title="Agent 配置是工作模式，不直接授予权限；工具调用仍由 RBAC、RLS 和审批控制。">工作模式</em>
            </span>
            <select :value="profileKey" @change="onProfileChange">
              <option value="">项目默认 Agent</option>
              <option v-for="item in availableProfiles" :key="item.key" :value="item.key">
                {{ item.name }}
              </option>
            </select>
          </label>
        </div>
      </header>

      <div class="sa-control__body">
        <aside class="sa-control__sidebar" aria-label="VangoAgent 控制台分区导航">
          <section
            v-for="section in navigationSections"
            :key="section.key"
            class="sa-control__nav-section"
            :class="{ 'sa-control__nav-section--active': activeSection === section.key }"
          >
            <header class="sa-control__nav-heading">
              <IconifyIcon :icon="section.icon" />
              <div>
                <b>{{ section.label }}</b>
                <span>{{ section.desc }}</span>
              </div>
            </header>
            <button
              v-for="view in section.items"
              :key="view.key"
              type="button"
              class="sa-control__tab"
              :class="{ 'sa-control__tab--on': activeView === view.key }"
              :title="view.tip"
              @click="onViewChange(view.key)"
            >
              <IconifyIcon :icon="view.icon" />
              <span>{{ view.label }}</span>
            </button>
          </section>
        </aside>

        <div class="sa-control__main">
          <div v-if="errorEntries.length > 0" class="sa-control__errors">
            <div v-for="[scope, text] in errorEntries" :key="scope">
              <b>{{ scope }}</b>
              <span>{{ text }}</span>
            </div>
          </div>

          <div v-if="loading" class="sa-control__loading">加载控制台摘要...</div>
          <div
            v-if="activeView === 'overview'"
            class="sa-control__truth-state"
            :data-tone="overviewGate.tone"
            data-testid="control-overview-truth-state"
            role="status"
          >
            概览数据状态:{{ overviewGate.label }}({{ overviewTruthState }})
          </div>
          <div
            v-if="activeView === 'overview'"
            class="sa-control__truth-state"
            data-testid="control-overview-applied-scope"
          >
            概览响应作用域:{{ overviewAppliedScope }}
          </div>

          <main :aria-busy="loading">
        <section class="sa-view-intro">
          <div>
            <span class="sa-view-intro__eyebrow">当前视图</span>
            <h2>{{ activeViewMeta.title }}</h2>
            <p>{{ activeViewMeta.desc }}</p>
          </div>
          <div class="sa-view-intro__scope">
            <span>项目：{{ project }}</span>
            <span>Agent：{{ activeProfileLabel }}</span>
            <span>授权源：{{ readableSource(authzSource || 'runtime') }}</span>
            <span v-if="activeViewRefreshing">局部刷新中</span>
          </div>
        </section>

        <section v-if="activeListAuditTexts.length > 0" class="sa-list-audit" aria-label="列表数据范围">
          <span v-for="item in activeListAuditTexts" :key="item.id" :title="item.text">
            <b>{{ item.label }}</b>
            <em>{{ item.text }}</em>
          </span>
        </section>

        <section v-if="activeView === 'overview'" class="sa-overview">
          <article
            class="sa-risk-strip"
            :class="`sa-risk-strip--${cockpitRiskItems[0]?.tone || 'unknown'}`"
          >
            <div>
              <span>最高风险</span>
              <h3>{{ cockpitRiskItems[0]?.label || '未知' }}</h3>
              <p>{{ cockpitRiskItems[0]?.detail || '-' }}</p>
            </div>
            <button type="button" class="sa-mini-btn" @click="openView(cockpitRiskItems[0]?.view || 'overview')">
              <IconifyIcon icon="lucide:arrow-right" />
              定位
            </button>
          </article>

          <section class="sa-cockpit-kpis" aria-label="VangoAgent 驾驶舱 KPI">
            <button
              v-for="item in cockpitKpis"
              :key="item.label"
              type="button"
              class="sa-cockpit-kpi"
              :class="`sa-cockpit-kpi--${item.tone}`"
              @click="openView(item.view)"
            >
              <IconifyIcon :icon="item.icon" />
              <span>{{ item.label }}</span>
              <b>{{ item.value }}</b>
              <em>{{ item.detail }}</em>
            </button>
          </section>

          <section class="sa-cockpit-lanes">
            <article class="sa-cockpit-panel">
              <header>
                <span>待办队列</span>
                <b>{{ overviewGate.blocked ? '—' : cockpitTodoItems.reduce((total, item) => total + Number(item.value || 0), 0) }}</b>
              </header>
              <button
                v-for="item in cockpitTodoItems"
                :key="item.label"
                type="button"
                class="sa-cockpit-row"
                @click="openView(item.view)"
              >
                <span>{{ item.label }}</span>
                <b :class="`sa-status sa-status--${item.tone === 'warning' ? 'warning' : 'ok'}`">{{ item.value }}</b>
              </button>
            </article>
            <article class="sa-cockpit-panel">
              <header>
                <span>最近异常</span>
                <b>{{ cockpitFailedRunCount }}</b>
              </header>
              <button
                v-for="item in cockpitAnomalyItems"
                :key="item.label"
                type="button"
                class="sa-cockpit-row"
                @click="openView(item.view)"
              >
                <span>{{ item.label }}</span>
                <b>{{ item.value }}</b>
                <em>{{ item.detail }}</em>
              </button>
            </article>
            <article class="sa-cockpit-panel sa-cockpit-panel--wide">
              <header>
                <span>资产健康矩阵</span>
                <b>{{ cockpitAssetHealth.length }}</b>
              </header>
              <div class="sa-asset-matrix">
                <button
                  v-for="item in cockpitAssetHealth"
                  :key="item.label"
                  type="button"
                  @click="openView(item.view)"
                >
                  <span>{{ item.label }}</span>
                  <b>{{ item.value }}</b>
                  <em>{{ item.status }}</em>
                </button>
              </div>
            </article>
          </section>

          <div class="sa-control__grid">
          <article class="sa-control-card">
            <div class="sa-control-card__head">
              <span>网关服务</span>
              <b :class="`sa-status sa-status--${statusTone(health?.ok)}`">
                {{ statusText(health?.ok) }}
              </b>
            </div>
            <p class="sa-control-card__hint">VangoAgent 后端网关状态，包含模型注册表和当前默认模型。</p>
            <dl class="sa-control-card__kv">
              <div>
                <dt>默认模型</dt>
                <dd>{{ health?.model || '未返回' }}</dd>
              </div>
              <div>
                <dt>模型注册表</dt>
                <dd>{{ modelRegistryLabel }}</dd>
              </div>
              <div>
                <dt>授权源</dt>
                <dd>{{ readableSource(authzSource || 'runtime') }}</dd>
              </div>
            </dl>
          </article>

          <article class="sa-control-card">
            <div class="sa-control-card__head">
              <span>上线就绪度</span>
              <b :class="`sa-status sa-status--${statusTone(ready?.ok)}`">
                {{ statusText(ready?.ok) }}
              </b>
            </div>
            <p class="sa-control-card__hint">就绪度用于判断服务依赖是否足以接收生产请求，不等同于单纯存活。</p>
            <div v-if="readyDependencies.length > 0" class="sa-control-card__list">
              <div v-for="[name, value] in readyDependencies" :key="name" class="sa-ready-row">
                <div class="sa-ready-row__main">
                  <span>{{ name }}</span>
                  <b
                    v-if="shouldShowDependencyStatus(value)"
                    :class="`sa-status sa-status--${dependencyTone(value)}`"
                  >
                    {{ dependencyStatus(value) }}
                  </b>
                </div>
                <div v-if="dependencyDetails(value).length > 0" class="sa-ready-row__details">
                  <span v-for="detail in dependencyDetails(value)" :key="detail">{{ detail }}</span>
                </div>
              </div>
            </div>
            <p v-else class="sa-control-card__empty">暂无依赖详情</p>
          </article>

          <article class="sa-control-card">
            <div class="sa-control-card__head">
              <span>Agent 配置</span>
              <b>{{ availableProfiles.length }}</b>
            </div>
            <p class="sa-control-card__hint">Agent 配置决定业务 Agent 的默认模型、技能、工具边界和数据域。</p>
            <dl class="sa-control-card__kv">
              <div>
                <dt>当前 Agent</dt>
                <dd>{{ activeProfile?.name || '项目默认 Agent' }}</dd>
              </div>
              <div>
                <dt>模型</dt>
                <dd>{{ activeProfile?.default_model || '默认模型' }}</dd>
              </div>
              <div>
                <dt>默认技能</dt>
                <dd>{{ activeProfile?.default_skill || '默认技能' }}</dd>
              </div>
              <div>
                <dt>可用工具</dt>
                <dd>{{ activeProfile?.available_tool_names?.length || 0 }}</dd>
              </div>
            </dl>
            <button class="sa-card-link" type="button" @click="openView('profiles')">查看 Agent 配置</button>
          </article>

          <article class="sa-control-card">
            <div class="sa-control-card__head">
              <span>工具目录</span>
              <b>{{ toolCatalog.length }}</b>
            </div>
            <p class="sa-control-card__hint">统计 RBAC 过滤后的用户级可见工具，包含内置工具和已启用 MCP 工具。</p>
            <div class="sa-control-card__metrics">
              <div>
                <span>需审批</span>
                <b>{{ toolApprovalCount }}</b>
              </div>
              <div v-for="[risk, count] in toolRiskEntries" :key="risk">
                <span>{{ readableRisk(risk) }}</span>
                <b>{{ count }}</b>
              </div>
            </div>
            <button class="sa-card-link" type="button" @click="openView('tools')">查看工具目录</button>
          </article>

          <article class="sa-control-card">
            <div class="sa-control-card__head">
              <span>MCP 服务</span>
              <b>{{ filteredMcpServers.length }}</b>
            </div>
            <p class="sa-control-card__hint">展示已注册 MCP 服务的启停、健康和工具暴露情况。</p>
            <div v-if="mcpStatusEntries.length > 0" class="sa-control-card__metrics">
              <div v-for="[status, count] in mcpStatusEntries" :key="status">
                <span>{{ readableStatus(status) }}</span>
                <b>{{ count }}</b>
              </div>
            </div>
            <p v-else class="sa-control-card__empty">暂无 MCP 服务</p>
            <button class="sa-card-link" type="button" @click="openView('mcp')">查看 MCP 服务</button>
          </article>

          <article class="sa-control-card">
            <div class="sa-control-card__head">
              <span>技能 / 扩展包</span>
              <b>{{ skillCatalog.length }} / {{ extensionPackages.length }}</b>
            </div>
            <p class="sa-control-card__hint">技能影响上下文和工具收窄；扩展包是静态扩展登记。</p>
            <div class="sa-control-card__split">
              <div>
                <span>扩展包</span>
                <p v-if="packageStatusEntries.length === 0">暂无</p>
                <p v-for="[status, count] in packageStatusEntries" :key="status">
                  {{ readableStatus(status) }}: {{ count }}
                </p>
              </div>
              <div>
                <span>技能</span>
                <p v-if="skillStatusEntries.length === 0">暂无</p>
                <p v-for="[status, count] in skillStatusEntries" :key="status">
                  {{ readableStatus(status) }}: {{ count }}
                </p>
              </div>
            </div>
            <button class="sa-card-link" type="button" @click="openView('skills')">查看技能与扩展包</button>
          </article>
          <article class="sa-control-card">
            <div class="sa-control-card__head">
              <span>治理门禁</span>
              <b>{{ governanceStatus ? '关闭开放入口' : '未知' }}</b>
            </div>
            <p class="sa-control-card__hint">控制面闭环状态：审批、预算、SecretRef、MCP 适配器门禁和禁用能力。</p>
            <div class="sa-control-card__metrics">
              <div>
                <span>待审批</span>
                <b>{{ approvalSummary.pending || 0 }}</b>
              </div>
              <div>
                <span>缺少密钥</span>
                <b>{{ governanceStatus?.secrets?.missing ?? 0 }}</b>
              </div>
              <div>
                <span>缺少适配器</span>
                <b>{{ mcpGateSummary.missingApprovalAdapter }}</b>
              </div>
            </div>
            <div class="sa-row__chips">
              <span v-for="[key, value] in governanceHardEntries" :key="key">
                {{ readableKey(key) }}: {{ value ? '开放' : '关闭' }}
              </span>
            </div>
            <button class="sa-card-link" type="button" @click="openView('budget')">查看预算与密钥引用</button>
          </article>
          <article class="sa-control-card">
            <div class="sa-control-card__head">
              <span>生产就绪度</span>
              <b>{{ readableStatus(p1CloseReadiness.decision) }}</b>
            </div>
            <p class="sa-control-card__hint">统一展示 RAGFlow、HTTP MCP、技能、记忆、沙箱、配置和 PG 迁移的生产就绪度。</p>
            <div class="sa-control-card__metrics">
              <div>
                <span>失败门禁</span>
                <b>{{ p1CloseFailedGates.length }}</b>
              </div>
              <div>
                <span>受限生产</span>
                <b>{{ p1CloseReadiness.limited_production_allowed ? '开放' : '关闭' }}</b>
              </div>
              <div>
                <span>仅灰度</span>
                <b>{{ booleanText(p1CloseReadiness.gray_or_beta_only) }}</b>
              </div>
            </div>
            <div class="sa-row__chips">
              <span v-for="[key, value] in p1CloseGateEntries" :key="`p1-close:${key}`">
                {{ readableKey(key) }}: {{ value ? '通过' : '阻断' }}
              </span>
            </div>
            <p v-if="p1CloseReadiness.decision_reason" class="sa-control-card__empty">
              {{ p1CloseReadiness.decision_reason }}
            </p>
            <button class="sa-card-link" type="button" @click="openView('rag')">查看 RAG 证据</button>
          </article>
          <article class="sa-control-card">
            <div class="sa-control-card__head">
              <span>沙箱 / SSRF</span>
              <b>{{ sandboxSummary?.schema_version ? '默认关闭' : '未知' }}</b>
            </div>
            <p class="sa-control-card__hint">沙箱配置、端点白名单、私有网络与元数据端点的默认阻断状态。</p>
            <div class="sa-control-card__metrics">
              <div v-for="[key, value] in sandboxToolEntries" :key="`sandbox-tool:${key}`">
                <span>{{ readableKey(key) }}</span>
                <b>{{ value }}</b>
              </div>
            </div>
            <div class="sa-row__chips">
              <span v-for="[key, value] in sandboxNetworkEntries" :key="`sandbox-net:${key}`">
                {{ readableKey(key) }}: {{ value ? '开启' : '关闭' }}
              </span>
            </div>
            <button class="sa-card-link" type="button" @click="openView('tools')">查看沙箱声明</button>
          </article>
          <article class="sa-control-card">
            <div class="sa-control-card__head">
              <span>灰度与供应链</span>
              <b>{{ httpOauthMcpBeta?.beta_enabled ? '灰度' : '关闭' }}</b>
            </div>
            <p class="sa-control-card__hint">HTTP/OAuth MCP 灰度和技能提案门禁保持管理员审计与默认关闭。</p>
            <div class="sa-control-card__metrics">
              <div v-for="[key, value] in httpOauthMcpBetaSummaryEntries" :key="`http-mcp:${key}`">
                <span>{{ readableKey(key) }}</span>
                <b>{{ value }}</b>
              </div>
            </div>
            <div class="sa-row__chips">
              <span>生产：{{ httpOauthMcpBeta?.production_enabled ? '开放' : '关闭' }}</span>
              <span>待审技能：{{ skillSupplyChainSummary.pending_review ?? 0 }}</span>
              <span>已隔离：{{ skillSupplyChainSummary.quarantined ?? 0 }}</span>
              <span>社区自动安装：{{ skillSupplyChainSummary.community_auto_install_open ? '开放' : '关闭' }}</span>
            </div>
            <button class="sa-card-link" type="button" @click="openView('skills')">查看技能供应链</button>
          </article>
          <article class="sa-control-card">
            <div class="sa-control-card__head">
              <span>记忆治理</span>
              <b>{{ memoryGovernance?.pending_review ? '待审' : '已治理' }}</b>
            </div>
            <p class="sa-control-card__hint">已审批且有范围的记忆注入会进入追踪证据，但不会导出记忆正文。</p>
            <div class="sa-control-card__metrics">
              <div>
                <span>可见</span>
                <b>{{ memoryGovernanceSummary.total ?? memories.length }}</b>
              </div>
              <div>
                <span>待审</span>
                <b>{{ memoryGovernance?.pending_review ?? 0 }}</b>
              </div>
              <div>
                <span>自动提交</span>
                <b>{{ memoryPolicy.automatic_memory_committed_without_approval ? '开放' : '关闭' }}</b>
              </div>
            </div>
            <button class="sa-card-link" type="button" @click="openView('memory')">查看记忆</button>
          </article>
          </div>
        </section>

        <section v-else-if="activeView === 'profiles'" class="sa-panel">
          <div class="sa-panel-toolbar">
            <div>
              <h3>可用 Agent 配置</h3>
              <p>仅展示当前用户在所选项目下可见的 Agent 配置；切换配置会影响工具目录、技能、记忆和运行轨迹过滤。</p>
            </div>
            <button class="sa-mini-btn" type="button" @click="openChat">
              <IconifyIcon icon="lucide:message-square" />
              进入对话
            </button>
          </div>
          <article class="sa-table-section">
            <div class="sa-table-controls">
              <input v-model="profileSearch" placeholder="搜索 Agent 配置、模型、数据域" type="search" />
              <span>当前窗口：{{ visibleProfiles.length }} / {{ availableProfiles.length }}</span>
            </div>
            <ProfileGrid table-title="Agent 配置">
              <template #profileScope="{ row }">
                <span>工具 {{ row.available_tool_names?.length || 0 }} / 技能 {{ row.available_skill_names?.length || 0 }} / 扩展 {{ row.available_extension_packages?.length || 0 }}</span>
              </template>
              <template #actions="{ row }">
                <TableAction :actions="profileRowActions(row)" />
              </template>
            </ProfileGrid>
            <div v-if="visibleProfiles.length === 0" class="sa-empty">暂无匹配的 Agent 配置</div>
          </article>
        </section>

        <section v-else-if="activeView === 'tools'" class="sa-panel">
          <div class="sa-panel-toolbar">
            <div>
              <h3>用户级可见工具</h3>
              <p>经过项目、Agent 配置和 RBAC 过滤后的工具目录；目录可见不代表绕过审批或数据隔离。</p>
            </div>
            <button class="sa-mini-btn" type="button" @click="openView('skills')">
              <IconifyIcon icon="lucide:blocks" />
              查看关联技能
            </button>
          </div>
          <article class="sa-table-section">
            <div class="sa-table-controls">
              <input v-model="assetSearch" placeholder="搜索工具、权限码、技能、MCP" type="search" />
              <select v-model="toolRiskFilter">
                <option value="">全部风险</option>
                <option value="high">高风险</option>
                <option value="medium">中风险</option>
                <option value="low">低风险</option>
              </select>
              <select v-model="toolApprovalFilter">
                <option value="">全部审批</option>
                <option value="required">需要审批</option>
                <option value="none">无需审批</option>
              </select>
              <select v-model="toolSourceFilter">
                <option value="">全部来源</option>
                <option v-for="source in toolSourceOptions" :key="source" :value="source">
                  {{ readableSource(source) }}
                </option>
              </select>
              <select v-model="toolMcpServerFilter">
                <option value="">全部 MCP</option>
                <option v-for="server in toolMcpServerOptions" :key="server" :value="server">
                  {{ server }}
                </option>
              </select>
              <span>当前窗口：{{ visibleTools.length }} / {{ toolCatalog.length }}</span>
            </div>
            <ToolGrid table-title="工具目录">
              <template #risk="{ row }">
                <ATag :color="controlStatusTagColor(row.risk_level)">
                  {{ readableRisk(row.risk_level) }}
                </ATag>
              </template>
              <template #approval="{ row }">
                <ATag :color="row.requires_approval ? 'warning' : 'success'">
                  {{ row.requires_approval ? '需要' : '无需' }}
                </ATag>
              </template>
              <template #sandbox="{ row }">
                <span>{{ row.sandbox_profile || '无' }} / {{ row.network_access || '无网络' }}</span>
              </template>
              <template #actions="{ row }">
                <TableAction :actions="toolRowActions(row)" />
              </template>
            </ToolGrid>
            <div v-if="visibleTools.length === 0" class="sa-empty">暂无匹配的工具</div>
          </article>
        </section>

        <section v-else-if="activeView === 'mcp'" class="sa-panel">
          <div class="sa-panel-toolbar">
            <div>
              <h3>MCP 服务注册表</h3>
              <p>当前仅展示已配置的 stdio/http MCP 服务状态；工具是否可调用仍取决于信任级别、命令白名单和 RBAC 映射。</p>
            </div>
            <button class="sa-mini-btn" type="button" :disabled="!!adminBusy" @click="onMcpRuntimeRefresh">
              <IconifyIcon icon="lucide:refresh-cw" />
              刷新运行时
            </button>
            <button class="sa-mini-btn" type="button" @click="openView('tools')">
              <IconifyIcon icon="lucide:wrench" />
              查看 MCP 工具
            </button>
          </div>
          <div v-if="filteredMcpServers.length === 0" class="sa-empty">暂无 MCP 服务</div>
          <article class="sa-table-section">
            <div class="sa-table-controls">
              <input v-model="mcpSearch" placeholder="搜索 MCP 服务、工具、错误" type="search" />
              <select v-model="mcpTransportFilter">
                <option value="">全部连接方式</option>
                <option value="stdio">stdio</option>
                <option value="http">http</option>
              </select>
              <select v-model="mcpStatusFilter">
                <option value="">全部健康状态</option>
                <option value="healthy">健康</option>
                <option value="ready">就绪</option>
                <option value="error">异常</option>
                <option value="disabled">已停用</option>
              </select>
              <span>当前窗口：{{ visibleMcpServers.length }} / {{ filteredMcpServers.length }}</span>
            </div>
            <McpServerGrid table-title="MCP 服务">
              <template #status="{ row }">
                <ATag :color="controlStatusTagColor(row.health?.status)">
                  {{ readableStatus(row.health?.status) }}
                </ATag>
              </template>
              <template #runtime="{ row }">
                <span>{{ readableStatus(row.runtime?.status || 'not_called') }} / 熔断 {{ booleanText(row.runtime?.runtime_kill_switch) }}</span>
              </template>
              <template #actions="{ row }">
                <TableAction :actions="mcpServerRowActions(row)" />
              </template>
            </McpServerGrid>
            <div v-if="visibleMcpServers.length === 0" class="sa-empty">暂无匹配的 MCP 服务</div>
          </article>
          <h3 class="sa-subtitle">MCP 工具门禁</h3>
          <div class="sa-control-card__metrics">
            <div>
              <span>需要审批</span>
              <b>{{ mcpGateSummary.requiresApproval }}</b>
            </div>
            <div>
              <span>写入/高风险</span>
              <b>{{ mcpGateSummary.writeOrHighRisk }}</b>
            </div>
            <div>
              <span>缺少适配器</span>
              <b>{{ mcpGateSummary.missingApprovalAdapter }}</b>
            </div>
          </div>
          <article class="sa-table-section">
            <div class="sa-table-controls">
              <select v-model="mcpToolRiskFilter">
                <option value="">全部工具风险</option>
                <option value="high">高风险</option>
                <option value="medium">中风险</option>
                <option value="low">低风险</option>
              </select>
              <span>当前窗口：{{ visibleMcpTools.length }} / {{ adminMcpTools.length }}</span>
            </div>
            <McpToolGrid table-title="MCP 工具门禁">
              <template #status="{ row }">
                <ATag :color="row.enabled === false ? 'error' : 'success'">
                  {{ row.enabled === false ? '已停用' : '已启用' }}
                </ATag>
              </template>
              <template #risk="{ row }">
                <ATag :color="controlStatusTagColor(row.risk_level)">
                  {{ readableRisk(row.risk_level) }}
                </ATag>
              </template>
              <template #approval="{ row }">
                <ATag :color="row.requires_approval ? 'warning' : 'success'">
                  {{ row.requires_approval ? '需要' : '无需' }}
                </ATag>
              </template>
              <template #sandbox="{ row }">
                <span>{{ row.sandbox_profile || '缺失' }} / {{ row.network_access || '无' }}</span>
              </template>
              <template #actions="{ row }">
                <TableAction :actions="mcpToolRowActions(row)" />
              </template>
            </McpToolGrid>
            <div v-if="visibleMcpTools.length === 0" class="sa-empty">暂无匹配的 MCP 工具门禁数据</div>
          </article>
        </section>

        <section v-else-if="activeView === 'skills'" class="sa-panel">
          <div class="sa-panel-toolbar">
            <div>
              <h3>扩展包与技能</h3>
              <p>扩展包是静态扩展登记；技能负责注入受控上下文和收窄工具，不是权限授权源。</p>
            </div>
            <div class="sa-panel-actions">
              <button
                class="sa-mini-btn"
                type="button"
                :disabled="skillBusy"
                @click="triggerSkillUpload"
              >
                <IconifyIcon icon="lucide:upload" />
                上传技能
              </button>
              <button
                class="sa-mini-btn"
                type="button"
                :disabled="skillBusy"
                @click="onReloadSkills"
              >
                <IconifyIcon icon="lucide:refresh-cw" />
                重载
              </button>
              <button class="sa-mini-btn" type="button" @click="openView('tools')">
                <IconifyIcon icon="lucide:wrench" />
                查看工具
              </button>
            </div>
            <input
              ref="skillFileInput"
              accept=".skill,.zip,application/zip"
              style="display: none"
              type="file"
              @change="onSkillFileChange"
            />
          </div>
          <div class="sa-row__chips">
            <span v-for="[key, value] in skillSupplyChainEntries" :key="`skill-supply:${key}`">
              {{ readableKey(key) }}: {{ scalarStatus(value) }}
            </span>
          </div>
          <article class="sa-boundary">
            <div class="sa-row__main">
              <div>
                <b>技能提案队列</b>
                <code>扫描 / 差异 / 批准 / 拒绝 / 隔离 / 回滚</code>
              </div>
              <div class="sa-panel-actions">
                <button class="sa-mini-btn" type="button" @click="refreshSkillProposals">
                  <IconifyIcon icon="lucide:refresh-cw" />
                  刷新
                </button>
                <button
                  v-if="canManageGovernance"
                  class="sa-mini-btn"
                  type="button"
                  :disabled="!!adminBusy"
                  @click="onSkillQuarantineCleanup"
                >
                  <IconifyIcon icon="lucide:trash-2" />
                  清理隔离
                </button>
              </div>
            </div>
            <div class="sa-row__chips">
              <span v-for="[key, value] in skillProposalSummaryEntries" :key="`skill-proposal-summary:${key}`">
                {{ readableKey(key) }}: {{ scalarStatus(value) }}
              </span>
            </div>
            <article class="sa-table-section">
              <div class="sa-table-controls">
                <input v-model="skillSearch" placeholder="搜索技能、扩展包、提案 ID" type="search" />
                <select v-model="proposalStatusFilter">
                  <option value="">全部提案状态</option>
                  <option value="pending_review">待审查</option>
                  <option value="installed">已安装</option>
                  <option value="rejected">已拒绝</option>
                  <option value="quarantined">已隔离</option>
                </select>
                <span>当前窗口：{{ visibleSkillProposals.length }} / {{ skillProposals.length }}</span>
              </div>
              <SkillProposalGrid table-title="技能提案队列">
                <template #status="{ row }">
                  <ATag :color="controlStatusTagColor(row.status)">
                    {{ readableStatus(row.status) }}
                  </ATag>
                </template>
                <template #scan="{ row }">
                  <span>签名 {{ readableStatus(row.scan?.signature?.status || 'unsigned') }} / 阻断 {{ row.scan?.blockers?.length ?? 0 }} / 警告 {{ row.scan?.warnings?.length ?? 0 }}</span>
                </template>
                <template #actions="{ row }">
                  <TableAction :actions="skillProposalRowActions(row)" />
                </template>
              </SkillProposalGrid>
              <div v-if="visibleSkillProposals.length === 0" class="sa-empty">暂无匹配的技能提案</div>
            </article>
            <article v-if="skillProposalDiff" class="sa-row">
              <div class="sa-row__main">
                <div>
                  <b>提案差异</b>
                  <code>{{ skillProposalDiff.proposal_id || '-' }}</code>
                </div>
                <span>包含内容：{{ booleanText(skillProposalDiff.content_included) }}</span>
              </div>
              <div class="sa-row__chips">
                <span v-for="field in skillProposalDiff.fields || []" :key="field.field">
                  {{ field.field }}: {{ field.changed ? '已变化' : '未变化' }}
                </span>
                <span>文件变更：{{ skillProposalDiff.file_changes?.length ?? 0 }}</span>
                <span>文件哈希：{{ skillProposalDiff.file_hashes?.length ?? 0 }}</span>
                <span>差异截断：{{ booleanText(skillProposalDiff.diff_truncated) }}</span>
              </div>
              <p>扫描：{{ jsonPreview(skillProposalDiff.scan) }}</p>
              <pre v-if="skillProposalDiff.skill_md_unified_diff" class="sa-code-block">{{ skillProposalDiff.skill_md_unified_diff }}</pre>
            </article>
          </article>
          <div v-if="extensionPackages.length === 0 && skillCatalog.length === 0" class="sa-empty">
            暂无可用技能或扩展包
          </div>
          <h3 v-if="extensionPackages.length > 0" class="sa-subtitle">扩展包</h3>
          <article v-if="extensionPackages.length > 0" class="sa-table-section">
            <div class="sa-table-controls">
              <select v-model="packageStatusFilter">
                <option value="">全部扩展包状态</option>
                <option value="enabled">已启用</option>
                <option value="disabled">已停用</option>
              </select>
              <span>当前窗口：{{ visibleExtensionPackages.length }} / {{ extensionPackages.length }}</span>
            </div>
            <PackageGrid table-title="扩展包">
              <template #status="{ row }">
                <ATag :color="controlStatusTagColor(row.status || (row.enabled === false ? 'disabled' : 'enabled'))">
                  {{ readableStatus(row.status || (row.enabled === false ? 'disabled' : 'enabled')) }}
                </ATag>
              </template>
              <template #risk="{ row }">
                <ATag :color="controlStatusTagColor(row.risk_level)">
                  {{ readableRisk(row.risk_level) }}
                </ATag>
              </template>
              <template #packageScope="{ row }">
                <span>技能 {{ row.skills?.length || 0 }} / 工具 {{ row.tools?.length || 0 }}</span>
              </template>
              <template #actions="{ row }">
                <TableAction :actions="packageRowActions(row)" />
              </template>
            </PackageGrid>
            <div v-if="visibleExtensionPackages.length === 0" class="sa-empty">暂无匹配的扩展包</div>
          </article>
          <h3 v-if="skillCatalog.length > 0" class="sa-subtitle">技能</h3>
          <article v-if="skillCatalog.length > 0" class="sa-table-section">
            <div class="sa-table-controls">
              <select v-model="skillStatusFilter">
                <option value="">全部技能状态</option>
                <option value="enabled">已启用</option>
                <option value="disabled">已停用</option>
              </select>
              <span>当前窗口：{{ visibleSkills.length }} / {{ skillCatalog.length }}</span>
            </div>
            <SkillGrid table-title="技能">
              <template #status="{ row }">
                <ATag :color="row.enabled === false ? 'error' : 'success'">
                  {{ row.enabled === false ? '已停用' : '已启用' }}
                </ATag>
              </template>
              <template #risk="{ row }">
                <ATag :color="controlStatusTagColor(row.risk_level)">
                  {{ readableRisk(row.risk_level) }}
                </ATag>
              </template>
              <template #actions="{ row }">
                <TableAction :actions="skillRowActions(row)" />
              </template>
            </SkillGrid>
            <div v-if="visibleSkills.length === 0" class="sa-empty">暂无匹配的技能</div>
          </article>
        </section>

        <section v-else-if="activeView === 'memory'" class="sa-panel">
          <div class="sa-panel-toolbar">
            <div>
              <h3>记忆条目</h3>
              <p>按当前用户、项目和 Agent 配置读取可见记忆；支持审查、搜索、删除和导出。</p>
            </div>
            <div class="sa-run-filter">
              <input v-model="memorySearchQuery" placeholder="搜索记忆" @keydown.enter="refreshMemory" />
              <button type="button" class="sa-mini-btn" @click="refreshMemory">
                <IconifyIcon icon="lucide:search" />
                搜索
              </button>
              <button type="button" class="sa-mini-btn" @click="refreshMemory">
                <IconifyIcon icon="lucide:refresh-cw" />
                刷新
              </button>
            </div>
          </div>
          <p class="sa-note">记忆治理已启用：自动候选进入待审、威胁扫描、不可信注入阻断、TTL、召回统计和软删除审计均会保留证据。</p>
          <article v-if="memoryExport" class="sa-boundary">
            <div class="sa-row__main">
              <div>
                <b>记忆导出</b>
                <code>{{ memoryExport.schema_version || 'memory-export' }}</code>
              </div>
              <span>{{ memoryExport.memory_count ?? 0 }} 条</span>
            </div>
            <div class="sa-row__chips">
              <span>用户：{{ memoryExport.user_id || '-' }}</span>
              <span>项目：{{ memoryExport.project || project }}</span>
              <span>包含内容：{{ scalarStatus(memoryExport.content_included) }}</span>
            </div>
          </article>
          <article class="sa-boundary">
            <div class="sa-row__main">
              <div>
                <b>记忆审查队列</b>
                <code>pending_review / approve / reject</code>
              </div>
              <button class="sa-mini-btn" type="button" @click="refreshMemoryReview">
                <IconifyIcon icon="lucide:refresh-cw" />
                刷新
              </button>
            </div>
            <div class="sa-row__chips">
              <span v-for="[key, value] in memoryReviewSummaryEntries" :key="`memory-review:${key}`">
                {{ readableKey(key) }}: {{ scalarStatus(value) }}
              </span>
            </div>
            <article class="sa-table-section">
              <div class="sa-table-controls">
                <select v-model="memoryReviewStatusFilter">
                  <option value="">全部审查状态</option>
                  <option value="pending_review">待审查</option>
                  <option value="approved">已批准</option>
                  <option value="rejected">已拒绝</option>
                </select>
                <span>当前窗口：{{ visibleMemoryReview.length }} / {{ memoryReview.length }}</span>
              </div>
              <MemoryReviewGrid table-title="记忆审查队列">
                <template #status="{ row }">
                  <ATag :color="controlStatusTagColor(row.status || 'pending_review')">
                    {{ readableStatus(row.status || 'pending_review') }}
                  </ATag>
                </template>
                <template #actions="{ row }">
                  <TableAction :actions="memoryReviewRowActions(row)" />
                </template>
              </MemoryReviewGrid>
              <div v-if="visibleMemoryReview.length === 0" class="sa-empty">暂无匹配的待审记忆</div>
            </article>
          </article>
          <article class="sa-table-section">
            <div class="sa-row__main">
              <div>
                <b>记忆列表</b>
                <code>content redacted / metadata only</code>
              </div>
            </div>
            <div class="sa-table-controls">
              <select v-model="memoryStatusFilter">
                <option value="">全部记忆状态</option>
                <option value="approved">已批准</option>
                <option value="rejected">已拒绝</option>
                <option value="deleted">已删除</option>
              </select>
              <span>当前窗口：{{ visibleMemories.length }} / {{ memories.length }}</span>
            </div>
            <MemoryGrid table-title="记忆列表">
              <template #status="{ row }">
                <ATag :color="controlStatusTagColor(row.status || 'approved')">
                  {{ row.expired ? '已过期' : readableStatus(row.status || 'approved') }}
                </ATag>
              </template>
              <template #actions="{ row }">
                <TableAction :actions="memoryRowActions(row)" />
              </template>
            </MemoryGrid>
            <div v-if="visibleMemories.length === 0" class="sa-empty">暂无匹配的记忆</div>
          </article>
        </section>

        <section v-else-if="activeView === 'runs'" class="sa-panel">
          <div class="sa-panel-toolbar">
            <div>
              <h3>RunTrace 时间线</h3>
              <p>输入会话 ID 后读取运行事件；从对话页跳转时会自动带入当前会话。</p>
            </div>
            <div class="sa-run-filter">
              <input v-model="conversationId" placeholder="会话 ID" @keydown.enter="loadTrace" />
              <button type="button" class="sa-mini-btn" @click="loadTrace">加载</button>
              <button
                type="button"
                class="sa-mini-btn"
                :disabled="!conversationId && !selectedRunId"
                title="导出脱敏运行证据"
                @click="selectedRunId ? loadRunEvidence() : loadEvidence()"
              >
                <IconifyIcon icon="lucide:file-down" />
                导出证据
              </button>
            </div>
          </div>
          <article class="sa-boundary">
            <div class="sa-row__main">
              <div>
                <b>全局运行检索</b>
                <code>管理员摘要，不含载荷正文</code>
              </div>
              <button class="sa-mini-btn" type="button" @click="loadRunExplorer">
                <IconifyIcon icon="lucide:search" />
                搜索
              </button>
            </div>
            <div class="sa-run-filter sa-run-filter--wide">
              <input v-model="runFilterRunId" placeholder="运行 ID（run_id）" @keydown.enter="loadRunExplorer" />
              <input v-model="runFilterUser" placeholder="用户 ID（user_id）" @keydown.enter="loadRunExplorer" />
              <input v-model="runFilterEventType" placeholder="事件类型（event_type）" @keydown.enter="loadRunExplorer" />
              <select v-model="runStatusFilter">
                <option value="">全部运行状态</option>
                <option value="succeeded">成功</option>
                <option value="failed">失败</option>
                <option value="running">运行中</option>
                <option value="error">异常</option>
              </select>
            </div>
            <div class="sa-row__chips">
              <span v-for="[key, value] in runSummaryEntries" :key="`run-summary:${key}`">
                {{ readableKey(key) }}: {{ scalarStatus(value) }}
              </span>
            </div>
            <RunSummaryGrid table-title="运行排障">
              <template #status="{ row }">
                <ATag :color="controlStatusTagColor(row.status || 'unknown')">
                  {{ readableStatus(row.status || 'unknown') }}
                </ATag>
              </template>
              <template #actions="{ row }">
                <TableAction :actions="runSummaryRowActions(row)" />
              </template>
            </RunSummaryGrid>
            <div v-if="visibleRunSummaries.length === 0" class="sa-empty">没有匹配的运行记录</div>
          </article>
          <p class="sa-note">全局运行检索只展示摘要；事件与证据仍通过受控 run/conversation API 读取。</p>
          <div v-if="observabilityFamilyEntries.length > 0" class="sa-control-card__metrics">
            <div v-for="[family, count] in observabilityFamilyEntries" :key="family">
              <span>{{ readableKey(family) }}</span>
              <b>{{ count }}</b>
            </div>
          </div>
          <div v-if="observabilityRagEntries.length > 0" class="sa-row__chips">
            <span v-for="[key, value] in observabilityRagEntries" :key="key">
              RAG {{ key }}: {{ value }}
            </span>
          </div>
          <article v-if="evidenceExport" class="sa-row">
            <div class="sa-row__main">
              <div>
                <b>证据导出</b>
                <code>{{ evidenceExport.schema_version }}</code>
              </div>
              <span>{{ fmtTime(evidenceExport.generated_at) }}</span>
            </div>
            <div class="sa-row__chips">
              <span>证据：{{ shortId(evidenceExport.evidence_hash) }}</span>
              <span>审计：{{ shortId(evidenceExport.audit_anchor?.audit_hash) }}</span>
              <span>事件：{{ evidenceExport.event_hashes?.length || 0 }}</span>
              <span v-for="[family, count] in evidenceFamilyEntries" :key="family">
                {{ readableKey(family) }}: {{ count }}
              </span>
            </div>
            <p>RAG 证据：{{ jsonPreview(evidenceExport.rag_evidence_package?.hard_rules) }}</p>
          </article>
          <article class="sa-table-section">
            <div class="sa-table-controls">
              <select v-model="traceEventTypeFilter">
                <option value="">全部事件类型</option>
                <option v-for="eventType in traceEventTypeOptions" :key="eventType" :value="eventType">
                  {{ eventType }}
                </option>
              </select>
              <span>当前窗口：{{ visibleRunTraceEvents.length }} / {{ visibleTraceEvents.length }}</span>
            </div>
            <RunEventGrid v-if="conversationId && visibleRunTraceEvents.length > 0" table-title="RunTrace 事件">
              <template #actions="{ row }">
                <TableAction :actions="runTraceEventRowActions(row)" />
              </template>
            </RunEventGrid>
          </article>
          <div v-if="!conversationId" class="sa-empty">请输入会话 ID，或从对话页深链进入</div>
          <div v-else-if="visibleRunTraceEvents.length === 0" class="sa-empty">暂无运行轨迹</div>
        </section>

        <section v-else-if="activeView === 'automation'" class="sa-panel">
          <div class="sa-panel-toolbar">
            <div>
              <h3>自动化治理</h3>
              <p>展示受治理定时任务、Webhook 映射、投递回执、预算、超时、并发和熔断状态。</p>
            </div>
            <div class="sa-panel-actions">
              <button type="button" class="sa-mini-btn" @click="refreshAutomation">
                <IconifyIcon icon="lucide:refresh-cw" />
                刷新
              </button>
              <button type="button" class="sa-mini-btn" :disabled="!!adminBusy" @click="onAutomationFireDue">
                <IconifyIcon icon="lucide:calendar-clock" />
                触发到期任务
              </button>
              <button
                type="button"
                :class="`sa-mini-btn ${automationStatus?.global_kill_switch ? '' : 'sa-mini-btn--danger'}`"
                :disabled="!!adminBusy"
                @click="onAutomationKillSwitch(!automationStatus?.global_kill_switch)"
              >
                <IconifyIcon :icon="automationStatus?.global_kill_switch ? 'lucide:toggle-left' : 'lucide:ban'" />
                {{ automationStatus?.global_kill_switch ? '解除熔断' : '全部熔断' }}
              </button>
            </div>
          </div>
          <div class="sa-control-card__metrics">
            <div>
              <span>熔断开关</span>
              <b>{{ booleanText(automationStatus?.global_kill_switch) }}</b>
            </div>
            <div>
              <span>调度器</span>
              <b>{{ booleanText(automationStatus?.scheduler_enabled) }}</b>
            </div>
            <div>
              <span>Webhook</span>
              <b>{{ booleanText(automationStatus?.webhook_enabled) }}</b>
            </div>
            <div>
              <span>任务</span>
              <b>{{ automationSummary.jobs ?? automationJobs.length }}</b>
            </div>
            <div>
              <span>Webhook</span>
              <b>{{ automationSummary.webhooks ?? automationWebhooks.length }}</b>
            </div>
            <div>
              <span>最近运行</span>
              <b>{{ automationSummary.runs ?? automationRuns.length }}</b>
            </div>
          </div>
          <article class="sa-row">
            <div class="sa-row__main">
              <div>
                <b>硬规则</b>
                <code>{{ automationStatus?.schema_version || 'p1h-7.automation-status.v1' }}</code>
              </div>
              <span :class="`sa-status sa-status--${automationStatus?.global_kill_switch ? 'bad' : 'ok'}`">
                {{ automationStatus?.global_kill_switch ? '已阻断' : '生效中' }}
              </span>
            </div>
            <div class="sa-row__chips">
              <span v-for="[key, value] in automationHardRuleEntries" :key="`auto-rule:${key}`">
                {{ readableKey(key) }}: {{ booleanText(value) }}
              </span>
            </div>
          </article>
          <article class="sa-table-section">
            <div class="sa-row__main">
              <div>
                <b>任务</b>
                <code>提案 / 批准 / 启用 / 停用 / 运行 / 回滚</code>
              </div>
            </div>
            <div class="sa-table-controls">
              <input v-model="automationSearch" placeholder="搜索任务、Webhook、运行 ID" type="search" />
              <select v-model="automationJobStatusFilter">
                <option value="">全部任务状态</option>
                <option value="proposed">待批准</option>
                <option value="enabled">已启用</option>
                <option value="disabled">已停用</option>
                <option value="failed">失败</option>
              </select>
              <span v-for="[status, count] in automationJobStatusEntries" :key="`auto-job-status:${status}`">
                {{ readableStatus(status) }}: {{ count }}
              </span>
            </div>
            <AutomationJobGrid table-title="自动化任务">
              <template #status="{ row }">
                <ATag :color="controlStatusTagColor(row.status)">
                  {{ readableStatus(row.status) }}
                </ATag>
              </template>
              <template #spec="{ row }">
                <span>超时 {{ scalarStatus(row.spec?.timeout_seconds) }}s / 并发 {{ scalarStatus(row.spec?.concurrency) }} / 预算 {{ jsonPreview(row.spec?.budget) }}</span>
              </template>
              <template #actions="{ row }">
                <TableAction :actions="automationJobRowActions(row)" />
              </template>
            </AutomationJobGrid>
            <div v-if="visibleAutomationJobs.length === 0" class="sa-empty">暂无匹配的受治理任务</div>
          </article>

          <article class="sa-table-section">
            <div class="sa-row__main">
              <div>
                <b>Webhook 映射</b>
                <code>SecretRef 令牌、签名和重放防护</code>
              </div>
            </div>
            <div class="sa-table-controls">
              <select v-model="automationWebhookStatusFilter">
                <option value="">全部 Webhook 状态</option>
                <option value="proposed">待批准</option>
                <option value="enabled">已启用</option>
                <option value="disabled">已停用</option>
                <option value="failed">失败</option>
              </select>
              <span v-for="[status, count] in automationWebhookStatusEntries" :key="`auto-hook-status:${status}`">
                {{ readableStatus(status) }}: {{ count }}
              </span>
            </div>
            <AutomationWebhookGrid table-title="Webhook 映射">
              <template #status="{ row }">
                <ATag :color="controlStatusTagColor(row.status)">
                  {{ readableStatus(row.status) }}
                </ATag>
              </template>
              <template #webhookSpec="{ row }">
                <span>任务 {{ shortId(row.spec?.job_id) }} / 令牌 {{ jsonPreview(row.spec?.token_ref) }} / 签名 {{ jsonPreview(row.spec?.signing_secret_ref) }}</span>
              </template>
              <template #actions="{ row }">
                <TableAction :actions="automationWebhookRowActions(row)" />
              </template>
            </AutomationWebhookGrid>
            <div v-if="visibleAutomationWebhooks.length === 0" class="sa-empty">暂无匹配的 Webhook 映射</div>
          </article>

          <article class="sa-table-section">
            <div class="sa-row__main">
              <div>
                <b>最近投递回执</b>
                <code>不包含内容正文</code>
              </div>
              <button type="button" class="sa-mini-btn" @click="openView('runs')">
                <IconifyIcon icon="lucide:activity" />
                RunTrace
              </button>
            </div>
            <div class="sa-table-controls">
              <select v-model="automationRunStatusFilter">
                <option value="">全部运行状态</option>
                <option value="succeeded">成功</option>
                <option value="failed">失败</option>
                <option value="running">运行中</option>
              </select>
            </div>
            <AutomationRunGrid table-title="自动化运行">
              <template #status="{ row }">
                <ATag :color="controlStatusTagColor(row.status)">
                  {{ readableStatus(row.status) }}
                </ATag>
              </template>
              <template #receipt="{ row }">
                <span>{{ jsonPreview(row.receipt || row.error) }}</span>
              </template>
              <template #actions="{ row }">
                <TableAction :actions="automationRunRowActions(row)" />
              </template>
            </AutomationRunGrid>
            <div v-if="visibleAutomationRuns.length === 0" class="sa-empty">暂无匹配的自动化运行</div>
          </article>
        </section>

        <section v-else-if="activeView === 'im'" class="sa-panel">
          <div class="sa-panel-toolbar">
            <div>
              <h3>企业 IM</h3>
              <p>展示受治理 IM 入口通道、身份绑定、长连接状态、异步队列和投递回执。</p>
            </div>
            <div class="sa-panel-actions">
              <button type="button" class="sa-mini-btn" @click="refreshEnterpriseIm">
                <IconifyIcon icon="lucide:refresh-cw" />
                刷新
              </button>
            </div>
          </div>
          <div class="sa-control-card__metrics">
            <div>
              <span>IM 已启用</span>
              <b>{{ booleanText(enterpriseImStatus?.im_enabled) }}</b>
            </div>
            <div>
              <span>熔断开关</span>
              <b>{{ booleanText(enterpriseImStatus?.global_kill_switch) }}</b>
            </div>
            <div>
              <span>通道</span>
              <b>{{ enterpriseImSummary.channels ?? imChannels.length }}</b>
            </div>
            <div>
              <span>绑定</span>
              <b>{{ enterpriseImSummary.bindings ?? imBindings.length }}</b>
            </div>
            <div>
              <span>事件</span>
              <b>{{ enterpriseImSummary.events ?? imEvents.length }}</b>
            </div>
            <div>
              <span>队列</span>
              <b>{{ enterpriseImSummary.dispatch_queue ?? imDispatchQueue.length }}</b>
            </div>
          </div>
          <article class="sa-row">
            <div class="sa-row__main">
              <div>
                <b>硬规则</b>
                <code>{{ enterpriseImStatus?.schema_version || 'p1h-7.im-status.v1' }}</code>
              </div>
              <span :class="`sa-status sa-status--${enterpriseImStatus?.im_enabled && !enterpriseImStatus?.global_kill_switch ? 'ok' : 'unknown'}`">
                {{ enterpriseImStatus?.im_enabled ? '已启用' : '已停用' }}
              </span>
            </div>
            <div class="sa-row__chips">
              <span v-for="[key, value] in imHardRuleEntries" :key="`im-rule:${key}`">
                {{ readableKey(key) }}: {{ booleanText(value) }}
              </span>
            </div>
          </article>
          <article class="sa-table-section">
            <div class="sa-row__main">
              <div>
                <b>通道</b>
                <code>提案 / 批准 / 启用 / 停用 / 回滚</code>
              </div>
            </div>
            <div class="sa-table-controls">
              <input v-model="imSearch" placeholder="搜索通道、用户、事件、运行 ID" type="search" />
              <select v-model="imChannelStatusFilter">
                <option value="">全部通道状态</option>
                <option value="proposed">待批准</option>
                <option value="enabled">已启用</option>
                <option value="disabled">已停用</option>
                <option value="failed">失败</option>
              </select>
              <span v-for="[status, count] in imChannelStatusEntries" :key="`im-channel-status:${status}`">
                {{ readableStatus(status) }}: {{ count }}
              </span>
            </div>
            <ImChannelGrid table-title="IM 通道">
              <template #status="{ row }">
                <ATag :color="controlStatusTagColor(row.status)">
                  {{ readableStatus(row.status) }}
                </ATag>
              </template>
              <template #connection="{ row }">
                <span>{{ readableStatus(row.connection_state) }}</span>
              </template>
              <template #spec="{ row }">
                <span>{{ jsonPreview(row.spec?.credential_refs) }}</span>
              </template>
              <template #actions="{ row }">
                <TableAction :actions="imChannelRowActions(row)" />
              </template>
            </ImChannelGrid>
            <div v-if="visibleImChannels.length === 0" class="sa-empty">暂无匹配的 IM 通道</div>
          </article>

          <article class="sa-table-section">
            <div class="sa-row__main">
              <div>
                <b>身份绑定</b>
                <code>服务商哈希 -> Yudao 用户</code>
              </div>
            </div>
            <div class="sa-table-controls">
              <select v-model="imBindingStatusFilter">
                <option value="">全部绑定状态</option>
                <option value="proposed">待批准</option>
                <option value="approved">已批准</option>
                <option value="disabled">已停用</option>
              </select>
              <span v-for="[status, count] in imBindingStatusEntries" :key="`im-binding-status:${status}`">
                {{ readableStatus(status) }}: {{ count }}
              </span>
            </div>
            <ImBindingGrid table-title="IM 身份绑定">
              <template #status="{ row }">
                <ATag :color="controlStatusTagColor(row.status)">
                  {{ readableStatus(row.status) }}
                </ATag>
              </template>
              <template #actions="{ row }">
                <TableAction :actions="imBindingRowActions(row)" />
              </template>
            </ImBindingGrid>
            <div v-if="visibleImBindings.length === 0" class="sa-empty">暂无匹配的 IM 身份绑定</div>
          </article>

          <article class="sa-table-section">
            <div class="sa-row__main">
              <div>
                <b>事件</b>
                <code>入站状态 / 派发状态</code>
              </div>
            </div>
            <div class="sa-table-controls">
              <select v-model="imEventStatusFilter">
                <option value="">全部事件状态</option>
                <option value="accepted">已接收</option>
                <option value="rejected">已拒绝</option>
                <option value="succeeded">成功</option>
                <option value="dead_letter">死信</option>
              </select>
            </div>
            <ImEventGrid table-title="IM 事件">
              <template #status="{ row }">
                <span>{{ readableStatus(row.ingress_status) }} / {{ readableStatus(row.dispatch_status) }}</span>
              </template>
              <template #actions="{ row }">
                <TableAction :actions="imEventRowActions(row)" />
              </template>
            </ImEventGrid>
            <div v-if="visibleImEvents.length === 0" class="sa-empty">暂无匹配的 IM 入站事件</div>
          </article>

          <article class="sa-table-section">
            <div class="sa-row__main">
              <div>
                <b>派发队列</b>
                <code>尝试 / 重试 / 死信</code>
              </div>
            </div>
            <div class="sa-table-controls">
              <select v-model="imQueueStatusFilter">
                <option value="">全部队列状态</option>
                <option value="queued">排队</option>
                <option value="running">运行中</option>
                <option value="succeeded">成功</option>
                <option value="dead_letter">死信</option>
              </select>
            </div>
            <ImDispatchGrid table-title="IM 派发队列">
              <template #status="{ row }">
                <ATag :color="controlStatusTagColor(row.status)">
                  {{ readableStatus(row.status) }}
                </ATag>
              </template>
              <template #actions="{ row }">
                <TableAction :actions="imDispatchRowActions(row)" />
              </template>
            </ImDispatchGrid>
            <div v-if="visibleImDispatchQueue.length === 0" class="sa-empty">暂无匹配的 IM 派发队列</div>
          </article>

          <article class="sa-table-section">
            <div class="sa-row__main">
              <div>
                <b>投递回执</b>
                <code>不包含内容正文</code>
              </div>
            </div>
            <div class="sa-table-controls">
              <select v-model="imReceiptStatusFilter">
                <option value="">全部回执状态</option>
                <option value="sent">已发送</option>
                <option value="failed">失败</option>
                <option value="partial">部分成功</option>
              </select>
            </div>
            <ImReceiptGrid table-title="IM 投递回执">
              <template #status="{ row }">
                <ATag :color="controlStatusTagColor(row.status)">
                  {{ readableStatus(row.status) }}
                </ATag>
              </template>
              <template #actions="{ row }">
                <TableAction :actions="imReceiptRowActions(row)" />
              </template>
            </ImReceiptGrid>
            <div v-if="visibleImReceipts.length === 0" class="sa-empty">暂无匹配的 IM 投递回执</div>
          </article>
        </section>

        <section v-else-if="activeView === 'approvals'" class="sa-panel">
          <div class="sa-panel-toolbar">
            <div>
              <h3>写路径审批</h3>
              <p>审批用于拦截计划下达、数据写入等高风险工具调用；本视图作为 PR0 vben 栈 spike 的生产入口。</p>
            </div>
            <button type="button" class="sa-mini-btn" @click="openChat">
              <IconifyIcon icon="lucide:message-square" />
              返回对话
            </button>
            <button type="button" class="sa-mini-btn" @click="onRefreshApprovals">
              <IconifyIcon icon="lucide:refresh-cw" />
              刷新
            </button>
          </div>
          <div class="sa-control-card__metrics">
            <div v-for="[status, count] in Object.entries(approvalSummary)" :key="status">
              <span>{{ readableStatus(status) }}</span>
              <b>{{ count }}</b>
            </div>
            <div v-if="Object.keys(approvalSummary).length === 0">
              <span>待处理</span>
              <b>0</b>
            </div>
          </div>
          <div class="sa-run-filter">
            <select v-model="approvalStatusFilter">
              <option value="">全部审批</option>
              <option value="pending">待处理</option>
              <option value="committing">提交中</option>
              <option value="committed">已提交</option>
              <option value="rejected">已拒绝</option>
              <option value="failed">失败</option>
            </select>
          </div>
          <ApprovalGrid class="sa-approval-grid" table-title="写路径审批队列">
            <template #approvalStatus="{ row }">
              <ATag :color="controlStatusTagColor(row.status)">
                {{ readableStatus(row.status) }}
              </ATag>
            </template>
            <template #approvalPreview="{ row }">
              <span class="sa-approval-preview">{{ jsonPreview(row.preview) }}</span>
            </template>
            <template #actions="{ row }">
              <TableAction :actions="approvalRowActions(row)" />
            </template>
          </ApprovalGrid>
          <div v-if="visibleApprovals.length === 0" class="sa-empty">暂无审批请求</div>
          <article class="sa-boundary">
            <h3>当前边界</h3>
            <div class="sa-boundary__grid">
              <div>
                <b>角色来源</b>
                <p>{{ approvalRoleSourceConclusion }}。前端按钮门控只使用真实角色边界，不展示尚未落地的细粒度权限码。</p>
              </div>
              <div>
                <b>可执行动作</b>
                <p>{{ canManageApprovals ? '当前角色可处理待审批请求。' : '当前角色只读：可查看详情和 RunTrace，不显示批准/拒绝动作。' }}</p>
              </div>
              <div>
                <b>排障入口</b>
                <p>审批链路可跳转到 RunTrace 查看运行事件和证据。</p>
              </div>
            </div>
            <div class="sa-action-row">
              <button type="button" class="sa-mini-btn" @click="openChat">打开对话页</button>
              <button type="button" class="sa-mini-btn" @click="openView('runs')">查看 RunTrace</button>
            </div>
          </article>
        </section>

        <section v-else-if="activeView === 'budget'" class="sa-panel">
          <div class="sa-panel-toolbar">
            <div>
              <h3>预算硬门禁</h3>
              <p>展示租户、项目和 Agent 配置范围内的预算硬限制、熔断开关和阻断事件。</p>
            </div>
            <button type="button" class="sa-mini-btn" @click="onRefresh">
              <IconifyIcon icon="lucide:refresh-cw" />
              刷新
            </button>
          </div>
          <div class="sa-control-card__metrics">
            <div>
              <span>硬门禁</span>
              <b>{{ booleanText(budgetStatus?.hard_gate) }}</b>
            </div>
            <div>
              <span>熔断开关</span>
              <b>{{ booleanText(budgetStatus?.kill_switch) }}</b>
            </div>
            <div>
              <span>租户</span>
              <b>{{ budgetStatus?.scope?.tenant_id || governanceStatus?.tenant_id || '-' }}</b>
            </div>
          </div>
          <article class="sa-table-section">
            <div class="sa-row__main">
              <div>
                <b>生效限制</b>
                <code>{{ budgetStatus?.scope?.project || project }} / {{ budgetStatus?.scope?.profile_key || '默认' }}</code>
              </div>
              <span>{{ budgetStatus?.kill_switch ? '已熔断' : '执行中' }}</span>
            </div>
            <BudgetLimitGrid table-title="预算限制">
              <template #actions="{ row }">
                <TableAction :actions="keyValueRowActions(row, '预算限制详情')" />
              </template>
            </BudgetLimitGrid>
          </article>
          <article class="sa-table-section">
            <div class="sa-row__main">
              <div>
                <b>控制面事件</b>
                <code>RunTrace / Audit</code>
              </div>
            </div>
            <BudgetEventGrid table-title="预算事件">
              <template #actions="{ row }">
                <TableAction :actions="keyValueRowActions(row, '预算事件详情')" />
              </template>
            </BudgetEventGrid>
          </article>
        </section>

        <section v-else-if="activeView === 'secrets'" class="sa-panel">
          <div class="sa-panel-toolbar">
            <div>
              <h3>SecretRef 状态</h3>
              <p>控制台只展示引用元数据、缺失/已解析状态和脱敏预览，不展示密钥明文。</p>
            </div>
            <button type="button" class="sa-mini-btn" @click="onRefresh">
              <IconifyIcon icon="lucide:refresh-cw" />
              刷新
            </button>
          </div>
          <div class="sa-control-card__metrics">
            <div v-for="[status, count] in secretSummaryEntries" :key="status">
              <span>{{ readableStatus(status) }}</span>
              <b>{{ count }}</b>
            </div>
          </div>
          <article class="sa-table-section">
            <div class="sa-table-controls">
              <input v-model="knowledgeSearch" placeholder="搜索 SecretRef、密钥路径、来源" type="search" />
              <select v-model="secretPresentFilter">
                <option value="">全部 SecretRef</option>
                <option value="present">已解析</option>
                <option value="missing">缺失</option>
              </select>
              <span>当前窗口：{{ visibleSecrets.length }} / {{ secretStatus.length }}</span>
            </div>
            <SecretGrid table-title="SecretRef 状态">
              <template #status="{ row }">
                <ATag :color="row.present ? 'success' : 'error'">
                  {{ row.present ? '已解析' : '缺失' }}
                </ATag>
              </template>
              <template #actions="{ row }">
                <TableAction :actions="secretRowActions(row)" />
              </template>
            </SecretGrid>
            <div v-if="visibleSecrets.length === 0" class="sa-empty">暂无匹配的 SecretRef 状态</div>
          </article>
        </section>

        <section v-else-if="activeView === 'rag'" class="sa-panel">
          <div class="sa-panel-toolbar">
            <div>
              <h3>Secure RAG 接线</h3>
              <p>知识资产统一由 RAGFlow 管理；生产 Agent 只能通过 Secure RAG 适配器读取。</p>
            </div>
          </div>
          <article class="sa-boundary">
            <div class="sa-boundary__grid">
              <div v-for="[title, desc] in ragBoundaries" :key="title">
                <b>{{ title }}</b>
                <p>{{ desc }}</p>
              </div>
            </div>
            <div class="sa-action-row">
              <button type="button" class="sa-mini-btn" @click="openView('tools')">查看 RAG 工具</button>
            </div>
          </article>
          <article class="sa-boundary">
            <h3>RAGFlow 运维面</h3>
            <p>就绪决策：{{ readableStatus(ragStatus?.readiness?.decision || 'no_go_fix') }}</p>
            <div class="sa-control-card__metrics">
              <div>
                <span>运行时</span>
                <b>{{ booleanText(ragStatus?.runtime?.enabled) }}</b>
              </div>
              <div>
                <span>生产</span>
                <b>{{ booleanText(ragStatus?.runtime?.production_enabled) }}</b>
              </div>
              <div>
                <span>服务商</span>
                <b>{{ ragStatus?.summary?.provider_count ?? 0 }}</b>
              </div>
              <div>
                <span>知识库</span>
                <b>{{ ragStatus?.summary?.enabled_knowledge ?? 0 }}</b>
              </div>
              <div>
                <span>灰度</span>
                <b>{{ booleanText(ragStatus?.rollout?.enabled) }}</b>
              </div>
              <div>
                <span>熔断开关</span>
                <b>{{ booleanText(ragStatus?.rollout?.global_kill_switch) }}</b>
              </div>
            </div>
            <div v-if="ragStatus?.readiness?.failed_gates?.length" class="sa-row__chips">
              <span v-for="gate in ragStatus.readiness.failed_gates" :key="gate">
                失败门禁：{{ gate }}
              </span>
            </div>
            <div class="sa-row__chips">
              <span v-for="[key, value] in knowledgeRegistrySummaryEntries" :key="`kg-summary:${key}`">
                注册表 {{ readableKey(key) }}: {{ scalarStatus(value) }}
              </span>
            </div>
            <article class="sa-row">
              <div class="sa-row__main">
                <div>
                  <b>配置数据库迁移</b>
                  <code>{{ ragStatus?.config_migration?.schema_version || 'p1-5.config-migration.v1' }}</code>
                </div>
                <span :class="`sa-status sa-status--${(ragStatus?.config_migration?.summary?.active_count ?? 0) > 0 ? 'ok' : 'unknown'}`">
                  {{ (ragStatus?.config_migration?.summary?.active_count ?? 0) > 0 ? '数据库配置生效' : '启动配置兜底' }}
                </span>
              </div>
              <div class="sa-row__chips">
                <span v-for="[key, value] in configMigrationSummaryEntries" :key="`cfg-summary:${key}`">
                  {{ key }}: {{ scalarStatus(value) }}
                </span>
              </div>
              <div
                v-for="[domain, status] in configMigrationDomainEntries"
                :key="`cfg-domain:${domain}`"
                class="sa-row__chips"
              >
                <span>{{ domain }}</span>
                <span>生效版本：{{ scalarStatus(status.active_version) }}</span>
                <span>待批：{{ scalarStatus(status.proposed_count) }}</span>
                <span>已批准：{{ scalarStatus(status.approved_count) }}</span>
                <span>差异：{{ scalarStatus(status.file_vs_active_diff?.count) }}</span>
                <span>兜底：{{ booleanText(status.bootstrap_fallback) }}</span>
              </div>
            </article>
            <article class="sa-row">
              <div class="sa-row__main">
                <div>
                  <b>RAG Eval 质量门禁</b>
                  <code>{{ ragStatus?.eval_gate?.data?.[0]?.gate_version || 'p1-3' }}</code>
                </div>
                <span :class="`sa-status sa-status--${ragStatus?.eval_gate?.summary?.failed === 0 ? 'ok' : 'bad'}`">
                  {{ ragStatus?.eval_gate?.summary?.failed === 0 ? '通过' : '阻断' }}
                </span>
              </div>
              <div class="sa-row__chips">
                <span v-for="[key, value] in ragEvalGateSummaryEntries" :key="`eval-summary:${key}`">
                  {{ readableKey(key) }}: {{ scalarStatus(value) }}
                </span>
              </div>
              <div class="sa-row__chips">
                <span v-for="[key, value] in ragEvalGateMetricEntries" :key="`eval-metric:${key}`">
                  {{ readableKey(key) }}: {{ scalarStatus(value) }}
                </span>
              </div>
              <div v-if="ragEvalGateFailedEntries.length > 0" class="sa-row__chips">
                <span v-for="gate in ragEvalGateFailedEntries" :key="`eval-failed:${gate}`">
                  失败：{{ gate }}
                </span>
              </div>
              <div class="sa-row__chips">
                <span v-for="[key, value] in ragOnlineMetricEntries" :key="`rag-online:${key}`">
                  在线 {{ readableKey(key) }}: {{ scalarStatus(value) }}
                </span>
              </div>
              <div class="sa-row__chips">
                <span v-for="[key, value] in ragOnlineRateEntries" :key="`rag-rate:${key}`">
                  速率 {{ readableKey(key) }}: {{ scalarStatus(value) }}
                </span>
              </div>
              <div v-if="ragEvalCaseProposalEntries.length > 0" class="sa-row__chips">
                <span v-for="proposal in ragEvalCaseProposalEntries.slice(0, 8)" :key="`${proposal.event_hash || proposal.run_id}:${proposal.reason}`">
                  提案 {{ proposal.reason }}: {{ proposal.query_hash || proposal.event_type || '-' }}
                </span>
              </div>
            </article>
            <article class="sa-row">
              <div class="sa-row__main">
                <div>
                  <b>RAGFlow 运维轮询</b>
                  <code>{{ ragStatus?.ops?.polling?.mode || 'registry_lifecycle' }}</code>
                </div>
                <span :class="`sa-status sa-status--${(ragStatus?.ops?.summary?.index_backlog_count ?? 0) === 0 ? 'ok' : 'bad'}`">
                  {{ (ragStatus?.ops?.summary?.index_backlog_count ?? 0) === 0 ? '清空' : '需关注' }}
                </span>
              </div>
              <div class="sa-row__chips">
                <span v-for="[key, value] in ragOpsSummaryEntries" :key="`rag-ops-summary:${key}`">
                  {{ readableKey(key) }}: {{ scalarStatus(value) }}
                </span>
              </div>
              <div v-if="ragOpsDatasetEntries.length > 0" class="sa-row__chips">
                <span v-for="dataset in ragOpsDatasetEntries.slice(0, 8)" :key="`rag-dataset:${dataset.knowledge_id}:${dataset.dataset_id_hash}`">
                  数据集 {{ dataset.knowledge_id }}：{{ readableStatus(dataset.status) }} / 积压 {{ dataset.index_backlog_count ?? 0 }}
                </span>
              </div>
              <div v-if="ragOpsIndexJobEntries.length > 0" class="sa-row__chips">
                <span v-for="job in ragOpsIndexJobEntries.slice(0, 8)" :key="`rag-index:${job.knowledge_id}`">
                  索引 {{ job.knowledge_id }}：{{ readableStatus(job.status) }}
                </span>
              </div>
            </article>
            <article class="sa-row">
              <div class="sa-row__main">
                <div>
                  <b>灰度开关闭环</b>
                  <code>{{ ragStatus?.rollout?.last_action || 'default_closed' }}</code>
                </div>
                <span :class="`sa-status sa-status--${ragStatus?.rollout?.enabled && !ragStatus?.rollout?.global_kill_switch ? 'ok' : 'bad'}`">
                  {{ ragStatus?.rollout?.enabled && !ragStatus?.rollout?.global_kill_switch ? '白名单生效' : '已阻断' }}
                </span>
              </div>
              <div class="sa-row__chips">
                <span>待处理：{{ ragStatus?.rollout?.pending_count ?? 0 }}</span>
                <span>已批准：{{ ragStatus?.rollout?.approved_count ?? 0 }}</span>
                <span>更新时间：{{ ragStatus?.rollout?.updated_at || '-' }}</span>
                <span>原因：{{ ragStatus?.rollout?.last_reason || '-' }}</span>
              </div>
              <div class="sa-row__chips">
                <span v-for="[key, values] in ragRolloutScopeEntries" :key="`scope:${key}`">
                  {{ readableKey(key) }}: {{ Array.isArray(values) && values.length > 0 ? values.join(', ') : '无' }}
                </span>
              </div>
              <div class="sa-row__chips">
                <span v-for="[key, value] in ragRolloutRequirementEntries" :key="`rollout-req:${key}`">
                  {{ readableKey(key) }}: {{ booleanText(value) }}
                </span>
              </div>
              <div class="sa-row__actions">
                <button class="sa-mini-btn" type="button" :disabled="!!adminBusy" @click="onRagRolloutRequest()">
                  <IconifyIcon icon="lucide:send" />
                  申请
                </button>
                <button class="sa-mini-btn" type="button" :disabled="!!adminBusy || !lastRolloutRequestId" @click="onRagRolloutDecision('approve')">
                  <IconifyIcon icon="lucide:check" />
                  批准
                </button>
                <button class="sa-mini-btn" type="button" :disabled="!!adminBusy || !lastRolloutRequestId" @click="onRagRolloutDecision('enable')">
                  <IconifyIcon icon="lucide:toggle-right" />
                  启用
                </button>
                <button class="sa-mini-btn" type="button" :disabled="!!adminBusy || !lastRolloutRequestId" @click="onRagRolloutDecision('reject')">
                  <IconifyIcon icon="lucide:x" />
                  拒绝
                </button>
                <button class="sa-mini-btn sa-mini-btn--danger" type="button" :disabled="!!adminBusy" @click="onRagRolloutDecision('disable')">
                  <IconifyIcon icon="lucide:ban" />
                  熔断
                </button>
                <button class="sa-mini-btn" type="button" :disabled="!!adminBusy" @click="onRagRolloutDecision('rollback')">
                  <IconifyIcon icon="lucide:undo-2" />
                  回滚
                </button>
              </div>
            </article>
            <article class="sa-table-section">
              <div class="sa-row__main">
                <div>
                  <b>RAG 服务商</b>
                  <code>端点白名单 / SecretRef 就绪</code>
                </div>
              </div>
              <div class="sa-table-controls">
                <input v-model="knowledgeSearch" placeholder="搜索知识、服务商、数据域" type="search" />
                <select v-model="ragProviderStateFilter">
                  <option value="">全部服务商状态</option>
                  <option value="ready">就绪</option>
                  <option value="blocked">阻断</option>
                  <option value="error">异常</option>
                </select>
                <span>当前窗口：{{ visibleRagProviders.length }} / {{ ragProviderEntries.length }}</span>
              </div>
              <RagProviderGrid table-title="RAG 服务商">
                <template #status="{ row }">
                  <ATag :color="controlStatusTagColor(row.state)">
                    {{ readableStatus(row.state) }}
                  </ATag>
                </template>
                <template #actions="{ row }">
                  <TableAction :actions="ragProviderRowActions(row)" />
                </template>
              </RagProviderGrid>
              <div v-if="visibleRagProviders.length === 0" class="sa-empty">暂无匹配的 RAG 服务商配置</div>
            </article>
          </article>

          <article class="sa-boundary">
            <h3>企业知识注册表</h3>
            <article class="sa-table-section">
              <div class="sa-table-controls">
                <select v-model="ragRegistryStatusFilter">
                  <option value="">全部注册表状态</option>
                  <option value="ready">就绪</option>
                  <option value="enabled">已启用</option>
                  <option value="disabled">已停用</option>
                  <option value="blocked">阻断</option>
                </select>
                <span>当前窗口：{{ visibleKnowledgeRegistry.length }} / {{ knowledgeRegistryEntries.length }}</span>
              </div>
              <RegistryGrid table-title="企业知识注册表">
                <template #runtime="{ row }">
                  <ATag :color="row.runtime_enabled ? 'success' : 'error'">
                    {{ row.runtime_enabled ? '就绪' : '阻断' }}
                  </ATag>
                </template>
                <template #lifecycle="{ row }">
                  <ATag :color="controlStatusTagColor(row.lifecycle_status)">
                    {{ readableStatus(row.lifecycle_status) }}
                  </ATag>
                </template>
                <template #actions="{ row }">
                  <TableAction :actions="registryRowActions(row)" />
                </template>
              </RegistryGrid>
              <div v-if="visibleKnowledgeRegistry.length === 0" class="sa-empty">当前项目/Agent 配置下暂无匹配知识资产</div>
            </article>
            <div class="sa-action-row">
              <button type="button" class="sa-mini-btn" :disabled="!!adminBusy" @click="onKnowledgeRollback">
                <IconifyIcon icon="lucide:undo-2" />
                注册表回滚
              </button>
            </div>
          </article>

          <article class="sa-boundary">
            <h3>知识映射</h3>
            <article class="sa-table-section">
              <div class="sa-table-controls">
                <select v-model="ragKnowledgeStatusFilter">
                  <option value="">全部映射状态</option>
                  <option value="ready">就绪</option>
                  <option value="enabled">已启用</option>
                  <option value="disabled">已停用</option>
                  <option value="blocked">阻断</option>
                </select>
                <span>当前窗口：{{ visibleRagKnowledge.length }} / {{ ragKnowledgeEntries.length }}</span>
              </div>
              <RagKnowledgeGrid table-title="知识映射">
                <template #enabled="{ row }">
                  <ATag :color="row.enabled ? 'success' : 'error'">
                    {{ row.enabled ? '已启用' : '已停用' }}
                  </ATag>
                </template>
                <template #status="{ row }">
                  <ATag :color="controlStatusTagColor(row.status)">
                    {{ readableStatus(row.status) }}
                  </ATag>
                </template>
                <template #actions="{ row }">
                  <TableAction :actions="ragKnowledgeRowActions(row)" />
                </template>
              </RagKnowledgeGrid>
              <div v-if="visibleRagKnowledge.length === 0" class="sa-empty">当前项目/Agent 配置下暂无匹配知识映射</div>
            </article>
          </article>

          <article class="sa-boundary">
            <h3>运行时门禁</h3>
            <div class="sa-control-card__metrics">
              <div v-for="[key, value] in ragRuntimeEntries" :key="key">
                <span>{{ readableKey(key) }}</span>
                <b>{{ scalarStatus(value) }}</b>
              </div>
            </div>
            <div class="sa-row__chips">
              <span v-for="[key, value] in ragHardGateEntries" :key="key">
                {{ readableKey(key) }}: {{ booleanText(value) }}
              </span>
            </div>
            <div class="sa-action-row">
              <button type="button" class="sa-mini-btn" @click="openView('runs')">RunTrace</button>
              <button type="button" class="sa-mini-btn" @click="openView('budget')">预算 / SecretRef</button>
            </div>
          </article>
        </section>

        <section v-else-if="activeView === 'config'" class="sa-panel">
          <div class="sa-panel-toolbar">
            <div>
              <h3>配置迁移</h3>
              <p>数据库版本化配置通过提案、审批、应用和回滚控制运行时治理域。</p>
            </div>
            <button type="button" class="sa-mini-btn" @click="onRefresh">
              <IconifyIcon icon="lucide:refresh-cw" />
              刷新
            </button>
          </div>
          <div class="sa-control-card__metrics">
            <div v-for="[key, value] in configMigrationSummaryEntries" :key="`config-summary:${key}`">
              <span>{{ readableKey(key) }}</span>
              <b>{{ scalarStatus(value) }}</b>
            </div>
          </div>
          <article class="sa-table-section">
            <div class="sa-table-controls">
              <input v-model="configSearch" placeholder="搜索配置域、版本、差异" type="search" />
              <span>当前窗口：{{ visibleConfigDomains.length }} / {{ configDomainRows.length }}</span>
            </div>
            <ConfigDomainGrid table-title="配置域">
              <template #actions="{ row }">
                <TableAction :actions="configDomainRowActions(row)" />
              </template>
            </ConfigDomainGrid>
            <div v-if="visibleConfigDomains.length === 0" class="sa-empty">暂无匹配的版本化配置域</div>
          </article>
          <article v-if="configMigrationDiff" class="sa-boundary">
            <div class="sa-row__main">
              <div>
                <b>当前差异</b>
                <code>{{ configMigrationDiff.domain }} v{{ configMigrationDiff.version || 'bootstrap' }}</code>
              </div>
              <span>{{ readableStatus(configMigrationDiff.status) }}</span>
            </div>
            <div class="sa-row__chips">
              <span v-for="[key, value] in configDiffEntries" :key="`config-diff:${key}`">
                {{ readableKey(key) }}: {{ Array.isArray(value) ? value.length : scalarStatus(value) }}
              </span>
            </div>
            <p>载荷哈希：{{ shortId(configMigrationDiff.payload_hash) }}</p>
          </article>
        </section>

        <section v-else-if="activeView === 'ops'" class="sa-panel">
          <div class="sa-panel-toolbar">
            <div>
              <h3>运维证据</h3>
              <p>展示追踪契约、Prometheus 指标、持久化成本台账、留存检查点和备份证据。</p>
            </div>
            <div class="sa-action-row">
              <button type="button" class="sa-mini-btn" @click="refreshOps">
                <IconifyIcon icon="lucide:refresh-cw" />
                刷新
              </button>
              <button type="button" class="sa-mini-btn" :disabled="!!adminBusy" @click="onRetentionCheckpoint">
                <IconifyIcon icon="lucide:shield-check" />
                留存检查
              </button>
              <button type="button" class="sa-mini-btn" :disabled="!!adminBusy" @click="onBackupRun">
                <IconifyIcon icon="lucide:archive" />
                备份
              </button>
            </div>
          </div>
          <div class="sa-control-card__metrics">
            <div v-for="[key, value] in usageSummaryEntries" :key="`usage:${key}`">
              <span>{{ readableKey(key) }}</span>
              <b>{{ scalarStatus(value) }}</b>
            </div>
          </div>
          <div class="sa-boundary__grid">
            <article class="sa-boundary">
              <div class="sa-row__main">
                <div>
                  <b>追踪 / 指标</b>
                  <code>{{ governanceStatus?.observability?.trace_contract?.trace_id_format || 'w3c_trace_id_32_hex' }}</code>
                </div>
                <span :class="`sa-status sa-status--${governanceStatus?.observability?.trace_contract?.traceparent_supported !== false ? 'ok' : 'bad'}`">
                  traceparent
                </span>
              </div>
              <div class="sa-row__chips">
                <span>/metrics</span>
                <span>外部投递：仅脱敏</span>
                <span>完整提示词正文：已阻断</span>
              </div>
            </article>
            <article class="sa-boundary">
              <div class="sa-row__main">
                <div>
                  <b>成本台账</b>
                  <code>{{ usageLedger?.schema_version || 'p1h-2.usage-ledger.v1' }}</code>
                </div>
                <span :class="`sa-status sa-status--${usageLedger?.secret_included === false ? 'ok' : 'bad'}`">
                  已脱敏
                </span>
              </div>
              <div class="sa-row__chips">
                <span>行数：{{ scalarStatus(usageLedger?.summary?.ledger_row_count) }}</span>
                <span>Token：{{ scalarStatus(usageLedger?.summary?.total_tokens) }}</span>
                <span>成本：{{ scalarStatus(usageLedger?.summary?.cost_usd) }}</span>
              </div>
            </article>
            <article class="sa-boundary">
              <div class="sa-row__main">
                <div>
                  <b>留存</b>
                  <code>{{ retentionCheckpoint?.schema_version || 'p1h-2.retention-status.v1' }}</code>
                </div>
                <span :class="`sa-status sa-status--${retentionLatest ? 'ok' : 'bad'}`">
                  {{ retentionLatest ? '已检查' : '缺失' }}
                </span>
              </div>
              <div class="sa-row__chips">
                <span>模式：{{ retentionCheckpoint?.mode || 'checkpoint_only_no_delete' }}</span>
                <span>哈希：{{ shortId(retentionLatest?.checkpoint_hash) }}</span>
                <span>事件：{{ scalarStatus(retentionLatest?.run_events?.event_count) }}</span>
              </div>
            </article>
            <article class="sa-boundary">
              <div class="sa-row__main">
                <div>
                  <b>备份</b>
                  <code>{{ backupStatus?.schema_version || 'p1h-2.backup-restore.v1' }}</code>
                </div>
                <span :class="`sa-status sa-status--${backupStatus?.integrity?.ok !== false ? 'ok' : 'bad'}`">
                  {{ backupStatus?.integrity?.ok !== false ? '完整性正常' : '完整性失败' }}
                </span>
              </div>
              <div class="sa-row__chips">
                <span>最近一次：{{ backupStatus?.last_report?.generated_at || '-' }}</span>
                <span>PG：{{ backupStatus?.pg?.dsn_present ? '已配置' : '未配置' }}</span>
                <span>密钥：{{ backupStatus?.secret_included === false ? '已排除' : '未知' }}</span>
              </div>
            </article>
          </div>
          <article class="sa-boundary">
            <h3>SQLite 完整性</h3>
            <article class="sa-table-section">
              <div class="sa-table-controls">
                <input v-model="opsSearch" placeholder="搜索运维证据、检查项、自诊断发现" type="search" />
                <span>当前窗口：{{ visibleOpsIntegrityRows.length }} / {{ opsIntegrityRows.length }}</span>
              </div>
              <OpsIntegrityGrid table-title="SQLite 完整性">
                <template #status="{ row }">
                  <ATag :color="row.ok ? 'success' : 'error'">
                    {{ row.ok ? '正常' : '失败' }}
                  </ATag>
                </template>
                <template #actions="{ row }">
                  <TableAction :actions="opsIntegrityRowActions(row)" />
                </template>
              </OpsIntegrityGrid>
              <div v-if="visibleOpsIntegrityRows.length === 0" class="sa-empty">暂无匹配的完整性检查</div>
            </article>
          </article>
        </section>

        <section v-else-if="activeView === 'doctor'" class="sa-panel">
          <div class="sa-panel-toolbar">
            <div>
              <h3>自诊断</h3>
              <p>聚合就绪度、SecretRef、PG、RAGFlow、MCP 和配置差异诊断结果。</p>
            </div>
            <button type="button" class="sa-mini-btn" @click="refreshDoctor">
              <IconifyIcon icon="lucide:stethoscope" />
              检查
            </button>
          </div>
          <div class="sa-control-card__metrics">
            <div v-for="[key, value] in doctorSummaryEntries" :key="`doctor-summary:${key}`">
              <span>{{ readableKey(key) }}</span>
              <b>{{ scalarStatus(value) }}</b>
            </div>
          </div>
          <article class="sa-boundary">
            <div class="sa-row__main">
              <div>
                <b>自诊断结果</b>
                <code>{{ doctorStatus?.schema_version || 'p1h-1.doctor.v1' }}</code>
              </div>
              <span :class="`sa-status sa-status--${doctorStatus?.ok ? 'ok' : 'bad'}`">
                {{ doctorStatus?.ok ? '正常' : '已阻断' }}
              </span>
            </div>
            <article class="sa-table-section">
              <div class="sa-table-controls">
                <input v-model="opsSearch" placeholder="搜索诊断发现、建议动作、关联视图" type="search" />
                <select v-model="doctorSeverityFilter">
                  <option value="">全部严重级别</option>
                  <option value="critical">严重</option>
                  <option value="high">高</option>
                  <option value="warning">警告</option>
                  <option value="info">信息</option>
                </select>
                <span>当前窗口：{{ visibleDoctorFindings.length }} / {{ doctorFindings.length }}</span>
              </div>
              <DoctorFindingGrid table-title="自诊断发现">
                <template #severity="{ row }">
                  <ATag :color="controlStatusTagColor(row.severity)">
                    {{ readableStatus(row.severity) }}
                  </ATag>
                </template>
                <template #actions="{ row }">
                  <TableAction :actions="doctorFindingRowActions(row)" />
                </template>
              </DoctorFindingGrid>
              <div v-if="visibleDoctorFindings.length === 0" class="sa-empty">暂无匹配的诊断发现</div>
            </article>
          </article>
          <article class="sa-boundary">
            <h3>证据分区</h3>
            <div class="sa-row__chips">
              <span>就绪：{{ booleanText(doctorStatus?.sections?.readiness?.ok) }}</span>
              <span>缺失密钥：{{ scalarStatus(doctorStatus?.summary?.secret_missing) }}</span>
              <span>配置差异：{{ scalarStatus(doctorStatus?.summary?.config_diff_count) }}</span>
              <span>RAG：{{ doctorStatus?.summary?.rag_decision || '-' }}</span>
              <span>生产收口：{{ doctorStatus?.summary?.p1_close_decision || '-' }}</span>
            </div>
          </article>
        </section>

        <section v-else class="sa-panel">
          <div class="sa-panel-toolbar">
            <div>
              <h3>AI 资产穿透</h3>
              <p>这里提供到 Yudao AI 菜单的友好入口，并说明哪些资产会被 VangoAgent 运行时消费。</p>
            </div>
            <button type="button" class="sa-mini-btn" @click="openInternal('/ai/model/model')">
              <IconifyIcon icon="lucide:settings-2" />
              模型配置
            </button>
          </div>
          <article class="sa-boundary">
            <p>Yudao AI 是通用 AI 资产与应用中心；VangoAgent 是受控生产 Agent 执行面。资产进入运行时必须经过 Agent 配置、工具目录、Secure RAG、审批和审计。</p>
            <dl class="sa-control-card__kv">
              <div>
                <dt>当前默认模型</dt>
                <dd>{{ health?.model || '未返回' }}</dd>
              </div>
              <div>
                <dt>运行时注册表</dt>
                <dd>{{ modelRegistryLabel }}</dd>
              </div>
            </dl>
            <div class="sa-asset-links">
              <button v-for="link in yudaoAssetLinks" :key="link.path" type="button" @click="openInternal(link.path)">
                <b>{{ link.title }}</b>
                <span>{{ link.desc }}</span>
              </button>
            </div>
          </article>
        </section>
          </main>
        </div>
      </div>
    </section>
  </Page>
</template>

<style scoped>
.sa-control {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-height: 100%;
  padding: 16px;
  color: hsl(var(--foreground));
  background: hsl(var(--background));
}

.sa-control__header,
.sa-control__sidebar,
.sa-control-card,
.sa-panel {
  background: hsl(var(--card));
  border: 1px solid hsl(var(--border));
  border-radius: 8px;
}

.sa-control__header {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 16px;
}

.sa-control__header-main {
  display: flex;
  gap: 14px;
  align-items: center;
  justify-content: space-between;
  min-width: 0;
}

.sa-control__title {
  display: flex;
  gap: 12px;
  align-items: center;
  min-width: 0;
}

.sa-control__brand-icon {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  width: 38px;
  height: 38px;
  color: hsl(var(--primary));
  background: hsl(var(--primary) / 10%);
  border: 1px solid hsl(var(--primary) / 22%);
  border-radius: 8px;
}

.sa-control__brand-icon svg {
  width: 20px;
  height: 20px;
}

.sa-control__title h1,
.sa-panel h3,
.sa-boundary h3,
.sa-view-intro h2 {
  margin: 0;
  font-size: 18px;
  font-weight: 700;
  line-height: 1.35;
}

.sa-control__title h1 {
  font-size: 20px;
  line-height: 1.25;
}

.sa-control__title p,
.sa-panel-toolbar p,
.sa-note,
.sa-boundary p,
.sa-view-intro p {
  margin: 2px 0 0;
  font-size: 12px;
  line-height: 1.65;
  color: hsl(var(--muted-foreground));
}

.sa-control__actions {
  display: flex;
  flex: 0 0 auto;
  gap: 8px;
  align-items: center;
}

.sa-control__last-refresh {
  font-size: 12px;
  color: hsl(var(--muted-foreground));
  white-space: nowrap;
}

.sa-control__icon-btn,
.sa-control__link-btn,
.sa-card-link,
.sa-mini-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 32px;
  color: hsl(var(--muted-foreground));
  cursor: pointer;
  background: hsl(var(--background));
  border: 1px solid hsl(var(--border));
  border-radius: 6px;
}

.sa-control__icon-btn {
  width: 32px;
}

.sa-control__link-btn,
.sa-card-link,
.sa-mini-btn {
  gap: 6px;
  padding: 0 10px;
  font-size: 12px;
  white-space: nowrap;
}

.sa-control__icon-btn:hover,
.sa-control__link-btn:hover,
.sa-card-link:hover,
.sa-mini-btn:hover {
  color: hsl(var(--primary));
  border-color: hsl(var(--primary));
}

.sa-control__icon-btn:focus-visible,
.sa-control__link-btn:focus-visible,
.sa-card-link:focus-visible,
.sa-mini-btn:focus-visible,
.sa-control__tab:focus-visible,
.sa-cockpit-kpi:focus-visible,
.sa-cockpit-row:focus-visible,
.sa-asset-matrix button:focus-visible,
.sa-governance-tabs button:focus-visible {
  outline: 2px solid hsl(var(--primary));
  outline-offset: 2px;
}

.sa-card-link {
  width: fit-content;
  margin-top: auto;
}

.sa-panel-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.sa-row__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  margin-top: 10px;
}

.sa-row__note {
  font-size: 12px;
  color: hsl(var(--muted-foreground));
}

.sa-code-block {
  max-height: 240px;
  padding: 10px;
  overflow: auto;
  font-size: 12px;
  line-height: 1.5;
  white-space: pre-wrap;
  background: hsl(var(--muted) / 35%);
  border: 1px solid hsl(var(--border));
  border-radius: 6px;
}

.sa-mini-btn:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.sa-mini-btn--danger {
  color: hsl(var(--destructive, 0 72% 51%));
}

.sa-mini-btn--danger:hover {
  color: hsl(var(--destructive, 0 72% 51%));
  border-color: hsl(var(--destructive, 0 72% 51%));
}

.sa-control__scope-bar {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(240px, 320px);
  gap: 12px;
  align-items: stretch;
  padding-top: 12px;
  border-top: 1px solid hsl(var(--border));
}

.sa-control__field-heading,
.sa-control__profile span {
  display: flex;
  gap: 6px;
  align-items: center;
  font-size: 12px;
  color: hsl(var(--muted-foreground));
}

.sa-control__field-heading {
  margin-bottom: 2px;
  font-size: 11px;
  font-weight: 600;
}

.sa-control__field-heading em,
.sa-control__profile em,
.sa-view-intro__eyebrow {
  font-style: normal;
  color: hsl(var(--muted-foreground));
  opacity: 0.82;
}

.sa-control__tab,
.sa-asset-links button {
  min-width: 0;
  color: hsl(var(--muted-foreground));
  cursor: pointer;
  background: hsl(var(--muted) / 45%);
  border: 1px solid transparent;
  border-radius: 7px;
}

.sa-control__project-context {
  display: flex;
  gap: 12px;
  align-items: center;
  min-height: 64px;
  padding: 12px 14px;
  color: hsl(var(--foreground));
  background: hsl(var(--muted) / 34%);
  border: 1px solid hsl(var(--border));
  border-radius: 7px;
}

.sa-control__project-context svg {
  flex: 0 0 auto;
  width: 20px;
  height: 20px;
  color: hsl(var(--primary));
}

.sa-control__project-context div {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.sa-control__project-context b,
.sa-asset-links b {
  font-size: 14px;
  color: hsl(var(--foreground));
}

.sa-control__project-context > div > span:not(.sa-control__field-heading),
.sa-asset-links span {
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 12px;
  line-height: 1.5;
}

.sa-control__tab--on {
  color: hsl(var(--foreground));
  background: hsl(var(--background));
  border-color: hsl(var(--primary) / 55%);
}

.sa-control__profile {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  padding: 12px;
  background: hsl(var(--muted) / 34%);
  border: 1px solid hsl(var(--border));
  border-radius: 7px;
}

.sa-control__profile select,
.sa-run-filter input,
.sa-run-filter select {
  height: 34px;
  padding: 0 9px;
  color: hsl(var(--foreground));
  background: hsl(var(--background));
  border: 1px solid hsl(var(--border));
  border-radius: 6px;
}

.sa-control__body {
  display: grid;
  grid-template-columns: 252px minmax(0, 1fr);
  gap: 14px;
  align-items: start;
}

.sa-control__main {
  min-width: 0;
}

.sa-control__sidebar {
  position: sticky;
  top: 12px;
  display: grid;
  gap: 12px;
  padding: 12px;
}

.sa-control__nav-section {
  display: grid;
  gap: 7px;
  padding: 8px;
  border: 1px solid transparent;
  border-radius: 8px;
}

.sa-control__nav-section--active {
  background: hsl(var(--muted) / 35%);
  border-color: hsl(var(--border));
}

.sa-control__nav-heading {
  display: flex;
  gap: 8px;
  align-items: flex-start;
  min-width: 0;
  padding: 2px 2px 5px;
}

.sa-control__nav-heading svg {
  flex: 0 0 auto;
  width: 16px;
  height: 16px;
  margin-top: 2px;
  color: hsl(var(--primary));
}

.sa-control__nav-heading div {
  display: grid;
  gap: 2px;
  min-width: 0;
}

.sa-control__nav-heading b {
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 12.5px;
  line-height: 1.35;
  white-space: nowrap;
}

.sa-control__nav-heading span {
  font-size: 11.5px;
  line-height: 1.45;
  color: hsl(var(--muted-foreground));
}

.sa-control__tab {
  display: inline-flex;
  gap: 5px;
  align-items: center;
  justify-content: flex-start;
  width: 100%;
  height: 32px;
  padding: 0 8px;
  font-size: 12px;
  white-space: nowrap;
}

.sa-control__errors {
  display: grid;
  gap: 6px;
}

.sa-control__errors div {
  display: flex;
  gap: 10px;
  align-items: center;
  padding: 8px 10px;
  font-size: 12px;
  color: hsl(0deg 78% 32%);
  background: hsl(0deg 70% 50% / 8%);
  border: 1px solid hsl(0deg 70% 50% / 18%);
  border-radius: 7px;
}

.dark .sa-control__errors div {
  color: hsl(0deg 92% 82%);
  background: hsl(0deg 70% 50% / 14%);
  border-color: hsl(0deg 70% 60% / 32%);
}

.sa-control__loading,
.sa-empty {
  padding: 10px 12px;
  font-size: 12.5px;
  line-height: 1.55;
  color: hsl(var(--muted-foreground));
  border: 1px dashed hsl(var(--border));
  border-radius: 8px;
}

.sa-control__truth-state {
  padding: 4px 12px;
  font-size: 12px;
  line-height: 1.5;
  color: hsl(var(--muted-foreground));
}

/* 明暗主题分别取色,保证 12px 文本对比度 ≥ 4.5:1 */
.sa-control__truth-state[data-tone='bad'] {
  color: hsl(0deg 70% 42%);
}

.sa-control__truth-state[data-tone='warning'] {
  color: hsl(38deg 92% 28%);
}

.sa-control__truth-state[data-tone='ok'] {
  color: hsl(158deg 58% 28%);
}

html.dark .sa-control__truth-state[data-tone='bad'] {
  color: hsl(0deg 85% 68%);
}

html.dark .sa-control__truth-state[data-tone='warning'] {
  color: hsl(38deg 90% 58%);
}

html.dark .sa-control__truth-state[data-tone='ok'] {
  color: hsl(158deg 55% 58%);
}

.sa-view-intro {
  display: flex;
  gap: 12px;
  align-items: flex-start;
  justify-content: space-between;
  padding: 12px 14px;
  margin-bottom: 12px;
  background: hsl(var(--card));
  border: 1px solid hsl(var(--border));
  border-radius: 8px;
}

.sa-view-intro__eyebrow {
  display: block;
  margin-bottom: 4px;
  font-size: 11.5px;
  font-weight: 600;
}

.sa-view-intro__scope {
  display: flex;
  flex: 0 0 auto;
  flex-wrap: wrap;
  gap: 6px;
  justify-content: flex-end;
  max-width: 46%;
}

.sa-view-intro__scope span {
  max-width: 220px;
  padding: 3px 8px;
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 12px;
  color: hsl(var(--muted-foreground));
  white-space: nowrap;
  background: hsl(var(--muted) / 55%);
  border-radius: 6px;
}

.sa-list-audit {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  padding: 8px 10px;
  margin: -4px 0 12px;
  font-size: 12px;
  color: hsl(var(--muted-foreground));
  background: hsl(var(--muted) / 36%);
  border: 1px solid hsl(var(--border));
  border-radius: 8px;
}

.sa-list-audit span {
  display: inline-flex;
  flex: 1 1 280px;
  gap: 6px;
  align-items: center;
  min-width: 0;
  max-width: 100%;
  padding: 3px 8px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  background: hsl(var(--card));
  border: 1px solid hsl(var(--border));
  border-radius: 6px;
}

.sa-list-audit b {
  flex: 0 0 auto;
  color: hsl(var(--foreground));
}

.sa-list-audit em {
  display: block;
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  font-style: normal;
  white-space: nowrap;
}

.sa-overview {
  display: grid;
  gap: 12px;
}

.sa-risk-strip,
.sa-cockpit-panel,
.sa-cockpit-kpi,
.sa-asset-matrix button {
  background: hsl(var(--card));
  border: 1px solid hsl(var(--border));
  border-radius: 8px;
}

.sa-risk-strip {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  padding: 13px 14px;
  border-left-width: 4px;
}

.sa-risk-strip h3,
.sa-risk-strip p {
  margin: 0;
}

.sa-risk-strip span,
.sa-cockpit-kpi span,
.sa-cockpit-kpi em,
.sa-cockpit-panel em,
.sa-asset-matrix em {
  font-size: 12px;
  font-style: normal;
  color: hsl(var(--muted-foreground));
}

.sa-risk-strip h3 {
  margin-top: 3px;
  font-size: 18px;
  font-weight: 700;
}

.sa-risk-strip p {
  margin-top: 3px;
  font-size: 12.5px;
  color: hsl(var(--muted-foreground));
}

.sa-risk-strip--bad {
  border-left-color: hsl(0deg 70% 50%);
}

.sa-risk-strip--warning {
  border-left-color: hsl(38deg 92% 50%);
}

.sa-risk-strip--ok {
  border-left-color: hsl(158deg 58% 42%);
}

.sa-risk-strip--unknown {
  border-left-color: hsl(var(--muted-foreground) / 55%);
}

.sa-cockpit-kpis,
.sa-cockpit-lanes,
.sa-asset-matrix {
  display: grid;
  gap: 10px;
}

.sa-cockpit-kpis {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

.sa-cockpit-kpi {
  display: grid;
  gap: 5px;
  min-width: 0;
  padding: 12px;
  text-align: left;
  cursor: pointer;
}

.sa-cockpit-kpi svg {
  width: 17px;
  height: 17px;
  color: hsl(var(--primary));
}

.sa-cockpit-kpi b {
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 24px;
  font-variant-numeric: tabular-nums;
  line-height: 1.1;
  white-space: nowrap;
}

.sa-cockpit-kpi--bad {
  border-color: hsl(0deg 70% 50% / 30%);
}

.sa-cockpit-kpi--warning {
  border-color: hsl(38deg 92% 50% / 35%);
}

.sa-cockpit-kpi--ok {
  border-color: hsl(158deg 58% 42% / 28%);
}

.sa-cockpit-kpi--unknown {
  color: hsl(var(--muted-foreground));
  border-color: hsl(var(--muted-foreground) / 30%);
}

.sa-cockpit-lanes {
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) minmax(280px, 1.35fr);
}

.sa-cockpit-panel {
  display: grid;
  gap: 8px;
  min-width: 0;
  padding: 12px;
}

.sa-cockpit-panel header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  min-width: 0;
}

.sa-cockpit-panel header span {
  font-size: 13px;
  font-weight: 700;
}

.sa-cockpit-panel header b {
  font-size: 18px;
  font-variant-numeric: tabular-nums;
}

.sa-cockpit-row,
.sa-asset-matrix button {
  display: grid;
  gap: 3px;
  min-width: 0;
  padding: 8px;
  text-align: left;
  cursor: pointer;
}

.sa-cockpit-row {
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  background: hsl(var(--muted) / 35%);
  border: 1px solid transparent;
  border-radius: 7px;
}

.sa-cockpit-row:hover,
.sa-cockpit-kpi:hover,
.sa-asset-matrix button:hover {
  border-color: hsl(var(--primary) / 55%);
}

.sa-cockpit-row span,
.sa-asset-matrix span {
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 12.5px;
  font-weight: 700;
  white-space: nowrap;
}

.sa-cockpit-row em {
  grid-column: 1 / -1;
}

.sa-asset-matrix {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.sa-asset-matrix button {
  background: hsl(var(--muted) / 30%);
}

.sa-control__grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.sa-control-card,
.sa-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 13px;
}

.sa-control-card {
  min-height: 178px;
}

.sa-control-card__head,
.sa-panel__head,
.sa-panel-toolbar,
.sa-row__main {
  display: flex;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
}

.sa-panel-toolbar {
  align-items: flex-start;
  padding-bottom: 10px;
  border-bottom: 1px solid hsl(var(--border));
}

.sa-panel-toolbar > div {
  min-width: 0;
}

.sa-panel-toolbar h3,
.sa-subtitle {
  margin: 0;
  font-size: 14px;
  font-weight: 700;
  line-height: 1.4;
}

.sa-panel-toolbar p,
.sa-view-intro p,
.sa-note {
  max-width: 760px;
}

.sa-subtitle {
  padding-top: 4px;
}

.sa-control-card__head span,
.sa-control-card__head b {
  font-size: 13px;
}

.sa-control-card__head span,
.sa-panel h2,
.sa-boundary h2 {
  font-weight: 700;
}

.sa-control-card__kv {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  margin: 0;
}

.sa-control-card__kv div,
.sa-control-card__metrics div,
.sa-control-card__split > div,
.sa-boundary__grid div {
  min-width: 0;
  padding: 8px;
  background: hsl(var(--muted) / 42%);
  border-radius: 7px;
}

.sa-control-card__kv dt,
.sa-control-card__metrics span,
.sa-control-card__split span,
.sa-control-card__hint,
.sa-control-card__empty {
  font-size: 12px;
  color: hsl(var(--muted-foreground));
}

.sa-control-card__kv dd {
  margin: 3px 0 0;
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 12.5px;
  font-weight: 700;
  white-space: nowrap;
}

.sa-control-card__list,
.sa-panel {
  gap: 8px;
}

.sa-ready-row {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
  padding: 8px;
  background: hsl(var(--muted) / 42%);
  border-radius: 7px;
}

.sa-ready-row__main {
  display: flex;
  gap: 8px;
  align-items: center;
  justify-content: space-between;
}

.sa-ready-row__main > span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 12.5px;
  font-weight: 700;
}

.sa-ready-row__details {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.sa-ready-row__details span {
  max-width: 100%;
  padding: 2px 7px;
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 11.5px;
  color: hsl(var(--muted-foreground));
  white-space: nowrap;
  background: hsl(var(--background));
  border: 1px solid hsl(var(--border));
  border-radius: 6px;
}

.sa-control-card__metrics,
.sa-boundary__grid,
.sa-asset-links {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.sa-control-card__metrics b {
  display: block;
  margin-top: 2px;
  font-size: 16px;
}

.sa-control-card__hint,
.sa-control-card__empty,
.sa-row p {
  margin: 0;
  line-height: 1.6;
}

.sa-control-card__split {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.sa-control-card__split p {
  margin: 5px 0 0;
  font-size: 12.5px;
}

.sa-status,
.sa-risk {
  padding: 2px 8px;
  border-radius: 6px;
}

.sa-status--ok {
  color: hsl(158deg 58% 30%);
  background: hsl(158deg 58% 42% / 13%);
}

.sa-status--bad {
  color: hsl(0deg 70% 42%);
  background: hsl(0deg 70% 50% / 12%);
}

.sa-status--unknown,
.sa-risk {
  color: hsl(var(--muted-foreground));
  background: hsl(var(--muted));
}

.sa-row {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 11px;
  border: 1px solid hsl(var(--border));
  border-radius: 8px;
}

.sa-row__main > div {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.sa-row code {
  font-size: 11px;
  color: hsl(var(--muted-foreground));
}

.sa-row p {
  font-size: 12.5px;
  color: hsl(var(--muted-foreground));
}

.sa-row__chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.sa-row__chips span {
  max-width: 100%;
  padding: 2px 7px;
  font-size: 11px;
  color: hsl(var(--muted-foreground));
  overflow-wrap: anywhere;
  background: hsl(var(--muted));
  border-radius: 6px;
}

.sa-run-filter {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.sa-run-filter input,
.sa-run-filter select {
  width: 260px;
}

.sa-run-filter--wide input {
  width: min(260px, 100%);
}

.sa-table-section {
  display: grid;
  gap: 10px;
  padding: 12px;
  overflow: hidden;
  background: hsl(var(--card));
  border: 1px solid hsl(var(--border));
  border-radius: 8px;
}

.sa-table-controls {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.sa-table-controls input,
.sa-table-controls select {
  width: min(280px, 100%);
  min-height: 34px;
  padding: 6px 9px;
  font-size: 12.5px;
  color: hsl(var(--foreground));
  background: hsl(var(--background));
  border: 1px solid hsl(var(--border));
  border-radius: 6px;
}

.sa-table-controls span {
  padding: 3px 8px;
  font-size: 11.5px;
  color: hsl(var(--muted-foreground));
  background: hsl(var(--muted) / 60%);
  border-radius: 6px;
}

.sa-approval-grid {
  min-height: 320px;
}

.sa-approval-preview {
  display: block;
  max-width: 360px;
  overflow: hidden;
  text-overflow: ellipsis;
  color: hsl(var(--muted-foreground));
  white-space: nowrap;
}

.sa-approval-modal,
.sa-approval-drawer,
.sa-governance-action,
.sa-governance-detail {
  display: grid;
  gap: 14px;
}

.sa-approval-modal__form {
  margin-top: 2px;
}

.sa-approval-modal__scope {
  display: grid;
  gap: 4px;
  font-size: 12px;
  color: hsl(var(--muted-foreground));
}

.sa-approval-drawer__section {
  display: grid;
  gap: 8px;
}

.sa-approval-drawer__section h4 {
  margin: 0;
  font-size: 13px;
  font-weight: 700;
  color: hsl(var(--foreground));
}

.sa-approval-drawer__section pre {
  max-height: 220px;
  padding: 10px;
  overflow: auto;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, 'Liberation Mono', monospace;
  font-size: 12px;
  color: hsl(var(--foreground));
  white-space: pre-wrap;
  background: hsl(var(--muted));
  border: 1px solid hsl(var(--border));
  border-radius: 8px;
}

.sa-governance-detail__heading {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  justify-content: space-between;
  min-width: 0;
}

.sa-governance-detail__heading b {
  display: block;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 14px;
  white-space: nowrap;
}

.sa-governance-detail__heading span {
  display: block;
  margin-top: 3px;
  font-size: 12px;
  color: hsl(var(--muted-foreground));
}

.sa-governance-tabs {
  display: inline-flex;
  width: fit-content;
  padding: 3px;
  background: hsl(var(--muted) / 50%);
  border: 1px solid hsl(var(--border));
  border-radius: 7px;
}

.sa-governance-tabs button {
  min-width: 58px;
  height: 28px;
  padding: 0 10px;
  font-size: 12px;
  color: hsl(var(--muted-foreground));
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: 5px;
}

.sa-governance-tabs button.is-active {
  font-weight: 700;
  color: hsl(var(--foreground));
  background: hsl(var(--card));
  box-shadow: 0 1px 2px hsl(var(--foreground) / 8%);
}

.sa-governance-detail__preview {
  max-height: 340px;
  padding: 10px;
  margin: 0;
  overflow: auto;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, 'Liberation Mono', monospace;
  font-size: 12px;
  line-height: 1.55;
  color: hsl(var(--foreground));
  overflow-wrap: anywhere;
  white-space: pre-wrap;
  background: hsl(var(--muted));
  border: 1px solid hsl(var(--border));
  border-radius: 8px;
}

.sa-boundary {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.sa-boundary__grid b {
  font-size: 13px;
}

.sa-boundary__grid p {
  margin-top: 4px;
}

.sa-action-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.sa-asset-links button {
  display: flex;
  flex-direction: column;
  gap: 5px;
  align-items: flex-start;
  padding: 10px;
  text-align: left;
}

.sa-asset-links button:hover {
  border-color: hsl(var(--primary) / 55%);
}

@media (max-width: 1180px) {
  .sa-control__body {
    grid-template-columns: 1fr;
  }

  .sa-control__sidebar {
    position: static;
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .sa-cockpit-kpis {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .sa-cockpit-lanes {
    grid-template-columns: 1fr;
  }

  .sa-control__grid,
  .sa-control-card__metrics,
  .sa-boundary__grid,
  .sa-asset-links {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 720px) {
  .sa-control {
    padding: 10px;
  }

  .sa-control__header,
  .sa-view-intro,
  .sa-panel-toolbar,
  .sa-panel__head {
    flex-direction: column;
    align-items: stretch;
  }

  .sa-control__header-main {
    flex-direction: column;
    align-items: stretch;
  }

  .sa-control__actions {
    flex-wrap: wrap;
    justify-content: flex-end;
  }

  .sa-control__scope-bar {
    grid-template-columns: 1fr;
  }

  .sa-control__main {
    order: 1;
  }

  .sa-control__sidebar {
    order: 2;
  }

  .sa-control__profile {
    width: 100%;
    min-width: 0;
  }

  .sa-view-intro__scope {
    justify-content: flex-start;
    width: 100%;
    max-width: none;
  }

  .sa-list-audit span {
    flex-basis: 100%;
    align-items: flex-start;
    white-space: normal;
  }

  .sa-list-audit em {
    overflow: visible;
    white-space: normal;
  }

  .sa-control__sidebar,
  .sa-cockpit-kpis,
  .sa-asset-matrix,
  .sa-control__grid,
  .sa-control-card__kv,
  .sa-control-card__metrics,
  .sa-control-card__split,
  .sa-boundary__grid,
  .sa-asset-links {
    grid-template-columns: 1fr;
  }

  .sa-run-filter,
  .sa-run-filter input,
  .sa-run-filter select {
    width: 100%;
  }
}
</style>
