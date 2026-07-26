<script setup lang="ts">
import R0ProofView, {
  type R0ClosedAction,
  type R0DataBlock,
} from '../../../components/R0ProofView.vue';

const dataBlocks: R0DataBlock[] = [
  {
    label: 'HA / DR 状态清册',
    state: 'no_telemetry',
    reason:
      'P29 仅为 ADR、状态清册与隔离故障实验证明;leader/lease/fencing 须先于 scheduler/dispatcher/outbox/DLQ worker。当前无可信取数,非 Enterprise-ready。',
  },
];

const closedActions: R0ClosedAction[] = [
  { capability: 'operate.resilience.production_failover', reason: '生产 failover/failback 未开放。' },
  { capability: 'operate.resilience.production_restore', reason: '生产 restore 仅限隔离新目标,不在此开放。' },
  { capability: 'operate.resilience.active_active', reason: 'active-active / 直接副本扩缩未开放。' },
];
</script>

<template>
  <R0ProofView
    testid="control-v2-operate-resilience"
    platform
    :data-blocks="dataBlocks"
    :closed-actions="closedActions"
  />
</template>
