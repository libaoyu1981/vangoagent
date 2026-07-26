<script setup lang="ts">
import R0ProofView, {
  type R0ClosedAction,
  type R0DataBlock,
} from '../../../components/R0ProofView.vue';

const dataBlocks: R0DataBlock[] = [
  {
    label: 'GA Readiness',
    state: 'no_telemetry',
    reason:
      'P08_ENTERPRISE_GATE 仍阻断:本视图仅证明,不采集 prompt/正文/PII;P31 仅 readiness-input 证明。当前无可信取数。',
  },
];

const closedActions: R0ClosedAction[] = [
  { capability: 'operate.rollout.cohort_expansion', reason: 'cohort 扩张 / GA cohort 未开放。' },
  { capability: 'operate.rollout.ga_timer_start', reason: 'GA 90 天计时启动未开放。' },
  { capability: 'operate.rollout.legacy_deletion', reason: 'legacy 路由/API/代码/数据删除未开放。' },
];
</script>

<template>
  <R0ProofView
    testid="control-v2-operate-rollout"
    platform
    :data-blocks="dataBlocks"
    :closed-actions="closedActions"
  />
</template>
