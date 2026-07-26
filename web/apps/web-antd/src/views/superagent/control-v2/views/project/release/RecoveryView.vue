<script setup lang="ts">
import R0ProofView, {
  type R0ClosedAction,
  type R0DataBlock,
} from '../../../components/R0ProofView.vue';

const dataBlocks: R0DataBlock[] = [
  {
    label: '流量回滚 / Effect Journal / 补偿',
    state: 'no_telemetry',
    reason:
      'P26-R0 将金丝雀、影子、流量回滚与恢复建模为本地契约证明;生产金丝雀、外部发送与不可逆动作执行均无可信取数,按 no_telemetry 呈现。',
  },
  {
    label: '恢复校验与关单',
    state: 'unsupported',
    reason: '指针回滚不逆转外部/数据面副作用;关单需 verification=passed 且 Effect Journal 处置完结,当前 unsupported。',
  },
];

const closedActions: R0ClosedAction[] = [
  { capability: 'release.recovery.production_rollback', reason: '生产流量回滚执行未开放。' },
  { capability: 'release.recovery.incident_close', reason: '事件关单未开放。' },
  { capability: 'release.recovery.compensation_worker', reason: '补偿 worker 未开放。' },
];
</script>

<template>
  <R0ProofView
    testid="control-v2-release-recovery"
    :data-blocks="dataBlocks"
    :closed-actions="closedActions"
  />
</template>
