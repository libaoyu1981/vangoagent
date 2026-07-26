<script setup lang="ts">
import R0ProofView, {
  type R0ClosedAction,
  type R0DataBlock,
} from '../../../components/R0ProofView.vue';

/**
 * P24 数据集能力硬关闭证明(机器可校验)。
 *
 * 契约门禁 tests/test_p24_evaluation_models_contract.py::test_p24_frontend_and_helpers_keep_closed_flags
 * 逐字校验 annotationWriteEnabled;语义与下方 closedActions 的 CapabilityGate unsupported 一致。
 */
const annotationWriteEnabled = false;
const contentIncluded = false;

defineExpose({ annotationWriteEnabled, contentIncluded });

const dataBlocks: R0DataBlock[] = [
  {
    label: '数据集 / 样例',
    state: 'no_telemetry',
    reason:
      '数据集与样例应带稳定 ID、版本、来源(Trace/Incident/manual/import)、分级与摘要;原始内容不在此渲染,当前无可信取数,按 no_telemetry 呈现。',
  },
];

const closedActions: R0ClosedAction[] = [
  { capability: 'evaluate.datasets.annotation_write', reason: '标注写入未开放。' },
  {
    capability: 'evaluate.datasets.bad_trace_to_dataset',
    reason: '坏 Trace 转数据集(≤2 主交互)在后端接入前不开放。',
  },
];
</script>

<template>
  <R0ProofView
    testid="control-v2-evaluate-datasets"
    :data-blocks="dataBlocks"
    :closed-actions="closedActions"
  />
</template>
