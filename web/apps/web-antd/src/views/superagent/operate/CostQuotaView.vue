<script setup lang="ts">
import R0ProofView, {
  type R0ClosedAction,
  type R0DataBlock,
} from '../control-v2/components/R0ProofView.vue';

const dataBlocks: R0DataBlock[] = [
  {
    label: 'Cost & Quota',
    state: 'no_telemetry',
    reason:
      'Cost/Quota 在 P20 用量权威开关单独批准前为非权威;平台字段无可信取数,按 no_telemetry 呈现,绝不显示为 0。',
  },
];

const closedActions: R0ClosedAction[] = [
  { capability: 'operate.cost.authority_switch', reason: 'Cost/Quota 权威开关未开放(待 P20)。' },
];
</script>

<template>
  <R0ProofView
    testid="control-v2-operate-cost"
    platform
    :data-blocks="dataBlocks"
    :closed-actions="closedActions"
  />
</template>
