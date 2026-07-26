<script setup lang="ts">
import type { MemoryItem } from '../../../../control/types';

import { computed, ref } from 'vue';

import {
  Alert as AAlert,
  Button as AButton,
  Card as ACard,
  Col as ACol,
  message as antMessage,
  Row as ARow,
  Space as ASpace,
  Statistic as AStatistic,
  Table as ATable,
  Tag as ATag,
} from 'ant-design-vue';

import {
  decideControlV2Memory,
  deleteControlV2Memory,
  readMemories,
  readMemoryReview,
} from '../../../api/controlV2Data';
import AsyncState from '../../../components/AsyncState.vue';
import FreshnessIndicator from '../../../components/FreshnessIndicator.vue';
import { promptActionReason } from '../../../composables/useActionReasonPrompt';
import { asyncStateForQuery, useControlV2Query } from '../../../composables/useControlV2Query';
import { useControlV2RouteContext } from '../../../composables/useControlV2RouteContext';

const { profileKey, project, queryScopeKey } = useControlV2RouteContext();
const busyAction = ref('');

const memoriesQuery = useControlV2Query({
  fetcher: ({ signal }) => readMemories(project.value, profileKey.value, signal),
  key: () => `memory:list:${queryScopeKey.value}`,
  pollMs: 60_000,
  staleMs: 45_000,
});

const reviewQuery = useControlV2Query({
  fetcher: ({ signal }) =>
    readMemoryReview(project.value, profileKey.value, signal, 50),
  key: () => `memory:review:${queryScopeKey.value}`,
  pollMs: 60_000,
  staleMs: 45_000,
});

const memories = computed(() => memoriesQuery.data.value?.items || []);
const reviewRows = computed(() => reviewQuery.data.value?.items || []);
const memorySummary = computed(() => memoriesQuery.data.value?.summary || {});
const reviewSummary = computed(() => reviewQuery.data.value?.summary || {});
const memoryScope = computed(
  () => memoriesQuery.data.value?.scope || reviewQuery.data.value?.scope || {},
);

const loading = computed(() =>
  ['idle', 'loading'].includes(memoriesQuery.status.value) ||
  ['idle', 'loading'].includes(reviewQuery.status.value),
);
const failed = computed(
  () =>
    memoriesQuery.status.value === 'error' ||
    reviewQuery.status.value === 'error',
);
const firstError = computed(() => memoriesQuery.error.value || reviewQuery.error.value);
const viewState = computed(() => {
  if (loading.value) return 'loading' as const;
  if (failed.value) return asyncStateForQuery('error', firstError.value);
  return 'ready' as const;
});
const errorDescription = computed(() =>
  firstError.value instanceof Error ? firstError.value.message : '',
);
// 数据新鲜度取两路查询中较早的真实取数时间,未加载时保持 unknown
const dataAsOf = computed(() => {
  const stamps = [memoriesQuery.updatedAt.value, reviewQuery.updatedAt.value].filter(
    (value): value is number => typeof value === 'number',
  );
  return stamps.length > 0 ? new Date(Math.min(...stamps)).toISOString() : '';
});

const pendingReviewCount = computed(
  () =>
    Number(
      reviewSummary.value.pending_review ??
        reviewSummary.value.pending ??
        reviewRows.value.length,
    ) || 0,
);

const memoryColumns = [
  { dataIndex: 'id', title: 'ID', width: 90 },
  { dataIndex: 'name', ellipsis: true, title: '名称' },
  { dataIndex: 'type', title: '类型', width: 120 },
  { dataIndex: 'status', title: '状态', width: 130 },
  { dataIndex: 'classification', title: '分类', width: 130 },
  { dataIndex: 'content_length', title: '正文长度', width: 110 },
  { dataIndex: 'updated_at', title: '更新时间', width: 190 },
  { dataIndex: '__actions', title: '操作', width: 180 },
];

function refreshAll() {
  void memoriesQuery.refresh({ force: true });
  void reviewQuery.refresh({ force: true });
}

function isRejectedResult(result: unknown) {
  return (
    typeof result === 'object' &&
    result !== null &&
    (result as Record<string, unknown>).ok === false
  );
}

async function runMemoryAction(
  key: string,
  label: string,
  execute: (reason: string) => Promise<unknown>,
) {
  const reason = await promptActionReason(label, { danger: key.includes(':delete') });
  if (!reason) return;
  busyAction.value = key;
  try {
    const result = await execute(reason);
    if (isRejectedResult(result)) {
      antMessage.error(`${label} 未生效:目标不存在或当前状态不允许该操作`);
      return;
    }
    antMessage.success(`${label} 已提交`);
    refreshAll();
  } catch (error) {
    const detail = error instanceof Error ? error.message : String(error);
    antMessage.error(`${label} 失败：${detail}`);
  } finally {
    busyAction.value = '';
  }
}

function memoryRow(row: Record<string, any>): MemoryItem | undefined {
  const id = Number(row.id);
  if (!Number.isFinite(id)) return undefined;
  return { ...(row as MemoryItem), id };
}

function approveMemory(record: Record<string, any>) {
  const row = memoryRow(record);
  if (!row?.user_id) {
    antMessage.error('缺少 user_id，无法审批该 Memory');
    return;
  }
  void runMemoryAction(`memory:${row.id}:approve`, '批准 Memory', (reason) =>
    decideControlV2Memory(row.id, row.user_id!, 'approve', reason, project.value, profileKey.value),
  );
}

function rejectMemory(record: Record<string, any>) {
  const row = memoryRow(record);
  if (!row?.user_id) {
    antMessage.error('缺少 user_id，无法拒绝该 Memory');
    return;
  }
  void runMemoryAction(`memory:${row.id}:reject`, '拒绝 Memory', (reason) =>
    decideControlV2Memory(row.id, row.user_id!, 'reject', reason, project.value, profileKey.value),
  );
}

async function deleteMemory(record: Record<string, any>) {
  const row = memoryRow(record);
  if (!row?.user_id) {
    antMessage.error('缺少 user_id，无法删除该 Memory');
    return;
  }
  const reason = await promptActionReason(`删除 Memory ${row.id}`, { danger: true });
  if (!reason) return;
  busyAction.value = `memory:${row.id}:delete`;
  try {
    const result = await deleteControlV2Memory(row.id, row.user_id, project.value, profileKey.value);
    if (isRejectedResult(result)) {
      antMessage.error('Memory 删除未生效:目标不存在或当前状态不允许删除');
      return;
    }
    antMessage.success('Memory 删除已提交');
    refreshAll();
  } catch (error) {
    const detail = error instanceof Error ? error.message : String(error);
    antMessage.error(`Memory 删除失败：${detail}`);
  } finally {
    busyAction.value = '';
  }
}
</script>

<template>
  <AsyncState
    :state="viewState"
    :description="errorDescription"
    :request-id="(firstError as any)?.requestId || ''"
    retryable
    @retry="refreshAll"
  >
    <div class="control-v2-memory" data-testid="control-v2-memory-real-data">
      <ACard class="control-v2-view-card" :bordered="false">
        <div class="control-v2-memory__header">
          <div>
            <h2>Memory 数据</h2>
            <p>读取本地后端 Memory metadata；正文 reveal/export 不开放，审查与删除操作已接入后端。</p>
          </div>
          <div class="control-v2-memory__meta">
            <FreshnessIndicator :as-of="dataAsOf" :stale="memoriesQuery.isStale.value || reviewQuery.isStale.value" />
            <ATag color="blue">project: {{ project }}</ATag>
            <ATag v-if="profileKey">profile: {{ profileKey }}</ATag>
            <ATag v-if="memoryScope.tenant_id">tenant: {{ memoryScope.tenant_id }}</ATag>
          </div>
        </div>
      </ACard>

      <ARow :gutter="[16, 16]">
        <ACol :xs="24" :md="8">
          <ACard :bordered="false">
            <AStatistic title="可见 Memory" :value="Number(memorySummary.total ?? memories.length)" />
          </ACard>
        </ACol>
        <ACol :xs="24" :md="8">
          <ACard :bordered="false">
            <AStatistic title="待审 Memory" :value="pendingReviewCount" />
          </ACard>
        </ACol>
        <ACol :xs="24" :md="8">
          <ACard :bordered="false">
            <AStatistic title="正文包含" value="0" suffix="条" />
          </ACard>
        </ACol>
      </ARow>

      <AAlert
        type="warning"
        show-icon
        message="Memory 写操作已接入"
        description="可对待审 Memory 执行批准/拒绝，也可删除可见 Memory；正文 reveal/export 仍未开放。"
      />

      <ACard class="control-v2-view-card" title="可见 Memory" :bordered="false">
        <ATable
          :columns="memoryColumns"
          :data-source="memories"
          :pagination="{ pageSize: 10 }"
          row-key="id"
          size="small"
        >
          <template #bodyCell="{ column, record }">
            <template v-if="column.dataIndex === '__actions'">
              <ASpace wrap>
                <AButton
                  size="small"
                  danger
                  :data-testid="`control-v2-action-memory:${record.id}:delete`"
                  :loading="busyAction === `memory:${record.id}:delete`"
                  @click="deleteMemory(record)"
                >
                  删除
                </AButton>
              </ASpace>
            </template>
          </template>
        </ATable>
      </ACard>

      <ACard class="control-v2-view-card" title="待审 Memory" :bordered="false">
        <ATable
          :columns="memoryColumns"
          :data-source="reviewRows"
          :pagination="{ pageSize: 10 }"
          row-key="id"
          size="small"
        >
          <template #bodyCell="{ column, record }">
            <template v-if="column.dataIndex === '__actions'">
              <ASpace wrap>
                <AButton
                  size="small"
                  :data-testid="`control-v2-action-memory:${record.id}:approve`"
                  :loading="busyAction === `memory:${record.id}:approve`"
                  @click="approveMemory(record)"
                >
                  批准
                </AButton>
                <AButton
                  size="small"
                  danger
                  :data-testid="`control-v2-action-memory:${record.id}:reject`"
                  :loading="busyAction === `memory:${record.id}:reject`"
                  @click="rejectMemory(record)"
                >
                  拒绝
                </AButton>
              </ASpace>
            </template>
          </template>
        </ATable>
      </ACard>

      <AButton @click="refreshAll">刷新 Memory 数据</AButton>
    </div>
  </AsyncState>
</template>

<style scoped>
.control-v2-memory {
  display: grid;
  gap: 16px;
}

.control-v2-view-card {
  margin-top: 0;
}

.control-v2-memory__header {
  display: flex;
  gap: 16px;
  align-items: flex-start;
  justify-content: space-between;
}

.control-v2-memory__header h2,
.control-v2-memory__header p {
  margin: 0;
}

.control-v2-memory__header p {
  margin-top: 4px;
  color: hsl(var(--muted-foreground));
}

.control-v2-memory__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: flex-end;
}

.control-v2-memory :deep(.ant-statistic-title) {
  color: hsl(var(--foreground));
}
</style>
