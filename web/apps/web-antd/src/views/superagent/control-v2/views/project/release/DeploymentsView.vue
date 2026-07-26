<script setup lang="ts">
import R0ProofView, {
  type R0ClosedAction,
  type R0DataBlock,
} from '../../../components/R0ProofView.vue';

const dataBlocks: R0DataBlock[] = [
  {
    label: 'Revision / Manifest',
    state: 'no_telemetry',
    reason: '不可变 Revision 与部署清单在接入签名 Release Gate 之前无可信取数,按 no_telemetry 呈现。',
  },
  {
    label: '生产切换',
    state: 'unsupported',
    reason: 'control_v2_release 默认关;本批不改动 active profile 或流量,生产切换 unsupported。',
  },
];

const closedActions: R0ClosedAction[] = [
  { capability: 'release.deployments.production_cutover', reason: '生产切换未开放。' },
  { capability: 'release.control_v2_release', reason: 'control_v2_release 消费未开放。' },
];
</script>

<template>
  <R0ProofView
    testid="control-v2-release-deployments"
    :data-blocks="dataBlocks"
    :closed-actions="closedActions"
  />
</template>
