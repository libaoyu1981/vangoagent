<script setup lang="ts">
import { computed } from 'vue';
import { useRoute } from 'vue-router';

import { Card as ACard, Tag as ATag } from 'ant-design-vue';

import { useControlV2RouteContext } from '../composables/useControlV2RouteContext';
import AsyncState, { type AsyncStateKind } from './AsyncState.vue';
import CapabilityGate from './CapabilityGate.vue';
import StatusBadge from './StatusBadge.vue';

/**
 * P2x-R0 只读证明视图(truth-before-beauty)。
 *
 * 对应 gated 批次(P23–P30)——后端无已挂载 HTTP 读端点,因此**不 fetch、不造数、
 * 无渲染期 new Date()**。数据区块一律显式 no_telemetry / unsupported,写入口一律 CapabilityGate unsupported。
 * 复用 AsyncState / StatusBadge / CapabilityGate;不接可信取数时不渲染带假 as_of 的 FreshnessIndicator。
 */
export interface R0DataBlock {
  /** AsyncState kind:no_telemetry(未接遥测) 或 unsupported(能力未开放) */
  state: Extract<AsyncStateKind, 'no_telemetry' | 'unsupported'>;
  label: string;
  reason: string;
}

export interface R0ClosedAction {
  /** 机器码 capability,按 i18n ADR 保留 */
  capability: string;
  reason: string;
}

withDefaults(
  defineProps<{
    closedActions?: R0ClosedAction[];
    dataBlocks?: R0DataBlock[];
    /** platform 级 Operate:不按 project 作用域,显式"平台聚合/平台字段未接数据" */
    platform?: boolean;
    testid: string;
  }>(),
  {
    closedActions: () => [],
    dataBlocks: () => [],
    platform: false,
  },
);

const route = useRoute();
const { profileKey, project } = useControlV2RouteContext();

// title / desc / pendingBatch 单一权威 = 路由注册表 meta,不在视图内重复维护。
const title = computed(() => String(route.meta.title ?? ''));
const desc = computed(() => String(route.meta.desc ?? ''));
const pendingBatch = computed(() => String(route.meta.pendingBatch ?? ''));

const pendingNote = computed(
  () =>
    `该视图等待 ${pendingBatch.value} 后端接入后才会呈现可信数据;当前仅为只读路由接线证明,不代表 ${pendingBatch.value} 已完成或任何写动作已开放。`,
);
</script>

<template>
  <div class="control-v2-r0" :data-testid="testid" :data-pending-batch="pendingBatch">
    <ACard class="control-v2-r0__card" :bordered="false">
      <div class="control-v2-r0__header">
        <div>
          <h2>{{ title }}</h2>
          <p>{{ desc }}</p>
        </div>
        <div class="control-v2-r0__meta">
          <StatusBadge status="unsupported" :label="`${pendingBatch} · 未开放`" />
          <template v-if="platform">
            <ATag color="blue">平台聚合</ATag>
            <ATag color="warning">平台字段未接数据</ATag>
          </template>
          <template v-else>
            <ATag color="blue">project: {{ project }}</ATag>
            <ATag v-if="profileKey">profile: {{ profileKey }}</ATag>
            <ATag color="warning">作用域未经服务端确认</ATag>
          </template>
        </div>
      </div>
    </ACard>

    <ACard
      v-for="block in dataBlocks"
      :key="block.label"
      class="control-v2-r0__card"
      :title="block.label"
      :bordered="false"
    >
      <AsyncState :state="block.state" :title="block.label" :description="block.reason" />
    </ACard>

    <ACard
      v-if="closedActions.length > 0"
      class="control-v2-r0__card"
      title="未开放动作"
      :bordered="false"
    >
      <div class="control-v2-r0__actions">
        <CapabilityGate
          v-for="action in closedActions"
          :key="action.capability"
          state="unsupported"
          :capability="action.capability"
          :reason="action.reason"
        />
      </div>
    </ACard>

    <p class="control-v2-r0__note" role="note">{{ pendingNote }}</p>
  </div>
</template>

<style scoped>
.control-v2-r0 {
  display: grid;
  gap: 16px;
}

.control-v2-r0__header {
  display: flex;
  gap: 16px;
  justify-content: space-between;
}

.control-v2-r0__header h2 {
  margin: 0;
  font-size: 18px;
  font-weight: 650;
}

.control-v2-r0__header p {
  margin: 4px 0 0;
  color: hsl(var(--muted-foreground));
}

.control-v2-r0__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  justify-content: flex-end;
}

.control-v2-r0__actions {
  display: grid;
  gap: 12px;
}

.control-v2-r0__note {
  margin: 0;
  font-size: 13px;
  color: hsl(var(--muted-foreground));
}

@media (max-width: 900px) {
  .control-v2-r0__header {
    display: grid;
  }
}
</style>
