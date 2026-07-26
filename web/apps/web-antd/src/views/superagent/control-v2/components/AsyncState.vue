<script setup lang="ts">
import { computed } from 'vue';

import { Alert as AAlert, Button as AButton, Empty as AEmpty, Skeleton as ASkeleton } from 'ant-design-vue';

export type AsyncStateKind =
  | 'empty'
  | 'error'
  | 'forbidden'
  | 'idle'
  | 'integrity_error'
  | 'loading'
  | 'no_telemetry'
  | 'partial'
  | 'ready'
  | 'stale'
  | 'unsupported';

const props = withDefaults(
  defineProps<{
    description?: string;
    requestId?: string;
    retryable?: boolean;
    state: AsyncStateKind;
    title?: string;
    traceId?: string;
  }>(),
  {
    description: '',
    requestId: '',
    retryable: false,
    title: '',
    traceId: '',
  },
);

const emit = defineEmits<{ retry: [] }>();

const alertType = computed(() => {
  if (props.state === 'ready') return 'success';
  if (props.state === 'partial' || props.state === 'stale' || props.state === 'no_telemetry') return 'warning';
  if (props.state === 'forbidden' || props.state === 'unsupported') return 'info';
  return 'error';
});

const fallbackTitle = computed(() => {
  const titles: Record<AsyncStateKind, string> = {
    empty: '暂无数据',
    error: '加载失败',
    forbidden: '无权限查看',
    idle: '等待加载',
    integrity_error: '数据完整性异常',
    loading: '加载中',
    no_telemetry: '暂无遥测',
    partial: '部分数据可用',
    ready: '已加载',
    stale: '数据可能过期',
    unsupported: '当前功能未支持',
  };
  return props.title || titles[props.state];
});
</script>

<template>
  <div
    class="control-v2-async-state"
    :data-state="state"
    :role="state === 'ready' ? undefined : 'status'"
    :aria-live="state === 'ready' ? undefined : 'polite'"
  >
    <ASkeleton v-if="state === 'loading' || state === 'idle'" active :paragraph="{ rows: 4 }" />
    <AEmpty v-else-if="state === 'empty'" :description="description || fallbackTitle" />
    <slot v-else-if="state === 'ready'"></slot>
    <AAlert v-else :type="alertType" show-icon>
      <template #message>{{ fallbackTitle }}</template>
      <template #description>
        <div class="control-v2-async-state__description">
          <p v-if="description">{{ description }}</p>
          <p v-if="requestId || traceId" class="control-v2-async-state__meta">
            <span v-if="requestId">request_id: {{ requestId }}</span>
            <span v-if="traceId">trace_id: {{ traceId }}</span>
          </p>
          <AButton v-if="retryable" size="small" @click="emit('retry')">重试</AButton>
        </div>
      </template>
    </AAlert>
  </div>
</template>

<style scoped>
.control-v2-async-state {
  min-height: 96px;
}

.control-v2-async-state__description {
  display: grid;
  gap: 8px;
}

.control-v2-async-state__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, 'Liberation Mono', monospace;
  font-size: 12px;
}
</style>
