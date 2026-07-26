<script setup lang="ts">
import R0ProofView, {
  type R0ClosedAction,
  type R0DataBlock,
} from '../../../components/R0ProofView.vue';

const dataBlocks: R0DataBlock[] = [
  {
    label: 'Endpoint / 流量策略',
    state: 'no_telemetry',
    reason: '稳定 Endpoint 与版本化流量策略以只读证明契约呈现;control_v2_release 默认关,无可信生产取数。',
  },
  {
    label: '回滚语义',
    state: 'unsupported',
    reason: '指针回滚不逆转外部副作用;生产流量回滚 unsupported。',
  },
];

const closedActions: R0ClosedAction[] = [
  { capability: 'release.endpoints.production_traffic', reason: '生产流量切换未开放。' },
  { capability: 'release.endpoints.pointer_rollback', reason: '生产指针回滚未开放。' },
];
</script>

<template>
  <R0ProofView
    testid="control-v2-release-endpoints"
    :data-blocks="dataBlocks"
    :closed-actions="closedActions"
  />
</template>
