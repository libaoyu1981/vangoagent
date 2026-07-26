<script setup lang="ts">
import R0ProofView, {
  type R0ClosedAction,
  type R0DataBlock,
} from '../../../components/R0ProofView.vue';

/**
 * P24 实验能力硬关闭证明(机器可校验)。
 *
 * 契约门禁 tests/test_p24_evaluation_models_contract.py::test_p24_frontend_and_helpers_keep_closed_flags
 * 逐字校验 productionSamplingAllowed;语义与下方 closedActions 的 CapabilityGate unsupported 一致。
 */
const productionSamplingAllowed = false;
const releaseGateEnforcementAllowed = false;

defineExpose({ productionSamplingAllowed, releaseGateEnforcementAllowed });

const dataBlocks: R0DataBlock[] = [
  {
    label: '实验绑定与结果',
    state: 'no_telemetry',
    reason:
      '实验绑定候选/基线 Revision、数据集版本与评测器版本,结果为可复现的 append-only 证据;当前无可信取数,按 no_telemetry 呈现。',
  },
];

const closedActions: R0ClosedAction[] = [
  { capability: 'evaluate.experiments.production_sampling', reason: '生产采样未开放。' },
  {
    capability: 'evaluate.experiments.release_gate_enforcement',
    reason: 'Release Gate 强制未开放。',
  },
];
</script>

<template>
  <R0ProofView
    testid="control-v2-evaluate-experiments"
    :data-blocks="dataBlocks"
    :closed-actions="closedActions"
  />
</template>
