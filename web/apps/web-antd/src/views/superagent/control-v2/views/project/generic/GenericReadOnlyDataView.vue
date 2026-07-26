<script setup lang="ts">
import { computed, ref } from 'vue';
import { useRoute } from 'vue-router';

import {
  Alert as AAlert,
  Button as AButton,
  Card as ACard,
  Col as ACol,
  Empty as AEmpty,
  message as antMessage,
  Row as ARow,
  Space as ASpace,
  Statistic as AStatistic,
  Table as ATable,
  Tag as ATag,
} from 'ant-design-vue';

import { CONTROL_VIEW_META, type ControlView } from '../../../../control/controlLabels';
import {
  type ControlV2EndpointResult,
  decideControlV2AutomationJob,
  decideControlV2AutomationWebhook,
  decideControlV2Config,
  fireDueControlV2Automation,
  proposeControlV2Config,
  readControlV2GenericView,
  resolveControlV2Approval,
  rollbackControlV2Config,
} from '../../../api/controlV2Data';
import AsyncState from '../../../components/AsyncState.vue';
import FreshnessIndicator from '../../../components/FreshnessIndicator.vue';
import StatusBadge from '../../../components/StatusBadge.vue';
import { promptActionReason } from '../../../composables/useActionReasonPrompt';
import { asyncStateForQuery, useControlV2Query } from '../../../composables/useControlV2Query';
import { useControlV2RouteContext } from '../../../composables/useControlV2RouteContext';

const route = useRoute();
const { profileKey, project, queryScopeKey } = useControlV2RouteContext();

const view = computed(() => (route.meta.controlView as ControlView | undefined) || 'overview');
const meta = computed(() => CONTROL_VIEW_META[view.value]);
const busyAction = ref('');

const actionEnabledViews = new Set<ControlView>(['approvals', 'automation', 'config']);
const hasWriteActions = computed(() => actionEnabledViews.has(view.value));

const viewQuery = useControlV2Query({
  fetcher: ({ signal }) =>
    readControlV2GenericView(view.value, project.value, profileKey.value, signal),
  key: () => `generic-view:${view.value}:${queryScopeKey.value}`,
  pollMs: 60_000,
  staleMs: 45_000,
});

const data = computed(() => viewQuery.data.value);
const endpoints = computed(() => data.value?.endpoints || []);
const readyCount = computed(() => endpoints.value.filter((endpoint) => endpoint.ok).length);
const failedCount = computed(() => endpoints.value.length - readyCount.value);
const rowCount = computed(() =>
  endpoints.value.reduce((total, endpoint) => total + endpoint.items.length, 0),
);
const serverScope = computed(() => endpoints.value.find((endpoint) => endpoint.scope)?.scope);
// 仅在服务端回显 canonical scope 时展示为已确认;客户端选择值不得冒充
const scopeConfirmed = computed(() => Boolean(serverScope.value));
const firstScope = computed(() => serverScope.value || { project: project.value });

const endpointColumns = [
  { dataIndex: 'label', title: 'Endpoint' },
  { dataIndex: 'path', ellipsis: true, title: 'Path' },
  { dataIndex: 'status', title: 'Status', width: 150 },
  { dataIndex: 'items', title: 'Rows', width: 90 },
  { dataIndex: 'durationMs', title: 'Latency', width: 110 },
];

const endpointRows = computed(() =>
  endpoints.value.map((endpoint) => ({
    ...endpoint,
    items: endpoint.items.length,
    rowKey: endpoint.key,
  })),
);

function displayValue(value: unknown) {
  if (value === null || value === undefined || value === '') return '-';
  if (typeof value === 'boolean') return value ? 'true' : 'false';
  if (typeof value === 'number') return String(value);
  if (typeof value === 'string') return value.length > 160 ? `${value.slice(0, 160)}...` : value;
  return JSON.stringify(value);
}

function columnKeys(endpoint: ControlV2EndpointResult) {
  const keys = new Set<string>();
  for (const item of endpoint.items.slice(0, 10)) {
    for (const key of Object.keys(item)) {
      if (key.startsWith('__')) continue;
      keys.add(key);
    }
  }
  return ['__collection', ...[...keys].slice(0, 7)];
}

function columnsFor(endpoint: ControlV2EndpointResult) {
  const columns = columnKeys(endpoint).map((key) => ({
    dataIndex: key,
    ellipsis: true,
    title: key === '__collection' ? 'Collection' : key,
  }));
  if (endpoint.items.some((item) => rowActionItems(endpoint, item).length > 0)) {
    columns.push({
      dataIndex: '__actions',
      ellipsis: false,
      title: '操作',
    });
  }
  return columns;
}

function payloadPreview(endpoint: ControlV2EndpointResult) {
  if (endpoint.payload === undefined) return 'No payload preview.';
  return JSON.stringify(endpoint.payload, null, 2);
}

function dataIndexKey(dataIndex: unknown) {
  if (Array.isArray(dataIndex)) return String(dataIndex[0] ?? '');
  return String(dataIndex ?? '');
}

function tableCell(record: Record<string, unknown>, dataIndex: unknown) {
  return record[dataIndexKey(dataIndex)];
}

function stringField(row: Record<string, unknown>, key: string) {
  const value = row[key];
  return value === null || value === undefined ? '' : String(value);
}

function numberField(row: Record<string, unknown>, key: string) {
  const value = Number(row[key]);
  return Number.isFinite(value) ? value : undefined;
}

async function runAction(key: string, label: string, execute: (reason: string) => Promise<unknown>) {
  const reason = await promptActionReason(label);
  if (!reason) return;
  busyAction.value = key;
  try {
    const result = await execute(reason);
    if (typeof result === 'object' && result !== null && (result as Record<string, unknown>).ok === false) {
      antMessage.error(`${label} 未生效:目标不存在或当前状态不允许该操作`);
      return;
    }
    antMessage.success(`${label} 已提交`);
    await viewQuery.refresh({ force: true });
  } catch (error) {
    const detail = error instanceof Error ? error.message : String(error);
    antMessage.error(`${label} 失败：${detail}`);
  } finally {
    busyAction.value = '';
  }
}

function approvalActions(endpoint: ControlV2EndpointResult, row: Record<string, unknown>) {
  if (endpoint.key !== 'approvals') return [];
  const approvalId = stringField(row, 'approval_id');
  if (!approvalId || stringField(row, 'status') !== 'pending') return [];
  const expectedVersion = stringField(row, 'expected_version') || stringField(row, 'current_version');
  return [
    {
      danger: false,
      key: `approval:${approvalId}:approve`,
      label: '批准',
      run: (reason: string) =>
        resolveControlV2Approval(
          approvalId,
          'approve',
          reason,
          project.value,
          profileKey.value,
          expectedVersion,
        ),
    },
    {
      danger: true,
      key: `approval:${approvalId}:reject`,
      label: '拒绝',
      run: (reason: string) =>
        resolveControlV2Approval(
          approvalId,
          'reject',
          reason,
          project.value,
          profileKey.value,
          expectedVersion,
        ),
    },
  ];
}

function configVersion(row: Record<string, unknown>) {
  return (
    numberField(row, 'latest_version') ||
    numberField(row, 'active_version') ||
    numberField(row, 'version')
  );
}

function configActions(endpoint: ControlV2EndpointResult, row: Record<string, unknown>) {
  if (endpoint.key !== 'config-migration') return [];
  const domain = stringField(row, 'domain');
  if (!domain) return [];
  const version = configVersion(row);
  const proposed = Number(row.proposed_count || 0) > 0;
  const approved = Number(row.approved_count || 0) > 0;
  const actions = [
    {
      danger: false,
      key: `config:${domain}:propose`,
      label: '发起提案',
      run: (reason: string) =>
        proposeControlV2Config(domain, reason, project.value, profileKey.value),
    },
  ];
  if (version && proposed) {
    actions.push({
      danger: false,
      key: `config:${domain}:approve`,
      label: '批准',
      run: (reason: string) =>
        decideControlV2Config('approve', domain, version, reason, project.value, profileKey.value),
    });
  }
  if (version && approved) {
    actions.push({
      danger: false,
      key: `config:${domain}:apply`,
      label: '应用',
      run: (reason: string) =>
        decideControlV2Config('apply', domain, version, reason, project.value, profileKey.value),
    });
  }
  if (version) {
    actions.push({
      danger: true,
      key: `config:${domain}:rollback`,
      label: '回滚',
      run: (reason: string) =>
        rollbackControlV2Config(domain, reason, project.value, profileKey.value, version),
    });
  }
  return actions;
}

function automationActions(endpoint: ControlV2EndpointResult, row: Record<string, unknown>) {
  const status = stringField(row, 'status');
  const version = numberField(row, 'version') || 1;
  if (endpoint.key === 'automation-jobs') {
    const jobId = stringField(row, 'job_id');
    if (!jobId) return [];
    const actions = [];
    if (status === 'proposed') {
      actions.push({
        danger: false,
        key: `job:${jobId}:approve`,
        label: '批准',
        run: (reason: string) =>
          decideControlV2AutomationJob(jobId, 'approve', reason, version, project.value, profileKey.value),
      });
    }
    if (['approved', 'disabled'].includes(status) || row.enabled === false) {
      actions.push({
        danger: false,
        key: `job:${jobId}:enable`,
        label: '启用',
        run: (reason: string) =>
          decideControlV2AutomationJob(jobId, 'enable', reason, version, project.value, profileKey.value),
      });
    }
    if (status === 'enabled' || row.enabled === true || row.enabled === 'true') {
      actions.push({
        danger: false,
        key: `job:${jobId}:run`,
        label: '运行',
        run: (reason: string) =>
          decideControlV2AutomationJob(jobId, 'run', reason, version, project.value, profileKey.value),
      }, {
        danger: true,
        key: `job:${jobId}:disable`,
        label: '停用',
        run: (reason: string) =>
          decideControlV2AutomationJob(jobId, 'disable', reason, version, project.value, profileKey.value),
      });
    }
    if (version > 1) {
      actions.push({
        danger: true,
        key: `job:${jobId}:rollback`,
        label: '回滚',
        run: (reason: string) =>
          decideControlV2AutomationJob(jobId, 'rollback', reason, version, project.value, profileKey.value),
      });
    }
    return actions;
  }
  if (endpoint.key === 'automation-webhooks') {
    const mappingId = stringField(row, 'mapping_id');
    if (!mappingId) return [];
    const actions = [];
    if (status === 'proposed') {
      actions.push({
        danger: false,
        key: `webhook:${mappingId}:approve`,
        label: '批准',
        run: (reason: string) =>
          decideControlV2AutomationWebhook(mappingId, 'approve', reason, version, project.value, profileKey.value),
      });
    }
    if (['approved', 'disabled'].includes(status) || row.enabled === false) {
      actions.push({
        danger: false,
        key: `webhook:${mappingId}:enable`,
        label: '启用',
        run: (reason: string) =>
          decideControlV2AutomationWebhook(mappingId, 'enable', reason, version, project.value, profileKey.value),
      });
    }
    if (status === 'enabled' || row.enabled === true || row.enabled === 'true') {
      actions.push({
        danger: true,
        key: `webhook:${mappingId}:disable`,
        label: '停用',
        run: (reason: string) =>
          decideControlV2AutomationWebhook(mappingId, 'disable', reason, version, project.value, profileKey.value),
      });
    }
    return actions;
  }
  return [];
}

function rowActionItems(endpoint: ControlV2EndpointResult, row: Record<string, unknown>) {
  if (view.value === 'approvals') return approvalActions(endpoint, row);
  if (view.value === 'config') return configActions(endpoint, row);
  if (view.value === 'automation') return automationActions(endpoint, row);
  return [];
}

function runFireDue() {
  void runAction('automation:fire-due', '触发到期任务', (reason) =>
    fireDueControlV2Automation(reason, project.value, profileKey.value),
  );
}
</script>

<template>
  <AsyncState
    :state="asyncStateForQuery(viewQuery.status.value, viewQuery.error.value)"
    :request-id="(viewQuery.error.value as any)?.requestId || ''"
    title="只读数据加载失败"
    :description="viewQuery.error.value instanceof Error ? viewQuery.error.value.message : ''"
    retryable
    @retry="viewQuery.refresh({ force: true })"
  >
    <div
      class="control-v2-generic"
      data-testid="control-v2-generic-real-data"
      :data-view="view"
    >
      <ACard class="control-v2-view-card" :bordered="false">
        <div class="control-v2-generic__header">
          <div>
            <h2>{{ meta.title }}</h2>
            <p>{{ meta.desc }}</p>
          </div>
          <div class="control-v2-generic__meta">
            <StatusBadge :status="failedCount ? 'partial' : 'ready'" :label="failedCount ? 'partial' : 'ready'" />
            <FreshnessIndicator :as-of="data?.asOf" :stale="viewQuery.isStale.value" />
            <ATag color="blue">project: {{ project }}</ATag>
            <ATag v-if="profileKey">profile: {{ profileKey }}</ATag>
          </div>
        </div>
      </ACard>

      <AAlert
        v-if="hasWriteActions"
        class="control-v2-generic__notice"
        show-icon
        type="warning"
        message="本页已接入本地写操作"
        description="写操作会调用真实后端接口，并继续受后端权限、版本、幂等和安全开关校验。高风险动作如 kill-switch、backup/restore、reveal/export 本轮仍未开放。"
      >
        <template v-if="view === 'automation'" #action>
          <AButton
            size="small"
            :loading="busyAction === 'automation:fire-due'"
            @click="runFireDue"
          >
            触发到期任务
          </AButton>
        </template>
      </AAlert>

      <ARow :gutter="[16, 16]">
        <ACol :xs="24" :md="8">
          <ACard :bordered="false">
            <AStatistic title="Endpoints" :value="endpoints.length" />
          </ACard>
        </ACol>
        <ACol :xs="24" :md="8">
          <ACard :bordered="false">
            <AStatistic title="Ready" :value="readyCount" />
          </ACard>
        </ACol>
        <ACol :xs="24" :md="8">
          <ACard :bordered="false">
            <AStatistic title="Rows" :value="rowCount" />
          </ACard>
        </ACol>
      </ARow>

      <ACard class="control-v2-view-card" title="作用域 / 端点状态" :bordered="false">
        <div class="control-v2-generic__scope">
          <ATag v-for="(value, key) in firstScope" :key="String(key)" color="blue">
            {{ key }}: {{ displayValue(value) }}
          </ATag>
          <ATag v-if="!scopeConfirmed" color="warning">作用域未经服务端确认</ATag>
        </div>
        <ATable
          :columns="endpointColumns"
          :data-source="endpointRows"
          :pagination="false"
          row-key="rowKey"
          size="small"
        >
          <template #bodyCell="{ column, record }">
            <template v-if="dataIndexKey(column.dataIndex) === 'status'">
              <StatusBadge :status="record.ok ? 'ready' : 'error'" :label="record.ok ? 'ready' : `HTTP ${record.statusCode || 'error'}`" />
            </template>
            <template v-else-if="dataIndexKey(column.dataIndex) === 'durationMs'">
              {{ record.durationMs }}ms
            </template>
            <template v-else>
              {{ tableCell(record, column.dataIndex) }}
            </template>
          </template>
        </ATable>
      </ACard>

      <ACard
        v-for="endpoint in endpoints"
        :key="endpoint.key"
        class="control-v2-view-card"
        :bordered="false"
      >
        <template #title>
          <span>{{ endpoint.label }}</span>
        </template>
        <template #extra>
          <StatusBadge :status="endpoint.ok ? 'ready' : 'error'" :label="endpoint.ok ? endpoint.path : endpoint.error || endpoint.path" />
        </template>

        <div v-if="endpoint.summary" class="control-v2-generic__summary">
          <ATag v-for="(value, key) in endpoint.summary" :key="String(key)">
            {{ key }}: {{ displayValue(value) }}
          </ATag>
        </div>

        <ATable
          v-if="endpoint.items.length > 0"
          :columns="columnsFor(endpoint)"
          :data-source="endpoint.items"
          :pagination="{ pageSize: 10, hideOnSinglePage: true }"
          :row-key="(row: Record<string, unknown>) => `${endpoint.key}:${row.__row || row.approval_id || row.job_id || row.mapping_id || row.domain || JSON.stringify(row).slice(0, 80)}`"
          size="small"
        >
          <template #bodyCell="{ column, record }">
            <template v-if="dataIndexKey(column.dataIndex) === '__actions'">
              <ASpace wrap>
                <AButton
                  v-for="action in rowActionItems(endpoint, record)"
                  :key="action.key"
                  size="small"
                  :data-testid="`control-v2-action-${action.key}`"
                  :danger="action.danger"
                  :loading="busyAction === action.key"
                  @click="runAction(action.key, action.label, action.run)"
                >
                  {{ action.label }}
                </AButton>
              </ASpace>
            </template>
            <template v-else>
              {{ displayValue(tableCell(record, column.dataIndex)) }}
            </template>
          </template>
        </ATable>
        <AEmpty v-else-if="endpoint.ok" description="空数据" />
        <AAlert
          v-else
          show-icon
          type="warning"
          message="接口失败"
          :description="endpoint.error || endpoint.path"
        />

        <details class="control-v2-generic__payload">
          <summary>Sanitized payload preview</summary>
          <pre>{{ payloadPreview(endpoint) }}</pre>
        </details>
      </ACard>
    </div>
  </AsyncState>
</template>

<style scoped>
.control-v2-generic {
  display: grid;
  gap: 16px;
}

.control-v2-generic__header {
  display: flex;
  gap: 16px;
  justify-content: space-between;
}

.control-v2-generic__header h2 {
  margin: 0;
  font-size: 18px;
  font-weight: 650;
}

.control-v2-generic__header p {
  margin: 4px 0 0;
}

.control-v2-generic__meta,
.control-v2-generic__scope,
.control-v2-generic__summary {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.control-v2-generic__notice {
  margin: 0;
}

.control-v2-generic__payload {
  margin-top: 12px;
}

.control-v2-generic__payload pre {
  max-height: 320px;
  padding: 12px;
  overflow: auto;
  font-size: 12px;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
  background: hsl(var(--muted));
  border-radius: 8px;
}

.control-v2-view-card :deep(.ant-statistic-title) {
  color: hsl(var(--foreground));
}

@media (max-width: 900px) {
  .control-v2-generic__header {
    display: grid;
  }
}
</style>
