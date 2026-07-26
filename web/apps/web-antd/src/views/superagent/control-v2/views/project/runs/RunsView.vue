<script setup lang="ts">
import { computed, defineAsyncComponent } from 'vue';

import {
  Alert as AAlert,
  Button as AButton,
  Card as ACard,
  Col as ACol,
  Row as ARow,
  Statistic as AStatistic,
  Table as ATable,
  Tag as ATag,
} from 'ant-design-vue';

import { readAdminRuns } from '../../../api/controlV2Data';
import AsyncState from '../../../components/AsyncState.vue';
import CapabilityGate from '../../../components/CapabilityGate.vue';
import FreshnessIndicator from '../../../components/FreshnessIndicator.vue';
import StatusBadge from '../../../components/StatusBadge.vue';
import { asyncStateForQuery, useControlV2Query } from '../../../composables/useControlV2Query';
import { useControlV2RouteContext } from '../../../composables/useControlV2RouteContext';

const TraceWorkbench = defineAsyncComponent(() => import('../traces/TraceWorkbench.vue'));

const { profileKey, project, queryScopeKey } = useControlV2RouteContext();

// /v1/admin/runs 是固定窗口读取,不支持 profile 过滤;窗口语义必须如实展示
const RUNS_WINDOW_LIMIT = 50;

const runsQuery = useControlV2Query({
  fetcher: ({ signal }) => readAdminRuns(project.value, profileKey.value, signal, RUNS_WINDOW_LIMIT),
  key: () => `runs:list:${queryScopeKey.value}`,
  pollMs: 30_000,
  staleMs: 30_000,
});

const rows = computed(() => runsQuery.data.value?.items || []);
const summary = computed(() => runsQuery.data.value?.summary || {});
const failedRuns = computed(
  () => rows.value.filter((row) => ['error', 'failed'].includes(String(row.status || '').toLowerCase())).length,
);

const dataAsOf = computed(() =>
  runsQuery.updatedAt.value ? new Date(runsQuery.updatedAt.value).toISOString() : '',
);

const columns = [
  { dataIndex: 'run_id', ellipsis: true, title: 'Run ID' },
  { dataIndex: 'status', title: '状态', width: 110 },
  { dataIndex: 'event_count', title: '事件数', width: 100 },
  { dataIndex: 'last_event_type', title: '最近事件', width: 160 },
  { dataIndex: 'agent_profile', title: 'Profile', width: 150 },
  { dataIndex: 'thread_id', ellipsis: true, title: 'Thread', width: 180 },
  { dataIndex: 'updated_at', title: '更新时间', width: 190 },
];
</script>

<template>
  <AsyncState
    :state="asyncStateForQuery(runsQuery.status.value, runsQuery.error.value)"
    :description="runsQuery.error.value instanceof Error ? runsQuery.error.value.message : ''"
    :request-id="(runsQuery.error.value as any)?.requestId || ''"
    retryable
    @retry="runsQuery.refresh({ force: true })"
  >
    <div class="control-v2-runs" data-testid="control-v2-runs-real-data">
      <ACard class="control-v2-view-card" :bordered="false">
        <div class="control-v2-runs__header">
          <div>
            <h2>Runs 只读数据</h2>
            <p>项目 Run 摘要(只读);不开放 replay、raw reveal、export 或 Dataset 写入。</p>
          </div>
          <div class="control-v2-runs__meta">
            <StatusBadge :status="failedRuns ? 'warning' : 'ok'" :label="failedRuns ? 'has failures' : 'ok'" />
            <FreshnessIndicator :as-of="dataAsOf" :stale="runsQuery.isStale.value" />
            <ATag color="blue">project: {{ project }}</ATag>
            <ATag>窗口:最近 {{ RUNS_WINDOW_LIMIT }} 条</ATag>
            <ATag v-if="profileKey" color="warning">Profile 过滤不适用(项目全量)</ATag>
          </div>
        </div>
      </ACard>

      <ARow :gutter="[16, 16]">
        <ACol :xs="24" :md="8">
          <ACard :bordered="false">
            <AStatistic title="Runs(窗口内)" :value="Number(summary.run_count ?? rows.length)" />
          </ACard>
        </ACol>
        <ACol :xs="24" :md="8">
          <ACard :bordered="false">
            <AStatistic title="失败/异常" :value="failedRuns" />
          </ACard>
        </ACol>
        <ACol :xs="24" :md="8">
          <ACard :bordered="false">
            <AStatistic title="Payload included" value="0" />
          </ACard>
        </ACol>
      </ARow>

      <AAlert
        type="info"
        show-icon
        message="只读 Run summary"
        description="当前列表只展示 run metadata。Trace detail、evidence、reveal/export 仍按单独能力控制。"
      />

      <ACard class="control-v2-view-card" title="最近 Runs" :bordered="false">
        <ATable
          :columns="columns"
          :data-source="rows"
          :pagination="{ pageSize: 10 }"
          row-key="run_id"
          size="small"
        />
      </ACard>

      <CapabilityGate
        state="unsupported"
        capability="runs.replay_export_reveal"
        reason="Replay、export、reveal 和 Dataset 写入仍未开放。"
      />

      <Suspense>
        <TraceWorkbench />
        <template #fallback>
          <AsyncState
            state="loading"
            title="Loading Trace Workbench"
            description="Loading the P22 proof chunk without loading other Control legacy views."
          />
        </template>
      </Suspense>

      <AButton @click="runsQuery.refresh({ force: true })">刷新</AButton>
    </div>
  </AsyncState>
</template>

<style scoped>
.control-v2-runs {
  display: grid;
  gap: 16px;
}

.control-v2-view-card {
  margin-top: 0;
}

.control-v2-runs__header {
  display: flex;
  gap: 16px;
  align-items: flex-start;
  justify-content: space-between;
}

.control-v2-runs__header h2,
.control-v2-runs__header p {
  margin: 0;
}

.control-v2-runs__header p {
  margin-top: 4px;
  color: hsl(var(--muted-foreground));
}

.control-v2-runs__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: flex-end;
}

.control-v2-runs :deep(.ant-statistic-title) {
  color: hsl(var(--foreground));
}
</style>
