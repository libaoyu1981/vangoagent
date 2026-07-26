<script setup lang="ts">
import R0ProofView, {
  type R0DataBlock,
} from '../control-v2/components/R0ProofView.vue';

const dataBlocks: R0DataBlock[] = [
  {
    label: 'Fleet & Assets',
    state: 'no_telemetry',
    reason:
      '私有 provider ID、SecretRef、内部 endpoint 与私有数据集/文档/索引 ID 均脱敏;平台字段无可信取数,按 no_telemetry 呈现。',
  },
];
</script>

<template>
  <R0ProofView testid="control-v2-operate-fleet" platform :data-blocks="dataBlocks" />
</template>
