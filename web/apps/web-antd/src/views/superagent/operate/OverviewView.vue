<script setup lang="ts">
import R0ProofView, {
  type R0DataBlock,
} from '../control-v2/components/R0ProofView.vue';

const dataBlocks: R0DataBlock[] = [
  {
    label: '平台总览',
    state: 'no_telemetry',
    reason:
      'partial / stale / no_telemetry 为显式状态,绝不作为 0 或绿色;平台聚合不回流项目页。当前平台字段无可信取数。',
  },
];
</script>

<template>
  <R0ProofView testid="control-v2-operate-overview" platform :data-blocks="dataBlocks" />
</template>
