<script setup lang="ts">
import R0ProofView, {
  type R0ClosedAction,
  type R0DataBlock,
} from '../../../components/R0ProofView.vue';

/**
 * P24 在线评测能力硬关闭证明(机器可校验)。
 *
 * 契约门禁 tests/test_p24_evaluation_models_contract.py::test_p24_frontend_and_helpers_keep_closed_flags
 * 逐字校验 onlineJudgeRuntimeAllowed;语义与下方 closedActions 的 CapabilityGate unsupported 一致。
 */
const onlineJudgeRuntimeAllowed = false;
const productionSamplingAllowed = false;
const releaseGateEnforcementAllowed = false;

defineExpose({
  onlineJudgeRuntimeAllowed,
  productionSamplingAllowed,
  releaseGateEnforcementAllowed,
});

const dataBlocks: R0DataBlock[] = [
  {
    label: '在线评测预算',
    state: 'no_telemetry',
    reason:
      '预算涵盖每日/每月 token、货币预算、采样上限与降级/停止/熔断策略,作为 Release Gate 决策输入;当前无可信取数,按 no_telemetry 呈现。',
  },
];

const closedActions: R0ClosedAction[] = [
  {
    capability: 'evaluate.online_evaluators.judge_runtime',
    reason: '在线 judge runtime 默认关闭。',
  },
  { capability: 'evaluate.online_evaluators.production_sampling', reason: '生产采样未开放。' },
  {
    capability: 'evaluate.online_evaluators.release_gate_enforcement',
    reason: 'Release Gate 强制未开放。',
  },
];
</script>

<template>
  <R0ProofView
    testid="control-v2-evaluate-online-evaluators"
    :data-blocks="dataBlocks"
    :closed-actions="closedActions"
  />
</template>
