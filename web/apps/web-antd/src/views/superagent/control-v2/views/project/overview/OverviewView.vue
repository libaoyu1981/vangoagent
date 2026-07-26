<script setup lang="ts">
import { computed } from 'vue';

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

import { readControlV2Overview } from '../../../api/controlV2Data';
import AsyncState from '../../../components/AsyncState.vue';
import FreshnessIndicator from '../../../components/FreshnessIndicator.vue';
import StatusBadge from '../../../components/StatusBadge.vue';
import { asyncStateForQuery, useControlV2Query } from '../../../composables/useControlV2Query';
import { useControlV2RouteContext } from '../../../composables/useControlV2RouteContext';

const { profileKey, project, queryScopeKey } = useControlV2RouteContext();

const overviewQuery = useControlV2Query({
  fetcher: ({ signal }) =>
    readControlV2Overview(project.value, profileKey.value, signal),
  key: () => `overview:${queryScopeKey.value}`,
  pollMs: 60_000,
  staleMs: 45_000,
});

const data = computed(() => overviewQuery.data.value);
const readyOk = computed(() => Boolean(data.value?.ready?.ok));
const healthOk = computed(() => Boolean(data.value?.health?.ok));
const profileCount = computed(() => data.value?.profiles.length ?? 0);
const runCount = computed(
  () => Number(data.value?.runSummary?.run_count ?? data.value?.runs.length ?? 0),
);
const memoryCount = computed(
  () => Number(data.value?.memorySummary?.total ?? data.value?.memories.length ?? 0),
);
// review 队列只返回待审行:summary.total 即待审数,退化时用实际行数,不得凭空显示 0
const pendingMemoryCount = computed(() =>
  Number(data.value?.memoryReviewSummary?.total ?? data.value?.memoryReviewCount ?? 0),
);

const runColumns = [
  { dataIndex: 'run_id', ellipsis: true, title: 'Run ID' },
  { dataIndex: 'status', title: '状态', width: 110 },
  { dataIndex: 'last_event_type', title: '最近事件', width: 160 },
  { dataIndex: 'agent_profile', title: 'Profile', width: 150 },
  { dataIndex: 'updated_at', title: '更新时间', width: 190 },
];

const profileColumns = [
  { dataIndex: 'key', title: 'Profile' },
  { dataIndex: 'name', title: '名称' },
  { dataIndex: 'project_code', title: '项目', width: 120 },
  { dataIndex: 'default_model', title: '模型', width: 180 },
  { dataIndex: 'default_skill', title: '默认 Skill', width: 180 },
];
</script>

<template>
  <AsyncState
    :state="asyncStateForQuery(overviewQuery.status.value, overviewQuery.error.value)"
    :description="overviewQuery.error.value instanceof Error ? overviewQuery.error.value.message : ''"
    :request-id="(overviewQuery.error.value as any)?.requestId || ''"
    retryable
    @retry="overviewQuery.refresh({ force: true })"
  >
    <div class="control-v2-overview" data-testid="control-v2-overview-real-data">
      <ACard class="control-v2-view-card" :bordered="false">
        <div class="control-v2-overview__header">
          <div>
            <h2>{{ project }} 控制台概览</h2>
            <p>项目健康、就绪状态、Agent Profiles、Runs 与 Memory 摘要(只读)。</p>
          </div>
          <div class="control-v2-overview__meta">
            <StatusBadge :status="healthOk ? 'ok' : 'error'" label="health" />
            <StatusBadge :status="readyOk ? 'ready' : 'partial'" label="ready" />
            <FreshnessIndicator :as-of="data?.asOf" :stale="overviewQuery.isStale.value" />
            <ATag color="blue">project: {{ project }}</ATag>
            <ATag v-if="profileKey">profile: {{ profileKey }}</ATag>
          </div>
        </div>
      </ACard>

      <ARow :gutter="[16, 16]">
        <ACol :xs="24" :md="12" :xl="6">
          <ACard :bordered="false">
            <AStatistic title="Agent Profiles" :value="profileCount" />
          </ACard>
        </ACol>
        <ACol :xs="24" :md="12" :xl="6">
          <ACard :bordered="false">
            <AStatistic title="Runs" :value="runCount" />
          </ACard>
        </ACol>
        <ACol :xs="24" :md="12" :xl="6">
          <ACard :bordered="false">
            <AStatistic title="Memories" :value="memoryCount" />
          </ACard>
        </ACol>
        <ACol :xs="24" :md="12" :xl="6">
          <ACard :bordered="false">
            <AStatistic title="待审 Memory" :value="pendingMemoryCount" />
          </ACard>
        </ACol>
      </ARow>

      <AAlert
        v-if="!readyOk"
        type="warning"
        show-icon
        message="Ready 状态不是全绿"
        description="本地开发环境允许继续查看只读数据；请以页面展示的具体依赖状态为准。"
      />

      <ACard class="control-v2-view-card" title="最近 Runs" :bordered="false">
        <ATable
          :columns="runColumns"
          :data-source="data?.runs || []"
          :pagination="{ pageSize: 5, hideOnSinglePage: true }"
          row-key="run_id"
          size="small"
        />
      </ACard>

      <ACard class="control-v2-view-card" title="Agent Profiles" :bordered="false">
        <ATable
          :columns="profileColumns"
          :data-source="data?.profiles || []"
          :pagination="{ pageSize: 5, hideOnSinglePage: true }"
          row-key="key"
          size="small"
        />
      </ACard>

      <AButton @click="overviewQuery.refresh({ force: true })">刷新</AButton>
    </div>
  </AsyncState>
</template>

<style scoped>
.control-v2-overview {
  display: grid;
  gap: 16px;
}

.control-v2-view-card {
  margin-top: 0;
}

.control-v2-overview__header {
  display: flex;
  gap: 16px;
  align-items: flex-start;
  justify-content: space-between;
}

.control-v2-overview__header h2,
.control-v2-overview__header p {
  margin: 0;
}

.control-v2-overview__header p {
  margin-top: 4px;
  color: hsl(var(--muted-foreground));
}

.control-v2-overview__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: flex-end;
}

.control-v2-overview :deep(.ant-statistic-title) {
  color: hsl(var(--foreground));
}
</style>
