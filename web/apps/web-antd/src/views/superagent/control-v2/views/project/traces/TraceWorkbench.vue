<script setup lang="ts">
import { computed } from 'vue';
import { useRoute } from 'vue-router';

import { Card as ACard, List as AList, Tag as ATag } from 'ant-design-vue';

import {
  buildTraceDeepLink,
  CONTROL_V2_TRACE_QUERY_DEFAULT_ENABLED,
  TRACE_QUERY_DATASET_WRITE_ALLOWED,
  TRACE_QUERY_PLAYGROUND_EXTERNAL_SEND_ALLOWED,
  TRACE_QUERY_PRODUCTION_SWITCH_ALLOWED,
  TRACE_QUERY_RAW_REVEAL_ALLOWED,
} from '../../../api/traceQueryClient';
import AsyncState from '../../../components/AsyncState.vue';
import CapabilityGate from '../../../components/CapabilityGate.vue';
import FreshnessIndicator from '../../../components/FreshnessIndicator.vue';

const route = useRoute();

const traceId = computed(() => String(route.query.trace_id || 'trace-proof'));
// assertSafeTraceQuery 对含敏感片段的值会抛错;渲染期必须捕获,不能击穿整个视图子树
const deepLink = computed(() => {
  try {
    return buildTraceDeepLink({
      from: String(route.query.from || '2026-07-12T00:00:00Z'),
      span_id: String(route.query.span_id || 'span-0001'),
      timezone: String(route.query.timezone || 'Asia/Shanghai'),
      to: String(route.query.to || '2026-07-12T01:00:00Z'),
      trace_id: traceId.value,
    });
  } catch {
    return '';
  }
});

const segments = [
  { key: 'dag_summary', label: 'DAG summary', state: 'lazy' },
  { key: 'waterfall', label: 'Waterfall', state: 'lazy' },
  { key: 'span_page', label: 'Span page', state: 'cursor' },
  { key: 'span_detail', label: 'Span detail', state: 'on demand' },
  { key: 'evidence_messages_feedback', label: 'Evidence/messages/feedback', state: 'unsupported' },
];
</script>

<template>
  <section class="trace-workbench" aria-labelledby="trace-workbench-title">
    <AsyncState
      state="partial"
      title="P22 Trace Workbench proof"
      description="Local read-only proof. It keeps raw reveal/export, Dataset write and Playground external send closed."
    />

    <ACard id="trace-workbench-title" title="Trace Query context" :bordered="false">
      <div class="trace-workbench__tags">
        <ATag color="blue">read-only</ATag>
        <ATag>contract: cpv2-p22-r0</ATag>
        <ATag>trace_id: {{ traceId }}</ATag>
        <FreshnessIndicator stale />
      </div>
      <p v-if="deepLink">
        安全深链仅携带可分享的时间/筛选/span 标识:
        <code>{{ deepLink }}</code>
      </p>
      <p v-else>当前 URL 参数含不可分享片段,深链已按安全策略禁用。</p>
      <p>
        Flag default:
        <code>{{ CONTROL_V2_TRACE_QUERY_DEFAULT_ENABLED ? 'enabled' : 'disabled' }}</code>;
        production switch:
        <code>{{ TRACE_QUERY_PRODUCTION_SWITCH_ALLOWED ? 'allowed' : 'closed' }}</code>.
      </p>
    </ACard>

    <ACard title="Long Trace lazy segments" :bordered="false">
      <AList :data-source="segments" item-layout="horizontal">
        <template #renderItem="{ item }">
          <AList.Item>
            <AList.Item.Meta :title="item.label" :description="`state: ${item.state}; payload body is not included`" />
            <ATag :color="item.state === 'unsupported' ? 'default' : 'blue'">{{ item.state }}</ATag>
          </AList.Item>
        </template>
      </AList>
    </ACard>

    <ACard title="Closed capabilities" :bordered="false">
      <CapabilityGate
        :state="TRACE_QUERY_RAW_REVEAL_ALLOWED ? 'ready' : 'forbidden'"
        capability="trace.raw_reveal"
        reason="Raw reveal requires P05 R1 capability, reason, TTL and read audit; not opened by P22-R0."
      />
      <CapabilityGate
        :state="TRACE_QUERY_DATASET_WRITE_ALLOWED ? 'ready' : 'unsupported'"
        capability="trace.dataset_write"
        reason="Dataset write remains P24."
      />
      <CapabilityGate
        :state="TRACE_QUERY_PLAYGROUND_EXTERNAL_SEND_ALLOWED ? 'ready' : 'unsupported'"
        capability="trace.playground_external_send"
        reason="Playground external send is disabled by default."
      />
    </ACard>
  </section>
</template>

<style scoped>
.trace-workbench {
  display: grid;
  gap: 16px;
  margin-top: 16px;
}

.trace-workbench__tags {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 8px;
}
</style>
