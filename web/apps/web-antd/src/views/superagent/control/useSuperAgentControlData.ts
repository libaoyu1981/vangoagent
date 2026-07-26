import type {
  AdminDoctorStatus,
  AgentProfile,
  BackupStatus,
  BudgetStatus,
  ExtensionPackageEntry,
  GatewayHealth,
  GatewayReady,
  GovernanceStatus,
  KnowledgeRegistryEntry,
  McpServerStatus,
  MemoryItem,
  RagAdminStatus,
  RetentionCheckpointStatus,
  SecretStatus,
  SkillCatalogEntry,
  SkillProposalRecord,
  ToolCatalogEntry,
  UsageLedgerStatus,
} from './types';

import { computed, onMounted, onUnmounted, ref } from 'vue';

import { useStorage } from '@vueuse/core';

import {
  deleteAdminMemory,
  exportAdminMemories,
  getAdminApprovals,
  getAdminBackupStatus,
  getAdminBudgetStatus,
  getAdminConfigMigrationDiff,
  getAdminControlStatus,
  getAdminDoctorStatus,
  getAdminKnowledgeRegistry,
  getAdminMcpTools,
  getAdminMemoryReview,
  getAdminRagStatus,
  getAdminRetentionCheckpoint,
  getAdminSecretStatus,
  getAdminSkillProposals,
  getAdminUsage,
  getAgentProfiles,
  getExtensionPackages,
  getGatewayHealth,
  getGatewayReady,
  getMcpServers,
  getMemories,
  getSkills,
  getToolCatalog,
  searchMemories,
} from '#/api/superagent/control';

import { useApprovalsData } from './composables/useApprovalsData';
import { useAutomationData } from './composables/useAutomationData';
import { useControlRequestGuard } from './composables/useControlRequestGuard';
import { useEnterpriseImData } from './composables/useEnterpriseImData';
import { useRunsData } from './composables/useRunsData';

const DEFAULT_PROJECT = 'yanchang';

export type ControlTruthState =
  | 'empty'
  | 'error'
  | 'forbidden'
  | 'integrity_error'
  | 'loading'
  | 'no_telemetry'
  | 'partial'
  | 'ready'
  | 'stale'
  | 'unknown'
  | 'unsupported';

function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : String(error);
}

function truthStateForErrors(
  errors: Record<string, string>,
  scopedSuccessCount = 0,
): ControlTruthState {
  const messages = Object.values(errors).join(' ').toLowerCase();
  if (!messages) return 'ready';
  if (/\b(401|403)\b|forbidden|unauthorized/.test(messages)) return 'forbidden';
  if (/\b501\b|unsupported/.test(messages)) return 'unsupported';
  if (/integrity|tamper|unverifiable/.test(messages)) return 'integrity_error';
  if (/scope_response_mismatch|scope_response_missing/.test(messages)) return 'stale';
  if (/no[_\s-]?telemetry|missing[_\s-]?telemetry/.test(messages)) return 'no_telemetry';
  if (scopedSuccessCount === 0) return 'error';
  return 'partial';
}

type ScopeSnapshot = Readonly<{ profileKey: string; project: string }>;

function hasMeaningfulData(value: unknown): boolean {
  if (Array.isArray(value)) return value.length > 0;
  if (!value || typeof value !== 'object') return false;
  return Object.entries(value as Record<string, unknown>).some(([key, nestedValue]) => {
    if (['profile_key', 'profile_scope', 'project', 'scope', 'tenant_id'].includes(key)) {
      return false;
    }
    if (nestedValue === null || nestedValue === undefined) return false;
    if (typeof nestedValue === 'boolean') return true;
    if (typeof nestedValue === 'number') return Number.isFinite(nestedValue);
    if (typeof nestedValue === 'string') return nestedValue.trim().length > 0;
    return hasMeaningfulData(nestedValue);
  });
}

function hasExplicitNoTelemetry(value: unknown): boolean {
  if (!value) return false;
  if (typeof value === 'string') {
    return /no[_\s-]?telemetry|missing[_\s-]?telemetry/i.test(value);
  }
  if (Array.isArray(value)) return value.some((item) => hasExplicitNoTelemetry(item));
  if (typeof value !== 'object') return false;
  return Object.entries(value as Record<string, unknown>).some(([key, nestedValue]) => {
    if (/coverage|reason|state|status/i.test(key) && hasExplicitNoTelemetry(nestedValue)) {
      return true;
    }
    return hasExplicitNoTelemetry(nestedValue);
  });
}

function fulfilledCount(results: Array<PromiseSettledResult<unknown>>) {
  return results.filter((result) => result.status === 'fulfilled').length;
}

function truthStateForOverview(
  errors: Record<string, string>,
  scopedResults: Array<PromiseSettledResult<unknown>>,
  overviewData: unknown[],
): ControlTruthState {
  const errorState = truthStateForErrors(errors, fulfilledCount(scopedResults));
  if (errorState !== 'ready') return errorState;
  if (overviewData.some((item) => hasExplicitNoTelemetry(item))) return 'no_telemetry';
  if (!overviewData.some((item) => hasMeaningfulData(item))) return 'empty';
  return 'ready';
}

function canonicalScopeOf(value: unknown): null | Record<string, unknown> {
  if (!value || typeof value !== 'object') return null;
  const response = value as { data?: unknown; scope?: unknown };
  if (response.scope && typeof response.scope === 'object') {
    return response.scope as Record<string, unknown>;
  }
  if (
    response.data &&
    typeof response.data === 'object' &&
    (response.data as { scope?: unknown }).scope &&
    typeof (response.data as { scope?: unknown }).scope === 'object'
  ) {
    return (response.data as { scope: Record<string, unknown> }).scope;
  }
  return null;
}

function scopeValue(value: unknown) {
  return String(value ?? '').trim();
}

function requireCanonicalScope<T>(
  result: PromiseSettledResult<T>,
  expected: ScopeSnapshot,
  surface: string,
): PromiseSettledResult<T> {
  if (result.status !== 'fulfilled') return result;
  const scope = canonicalScopeOf(result.value);
  if (!scope) {
    return { status: 'rejected', reason: new Error(`scope_response_missing:${surface}`) };
  }
  const projectMatches = scopeValue(scope.project) === expected.project;
  const profileNotApplicable = scope.profile_scope === 'not_applicable';
  const profileMatches = profileNotApplicable || scopeValue(scope.profile_key) === expected.profileKey;
  if (!projectMatches || !profileMatches) {
    return { status: 'rejected', reason: new Error(`scope_response_mismatch:${surface}`) };
  }
  return result;
}

function countBy<T>(items: T[], keyFn: (item: T) => string) {
  return items.reduce<Record<string, number>>((acc, item) => {
    const key = keyFn(item);
    acc[key] = (acc[key] ?? 0) + 1;
    return acc;
  }, {});
}

function mcpStatus(server: McpServerStatus) {
  if (!server.enabled) return 'disabled';
  return server.health?.status || 'unknown';
}

export function useSuperAgentControlData() {
  const project = ref(DEFAULT_PROJECT);
  const profileKey = useStorage(
    () => `sa-control-profile-key:${project.value}`,
    '',
    undefined,
    { listenToStorageChanges: false },
  );
  const health = ref<GatewayHealth | null>(null);
  const ready = ref<GatewayReady | null>(null);
  const profiles = ref<AgentProfile[]>([]);
  const toolCatalog = ref<ToolCatalogEntry[]>([]);
  const adminMcpTools = ref<ToolCatalogEntry[]>([]);
  const mcpServers = ref<McpServerStatus[]>([]);
  const extensionPackages = ref<ExtensionPackageEntry[]>([]);
  const skillCatalog = ref<SkillCatalogEntry[]>([]);
  const skillProposals = ref<SkillProposalRecord[]>([]);
  const skillProposalSummary = ref<Record<string, any>>({});
  const budgetStatus = ref<BudgetStatus | null>(null);
  const governanceStatus = ref<GovernanceStatus | null>(null);
  const ragStatus = ref<null | RagAdminStatus>(null);
  const knowledgeRegistry = ref<KnowledgeRegistryEntry[]>([]);
  const knowledgeRegistrySummary = ref<Record<string, any>>({});
  const memories = ref<MemoryItem[]>([]);
  const memoryReview = ref<MemoryItem[]>([]);
  const memoryReviewSummary = ref<Record<string, any>>({});
  const memorySearchQuery = ref('');
  const memoryExport = ref<null | Record<string, any>>(null);
  const secretStatus = ref<SecretStatus[]>([]);
  const secretSummary = ref<Record<string, number>>({});
  const configMigrationDiff = ref<null | Record<string, any>>(null);
  const doctorStatus = ref<AdminDoctorStatus | null>(null);
  const usageLedger = ref<null | UsageLedgerStatus>(null);
  const backupStatus = ref<BackupStatus | null>(null);
  const retentionCheckpoint = ref<null | RetentionCheckpointStatus>(null);
  const authzSource = ref('');
  const loading = ref(false);
  const overviewAppliedScope = ref('unknown');
  const overviewTruthState = ref<ControlTruthState>('unknown');
  const errors = ref<Record<string, string>>({});
  const refreshingScopes = ref<Record<string, boolean>>({});
  const pageVisible = ref(true);
  const requestGuard = useControlRequestGuard();

  function updatePageVisible() {
    pageVisible.value =
      typeof document === 'undefined' || document.visibilityState !== 'hidden';
  }

  onMounted(() => {
    updatePageVisible();
    document.addEventListener('visibilitychange', updatePageVisible);
  });

  onUnmounted(() => {
    document.removeEventListener('visibilitychange', updatePageVisible);
  });

  function setRefreshing(scope: string, value: boolean) {
    refreshingScopes.value = { ...refreshingScopes.value, [scope]: value };
  }

  async function guardedRefresh<T>(
    scope: string,
    task: (signal: AbortSignal) => Promise<T>,
    apply: (result: T) => void,
    fail: (error: unknown) => void,
  ) {
    if (!pageVisible.value) return;
    const { generation, signal } = requestGuard.begin(scope);
    setRefreshing(scope, true);
    try {
      const result = await task(signal);
      if (requestGuard.isCurrent(scope, generation)) apply(result);
    } catch (error) {
      if (requestGuard.isCurrent(scope, generation)) fail(error);
    } finally {
      if (requestGuard.isCurrent(scope, generation)) setRefreshing(scope, false);
      requestGuard.finish(scope, generation);
    }
  }

  const refreshContext = {
    errorMessage,
    errors,
    guardedRefresh,
    profileKey,
    project,
  };
  const {
    approvalSummary,
    approvals,
    refreshApprovals,
  } = useApprovalsData(refreshContext);
  const {
    automationStatus,
    automationSummary,
    refreshAutomation,
    runAutomationFireDue,
  } = useAutomationData(refreshContext);
  const {
    enterpriseImStatus,
    enterpriseImSummary,
    refreshEnterpriseIm,
  } = useEnterpriseImData(refreshContext);
  const {
    conversationId,
    evidenceExport,
    refreshEvidence,
    refreshRunEvidence,
    refreshRunExplorer,
    refreshRunTraceByRun,
    refreshTrace,
    runSummaries,
    runSummary,
    selectedRunId,
    traceEvents,
    visibleTraceEvents,
  } = useRunsData(refreshContext);

  const availableProfiles = computed(() =>
    profiles.value.filter(
      (item) =>
        item.project_code === project.value && item.available !== false,
    ),
  );

  const activeProfile = computed(() =>
    availableProfiles.value.find((item) => item.key === profileKey.value),
  );

  const activeProfileLabel = computed(
    () => activeProfile.value?.name || '项目默认 Agent',
  );

  const filteredMcpServers = computed(() =>
    mcpServers.value.filter(
      (server) => !server.project || server.project === project.value,
    ),
  );

  const toolRiskSummary = computed(() =>
    countBy(toolCatalog.value, (item) => item.risk_level || 'medium'),
  );

  const toolApprovalCount = computed(
    () => toolCatalog.value.filter((item) => item.requires_approval).length,
  );

  const mcpStatusSummary = computed(() =>
    countBy(filteredMcpServers.value, mcpStatus),
  );

  const mcpGateSummary = computed(() => ({
    disabled: adminMcpTools.value.filter((item) => item.enabled === false)
      .length,
    missingApprovalAdapter: adminMcpTools.value.filter(
      (item) => item.disabled_reason === 'missing_approval_adapter',
    ).length,
    requiresApproval: adminMcpTools.value.filter(
      (item) => item.requires_approval,
    ).length,
    writeOrHighRisk: adminMcpTools.value.filter(
      (item) => item.side_effect === 'write' || item.risk_level === 'high',
    ).length,
  }));

  const budgetLimitEntries = computed(() =>
    Object.entries(budgetStatus.value?.effective_limits ?? {}),
  );

  const governanceHardEntries = computed(() =>
    Object.entries(governanceStatus.value?.hard_requirements ?? {}),
  );

  const secretSummaryEntries = computed(() =>
    Object.entries(secretSummary.value),
  );

  const packageStatusSummary = computed(() =>
    countBy(extensionPackages.value, (item) =>
      item.enabled === false
        ? 'disabled'
        : item.status || (item.available === false ? 'unavailable' : 'enabled'),
    ),
  );

  const skillStatusSummary = computed(() =>
    countBy(skillCatalog.value, (item) =>
      item.enabled === false
        ? 'disabled'
        : (item.available === false
          ? 'unavailable'
          : 'enabled'),
    ),
  );

  function normalizeProfileForProject() {
    if (!profileKey.value) return;
    const matched = profiles.value.some(
      (item) =>
        item.key === profileKey.value &&
        item.project_code === project.value &&
        item.available !== false,
    );
    if (!matched) profileKey.value = '';
  }

  function setProject(nextProject: string) {
    const normalizedProject = nextProject.trim() || DEFAULT_PROJECT;
    if (project.value === normalizedProject) return;
    project.value = normalizedProject;
    normalizeProfileForProject();
    requestGuard.invalidate('overview');
    overviewTruthState.value = 'unknown';
  }

  function setProfileKey(nextProfileKey: string) {
    profileKey.value = nextProfileKey;
    requestGuard.invalidate('overview');
    overviewTruthState.value = 'unknown';
  }

  async function refreshOverview() {
    const snapshot: ScopeSnapshot = Object.freeze({
      profileKey: String(profileKey.value || ''),
      project: String(project.value || ''),
    });
    const { generation, signal } = requestGuard.begin('overview');
    const isCurrentOverview = () =>
      requestGuard.isCurrent('overview', generation) &&
      project.value === snapshot.project &&
      profileKey.value === snapshot.profileKey;

    loading.value = true;
    overviewTruthState.value = 'loading';
    errors.value = {};

    try {
      const [healthResult, readyResult, profilesResult] =
        await Promise.allSettled([
          getGatewayHealth(signal),
          getGatewayReady(signal),
          getAgentProfiles(snapshot.project, snapshot.profileKey, signal),
        ]);
      if (!isCurrentOverview()) return;

      const canonicalProfilesResult = requireCanonicalScope(
        profilesResult,
        snapshot,
        'agent_profiles',
      );

    if (healthResult.status === 'fulfilled') health.value = healthResult.value;
    else errors.value.health = errorMessage(healthResult.reason);

    if (readyResult.status === 'fulfilled') ready.value = readyResult.value;
    else errors.value.ready = errorMessage(readyResult.reason);

    if (canonicalProfilesResult.status === 'fulfilled') {
      profiles.value = canonicalProfilesResult.value.data || [];
      authzSource.value =
        canonicalProfilesResult.value.authz_source || authzSource.value;
      normalizeProfileForProject();
      if (profileKey.value !== snapshot.profileKey) {
        // 存储的 profile 已失效并被 normalize 清空:当前快照作废,
        // 立即以新 scope 重新加载(新一轮 profileKey 为空,normalize 不会再次触发)
        void refreshOverview();
        return;
      }
    } else {
      profiles.value = [];
      errors.value.profiles = errorMessage(canonicalProfilesResult.reason);
    }

      const [toolsResult, mcpResult, packagesResult, skillsResult] =
        await Promise.allSettled([
          getToolCatalog(snapshot.project, snapshot.profileKey, signal),
          getMcpServers(snapshot.project, snapshot.profileKey, signal),
          getExtensionPackages(snapshot.project, snapshot.profileKey, signal),
          getSkills(snapshot.project, snapshot.profileKey, signal),
        ]);
      if (!isCurrentOverview()) return;

      const canonicalToolsResult = requireCanonicalScope(toolsResult, snapshot, 'tool_catalog');
      const canonicalMcpResult = requireCanonicalScope(mcpResult, snapshot, 'mcp_servers');
      const canonicalPackagesResult = requireCanonicalScope(packagesResult, snapshot, 'extension_packages');
      const canonicalSkillsResult = requireCanonicalScope(skillsResult, snapshot, 'extension_skills');

    if (canonicalToolsResult.status === 'fulfilled') {
      toolCatalog.value = canonicalToolsResult.value.data || [];
      authzSource.value = canonicalToolsResult.value.authz_source || authzSource.value;
    } else {
      toolCatalog.value = [];
      errors.value.tools = errorMessage(canonicalToolsResult.reason);
    }

    if (canonicalMcpResult.status === 'fulfilled') {
      mcpServers.value = canonicalMcpResult.value.data || [];
    } else {
      mcpServers.value = [];
      errors.value.mcp = errorMessage(canonicalMcpResult.reason);
    }

    if (canonicalPackagesResult.status === 'fulfilled') {
      extensionPackages.value = canonicalPackagesResult.value.data || [];
    } else {
      extensionPackages.value = [];
      errors.value.packages = errorMessage(canonicalPackagesResult.reason);
    }

    if (canonicalSkillsResult.status === 'fulfilled') {
      skillCatalog.value = canonicalSkillsResult.value.data || [];
    } else {
      skillCatalog.value = [];
      errors.value.skills = errorMessage(canonicalSkillsResult.reason);
    }

      const [
        governanceResult,
        adminMcpToolsResult,
        approvalSummaryResult,
        budgetResult,
        ragResult,
        knowledgeRegistryResult,
        secretResult,
      ] = await Promise.allSettled([
        getAdminControlStatus(snapshot.project, snapshot.profileKey, signal),
        getAdminMcpTools(snapshot.project, snapshot.profileKey, signal),
        getAdminApprovals(snapshot.project, undefined, 1, signal),
        getAdminBudgetStatus(snapshot.project, snapshot.profileKey, signal),
        getAdminRagStatus(snapshot.project, snapshot.profileKey, signal),
        getAdminKnowledgeRegistry(snapshot.project, snapshot.profileKey, signal),
        getAdminSecretStatus(signal),
      ]);
      if (!isCurrentOverview()) return;

      const canonicalGovernanceResult = requireCanonicalScope(governanceResult, snapshot, 'control_status');
      const canonicalMcpToolsResult = requireCanonicalScope(adminMcpToolsResult, snapshot, 'admin_mcp_tools');
      const canonicalApprovalSummaryResult = requireCanonicalScope(approvalSummaryResult, snapshot, 'approvals');
      const canonicalBudgetResult = requireCanonicalScope(budgetResult, snapshot, 'budget');
      const canonicalRagResult = requireCanonicalScope(ragResult, snapshot, 'rag');
      const canonicalKnowledgeRegistryResult = requireCanonicalScope(knowledgeRegistryResult, snapshot, 'knowledge_registry');

    if (canonicalGovernanceResult.status === 'fulfilled') {
      governanceStatus.value = canonicalGovernanceResult.value.data || null;
    } else {
      governanceStatus.value = null;
      errors.value.governance = errorMessage(canonicalGovernanceResult.reason);
    }

    if (canonicalMcpToolsResult.status === 'fulfilled') {
      adminMcpTools.value = canonicalMcpToolsResult.value.data || [];
    } else {
      adminMcpTools.value = [];
      errors.value.mcpTools = errorMessage(canonicalMcpToolsResult.reason);
    }

    if (canonicalApprovalSummaryResult.status === 'fulfilled') {
      approvalSummary.value = canonicalApprovalSummaryResult.value.summary || {};
    } else {
      approvalSummary.value = {};
      errors.value.approvals = errorMessage(canonicalApprovalSummaryResult.reason);
    }

    if (canonicalBudgetResult.status === 'fulfilled') {
      budgetStatus.value = canonicalBudgetResult.value.data || null;
    } else {
      budgetStatus.value = null;
      errors.value.budget = errorMessage(canonicalBudgetResult.reason);
    }

    if (canonicalRagResult.status === 'fulfilled') {
      ragStatus.value = canonicalRagResult.value.data || null;
    } else {
      ragStatus.value = null;
      errors.value.rag = errorMessage(canonicalRagResult.reason);
    }

    if (canonicalKnowledgeRegistryResult.status === 'fulfilled') {
      knowledgeRegistry.value = canonicalKnowledgeRegistryResult.value.data || [];
      knowledgeRegistrySummary.value =
        canonicalKnowledgeRegistryResult.value.summary || {};
    } else {
      knowledgeRegistry.value = [];
      knowledgeRegistrySummary.value = {};
      errors.value.knowledgeRegistry = errorMessage(
        canonicalKnowledgeRegistryResult.reason,
      );
    }

    if (secretResult.status === 'fulfilled') {
      secretStatus.value = secretResult.value.data || [];
      secretSummary.value = secretResult.value.summary || {};
    } else {
      secretStatus.value = [];
      secretSummary.value = {};
      errors.value.secrets = errorMessage(secretResult.reason);
    }

      overviewTruthState.value = truthStateForOverview(
        errors.value,
        [
          canonicalProfilesResult,
          canonicalToolsResult,
          canonicalMcpResult,
          canonicalPackagesResult,
          canonicalSkillsResult,
          canonicalGovernanceResult,
          canonicalMcpToolsResult,
          canonicalApprovalSummaryResult,
          canonicalBudgetResult,
          canonicalRagResult,
          canonicalKnowledgeRegistryResult,
        ],
        [
          profiles.value,
          toolCatalog.value,
          mcpServers.value,
          extensionPackages.value,
          skillCatalog.value,
          governanceStatus.value,
          adminMcpTools.value,
          approvalSummary.value,
          budgetStatus.value,
          ragStatus.value,
          knowledgeRegistry.value,
          knowledgeRegistrySummary.value,
          secretStatus.value,
          secretSummary.value,
        ],
      );
      overviewAppliedScope.value = `${snapshot.project}/${snapshot.profileKey || 'default'}`;

    } finally {
      // 以 generation 判断归属:只要没有更新一轮的 refresh 接管,就必须复位 loading,
      // 避免 scope 比较在快照失效时把 loading 永久卡在 true
      if (requestGuard.isCurrent('overview', generation)) loading.value = false;
      requestGuard.finish('overview', generation);
    }
  }

  async function refreshMemory() {
    const query = memorySearchQuery.value.trim();
    await guardedRefresh(
      'memory',
      () =>
        query
          ? searchMemories(project.value, profileKey.value, query)
          : getMemories(project.value, profileKey.value),
      (result) => {
        memories.value = result.data || [];
        delete errors.value.memory;
      },
      (error) => {
        memories.value = [];
        errors.value.memory = errorMessage(error);
      },
    );
  }

  async function refreshMemoryReview() {
    await guardedRefresh(
      'memoryReview',
      () => getAdminMemoryReview(project.value, profileKey.value),
      (result) => {
        memoryReview.value = result.data || [];
        memoryReviewSummary.value = result.summary || {};
        delete errors.value.memoryReview;
      },
      (error) => {
        memoryReview.value = [];
        memoryReviewSummary.value = {};
        errors.value.memoryReview = errorMessage(error);
      },
    );
  }

  async function deleteMemory(memoryId: number, userId = '') {
    if (!userId) {
      errors.value.memory = 'missing memory user_id';
      return;
    }
    await deleteAdminMemory(memoryId, userId, project.value, profileKey.value);
    await Promise.all([refreshMemory(), refreshMemoryReview()]);
  }

  async function exportMemory(userId = '') {
    if (!userId) {
      errors.value.memory = 'missing memory user_id';
      return;
    }
    const result = await exportAdminMemories(userId, project.value, profileKey.value);
    memoryExport.value = result.data || null;
    delete errors.value.memory;
  }

  async function refreshSkillProposals() {
    await guardedRefresh(
      'skillProposals',
      () => getAdminSkillProposals(project.value, profileKey.value),
      (result) => {
        skillProposals.value = result.data || [];
        skillProposalSummary.value = result.summary || {};
        delete errors.value.skillProposals;
      },
      (error) => {
        skillProposals.value = [];
        skillProposalSummary.value = {};
        errors.value.skillProposals = errorMessage(error);
      },
    );
  }

  async function refreshConfigMigrationDiff(domain: string, version?: number) {
    const snapshot = Object.freeze({ project: project.value, profileKey: profileKey.value });
    await guardedRefresh(
      'configMigrationDiff',
      (signal) => getAdminConfigMigrationDiff(domain, snapshot.project, snapshot.profileKey, version, signal),
      (result) => {
        configMigrationDiff.value = result.data || null;
        delete errors.value.configMigration;
      },
      (error) => {
        configMigrationDiff.value = null;
        errors.value.configMigration = errorMessage(error);
      },
    );
  }

  async function refreshDoctor() {
    const snapshot = Object.freeze({ project: project.value, profileKey: profileKey.value });
    await guardedRefresh(
      'doctor',
      (signal) => getAdminDoctorStatus(snapshot.project, snapshot.profileKey, signal),
      (result) => {
        doctorStatus.value = result.data || null;
        delete errors.value.doctor;
      },
      (error) => {
        doctorStatus.value = null;
        errors.value.doctor = errorMessage(error);
      },
    );
  }

  async function refreshOps() {
    const [usageResult, backupResult, retentionResult] =
      await Promise.allSettled([
        getAdminUsage(project.value, profileKey.value),
        getAdminBackupStatus(project.value, profileKey.value),
        getAdminRetentionCheckpoint(project.value, profileKey.value),
      ]);

    if (usageResult.status === 'fulfilled') {
      usageLedger.value = usageResult.value.data || null;
      delete errors.value.usage;
    } else {
      usageLedger.value = null;
      errors.value.usage = errorMessage(usageResult.reason);
    }

    if (backupResult.status === 'fulfilled') {
      backupStatus.value = backupResult.value.data || null;
      delete errors.value.backup;
    } else {
      backupStatus.value = null;
      errors.value.backup = errorMessage(backupResult.reason);
    }

    if (retentionResult.status === 'fulfilled') {
      retentionCheckpoint.value = retentionResult.value.data || null;
      delete errors.value.retention;
    } else {
      retentionCheckpoint.value = null;
      errors.value.retention = errorMessage(retentionResult.reason);
    }
  }

  return {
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
    conversationId,
    configMigrationDiff,
    doctorStatus,
    deleteMemory,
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
    loading,
    overviewTruthState,
    overviewAppliedScope,
    knowledgeRegistry,
    knowledgeRegistrySummary,
    memories,
    memoryExport,
    memoryReview,
    memoryReviewSummary,
    memorySearchQuery,
    mcpGateSummary,
    mcpServers,
    mcpStatusSummary,
    packageStatusSummary,
    pageVisible,
    profileKey,
    profiles,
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
    refreshMemory,
    refreshMemoryReview,
    refreshEvidence,
    refreshOverview,
    refreshRunEvidence,
    refreshRunExplorer,
    refreshRunTraceByRun,
    refreshSkillProposals,
    refreshTrace,
    runAutomationFireDue,
    secretStatus,
    secretSummary,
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
    toolApprovalCount,
    toolCatalog,
    toolRiskSummary,
    traceEvents,
    usageLedger,
    visibleTraceEvents,
  };
}

export { DEFAULT_PROJECT };
