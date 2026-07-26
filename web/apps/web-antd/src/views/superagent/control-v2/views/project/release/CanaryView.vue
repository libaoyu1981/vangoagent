<script setup lang="ts">
import R0ProofView, {
  type R0ClosedAction,
  type R0DataBlock,
} from '../../../components/R0ProofView.vue';

const dataBlocks: R0DataBlock[] = [
  {
    label: '金丝雀 / 影子 / 晋升',
    state: 'no_telemetry',
    reason:
      '金丝雀、影子与晋升消费属于 P26;当前 control_v2_release 关闭,无可信取数,按 no_telemetry 呈现。',
  },
];

const closedActions: R0ClosedAction[] = [
  { capability: 'release.canary.production_canary', reason: '生产金丝雀未开放。' },
  { capability: 'release.canary.p26_consumption', reason: 'P26 消费未经本证明批准。' },
];
</script>

<template>
  <R0ProofView
    testid="control-v2-release-canary"
    :data-blocks="dataBlocks"
    :closed-actions="closedActions"
  />
</template>
